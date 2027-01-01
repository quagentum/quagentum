#!/usr/bin/env python3
"""qgtm(메인넷)·qgtmtest(공개 시험망)의 출시 값을 정하고 노드 소스 kernel/qgtm_launch.inc 를 만든다.

정본은 launch/qgtm-launch.json 하나다. .inc 는 그 JSON 에서만 만들어지고, check 가 둘이 같은지 본다.
출시 값이 정해지지 않은 망(final=false)은 자리값이 들어가고, 노드가 그 망으로 시작하기를 거부한다.

  launch_freeze.py write                 JSON → .inc (자리값 포함)
  launch_freeze.py check                 JSON 과 .inc 가 같은지, 확정된 망의 첫 블록이 맞는지
  launch_freeze.py freeze NET --anchor-height H --anchor-header HEX160 --bits B --hps H [--nonce N]
    첫 블록 문구·시각은 사람이 적지 않는다: 문구 = «H X», 시각 = T + 2시간(공개 시험망 24시간)을 다음 정각(UTC)으로 올림 (quagentum.com/launch.html)
                   (--roots FILE | --public-roots) [--dns-seed HOST ...] [--fixed-seeds-hex HEX]
      NET 은 test 또는 main. 메인넷은 --public-roots 를 받지 않는다(관리자 키의 공개 루트 48개만).
      --hps 는 첫 채굴기의 실측 속도(초당 해시). 시작 난이도로 블록 하나에 60~240초(목표 120초의 ½~2배)가 아니면 거부한다.
      --time 은 지금보다 미래여야 한다(지난 시각으로 만든 첫 블록은 난이도가 바닥으로 떨어진다 — qgtm_tests/asert_launch_difficulty).
      --nonce 를 안 주면 RandomX 로 찾는다(시간이 걸린다 — 출시 난이도 기준).
"""
import argparse, hashlib, json, os, pathlib, re, sys, time
os.environ.setdefault('LAB_SRC', 'node')   # pq.py reads the test framework of this tree
os.environ.setdefault('LAB_BUILD', 'build-q')
TOOLS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
ROOT = TOOLS.parent
JSON_PATH = pathlib.Path(os.environ.get('LAUNCH_JSON', ROOT / 'launch' / 'qgtm-launch.json'))  # 시험 빌드는 다른 파일을 쓴다
NETS = ('main', 'test')
PERIODS = 48                     # nFoundingLastHeight 1,049,999 / rotation 21,875 → 48 periods
POW_LIMIT = int('03' + 'ff' * 31, 16)


def inc_path():
    """쓸 .inc. 시험은 LAUNCH_INC 로 다른 곳에 쓴다(LAB_SRC 는 pq.py 가 시험 틀을 읽는 데도 쓰니 섞지 않는다)."""
    if os.environ.get('LAUNCH_INC'):
        return pathlib.Path(os.environ['LAUNCH_INC'])
    return ROOT / os.environ.get('LAB_SRC', 'node') / 'src' / 'kernel' / 'qgtm_launch.inc'


def target(bits):
    """Bitcoin 의 compact 해석(arith_uint256::SetCompact) 그대로. 음수·넘침·0 이면 None — 노드도 그런 값을 받지 않는다."""
    if not 0 <= bits < 2 ** 32:
        return None
    size, word = bits >> 24, bits & 0x007fffff
    value = word >> 8 * (3 - size) if size <= 3 else word << 8 * (size - 3)
    negative = word != 0 and bits & 0x00800000
    overflow = word != 0 and (size > 34 or (word > 0xff and size > 33) or (word > 0xffff and size > 32))
    return None if negative or overflow or value == 0 else value


def public_roots(net):
    """누구나 같은 문자열로 만들 수 있는 루트. 키가 공개되어 있으니 값이 없다 — 시험망과 자리값 전용."""
    from pq import Address
    tag = {'main': b'placeholder main', 'test': b'public test'}[net]
    return [Address(b'quagentum %s founding, worthless %d' % (tag, i)).root.hex() for i in range(PERIODS)]


def genesis_header(text, time, bits, nonce):
    from genesis import build
    return build(text, time, bits, nonce)


def sha256d(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


# 시작 시각 = 비트코인 기준 블록 시각 + 지연, 다음 정각으로 올림. 공개 시험망은 24시간(값 확정 뒤
# 재현 빌드·출시 서명·시드 설치를 마치고 첫 블록 시각에 맞춰 캐기 시작하도록 — 늦게 시작하면 ASERT 가 난이도를 떨어뜨린다).
ANCHOR_DELAY = {'main': 2 * 3600, 'test': 24 * 3600}


# 비트코인 기준 블록은 «헤더 80바이트» 로 받는다. 해시·시각을 사람이 적지 않고 헤더에서 계산하고,
# 비트코인 수준의 작업증명이 실제로 들어 있는지 본다(난이도 1e12 이상 — 2026년 비트코인은 1e14 대).
# 높이 H 는 헤더에 없으므로 공지한 H 와 같은지는 누구나 비트코인에서 확인한다(페이지에 적은 절차).
ANCHOR_MAX_TARGET = 0xffff * 2 ** 208 // 10 ** 12
ANCHOR_MAX_AGE = 6 * 3600
# 출시 규칙을 공개한 날(2026-12-22 00:00 UTC). 그보다 옛 블록은 확정 뒤 검사(check)에서도 언제나 거부한다 —
# «방금 나온 블록» 은 확정 순간에만 잴 수 있지만, 이 하한은 나중에도 잴 수 있다.
ANCHOR_NOT_BEFORE = 1797897600


def anchor_from_header(header_hex, now=None):
    """(해시, 시각) 또는 문제 문자열. now 를 주면 «방금 나온 블록인가» 도 본다(확정 때만)."""
    if not isinstance(header_hex, str) or not re.fullmatch('[0-9a-f]{160}', header_hex):
        return '비트코인 헤더는 160자리 hex(80바이트)'
    h = bytes.fromhex(header_hex)
    when, nbits = int.from_bytes(h[68:72], 'little'), int.from_bytes(h[72:76], 'little')
    t = target(nbits)
    if t is None or t > ANCHOR_MAX_TARGET:
        return '비트코인 헤더의 난이도가 비트코인 수준이 아님'
    if int.from_bytes(sha256d(h), 'little') > t:
        return '비트코인 헤더의 작업증명이 맞지 않음(위조·손상)'
    if when < ANCHOR_NOT_BEFORE:
        return '비트코인 기준 블록이 방금 나온 블록이 아님 — 출시 규칙 공개(2026-12-22)보다 옛 블록(헤더 시각 %d)' % when
    if now is not None and not now - ANCHOR_MAX_AGE <= when <= now + 7200:
        return '비트코인 기준 블록이 방금 나온 블록이 아님(헤더 시각 %d) — 옛 블록은 미리 알려져 있어 쓸 수 없다' % when
    return sha256d(h)[::-1].hex(), when


# 높이 H 는 헤더에 없다. 확정 때 서로 다른 운영자의 공개 탐색기 두 곳에 «높이 H 의 블록 해시» 를 묻고,
# 둘 다 헤더에서 계산한 해시와 같아야 한다. 하나라도 못 읽거나 다르면 확정하지 않는다.
ANCHOR_SOURCES = ('https://mempool.space/api/block-height/%d', 'https://blockstream.info/api/block-height/%d')


def anchor_height_matches(height, block_hash):
    import urllib.request
    seen = []
    for url in ANCHOR_SOURCES:
        try:
            with urllib.request.urlopen(url % height, timeout=20) as r:
                got = r.read(100).decode().strip()
        except Exception as e:
            return '비트코인 높이 %d 를 %s 에서 확인하지 못함: %s' % (height, url.split('/')[2], e.__class__.__name__)
        seen.append((url.split('/')[2], got))
    bad = [s for s, h in seen if h != block_hash]
    return ('비트코인 높이 %d 의 블록이 헤더와 다름(%s)' % (height, ', '.join(bad))) if bad else None


def start_from_anchor(anchor_time, net):
    """공개된 규칙: 비트코인 H 블록 시각 + 지연(메인넷 2시간·공개 시험망 24시간), 다음 정각으로 올림(이미 정각이면 그대로)."""
    return -(-(anchor_time + ANCHOR_DELAY[net]) // 3600) * 3600


def placeholder(net):
    text = 'quagentum %s placeholder - not launched' % net
    time, bits, nonce = 0, 0x2003ffff, 0
    return {'final': False, 'text': text, 'time': time, 'bits': '%08x' % bits, 'nonce': nonce,
            'hash': sha256d(genesis_header(text, time, bits, nonce))[::-1].hex(),
            'founding_roots': public_roots(net), 'dns_seeds': [], 'fixed_seeds_hex': '', 'anchor_header': None}


def load():
    if JSON_PATH.exists():
        return json.loads(JSON_PATH.read_text())
    return {net: placeholder(net) for net in NETS}


def validate(net, v):
    """노드의 CheckQuagentumConsensus 와 별개로, 출시 값 자체의 모양을 본다. 문제 목록을 돌려준다."""
    p = []
    if set(v) != {'final', 'text', 'time', 'bits', 'nonce', 'hash', 'founding_roots', 'dns_seeds', 'fixed_seeds_hex', 'anchor_header'}:
        p.append('키가 다름')
        return p
    if not isinstance(v['text'], str) or not re.fullmatch('[0-9a-f]{8}', str(v['bits'])) or not isinstance(v['time'], int) \
            or not isinstance(v['nonce'], int) or not 0 <= v['time'] < 2 ** 32 or not 0 <= v['nonce'] < 2 ** 32:
        p.append('문구·bits·시각·nonce 형식이 틀림')
        return p
    roots = v['founding_roots']
    if len(roots) != PERIODS or len(set(roots)) != PERIODS or not all(re.fullmatch('[0-9a-f]{64}', r) for r in roots):
        p.append('기금 루트는 서로 다른 64자리 hex 48개여야 함')
    if not (0 < len(v['text'].encode()) < 76) or not re.fullmatch(r'[ -!#-\[\]-~]+', v['text']):
        p.append('첫 블록 문구는 1~75바이트, 인쇄 가능한 ASCII 만(따옴표·역슬래시·제어문자 없이)')
    bits = int(v['bits'], 16)
    h = genesis_header(v['text'], v['time'], bits, v['nonce'])
    if sha256d(h)[::-1].hex() != v['hash']:
        p.append('기록된 첫 블록 해시가 재료와 다름')
    if v['final']:
        if net == 'main' and roots == public_roots('main'):
            p.append('메인넷에 공개 문자열 루트를 쓸 수 없음')
        # 문구·시각이 공개된 규칙대로인가: «비트코인 높이 해시», 시각 = 그 블록 시각에서 계산
        if not re.fullmatch(r'[1-9][0-9]{5,7} [0-9a-f]{64}', v['text']) or int(v['text'].split()[0]) <= 900000:
            p.append('확정된 망의 첫 블록 문구는 «비트코인 높이 블록해시» 여야 함')
        got = anchor_from_header(v['anchor_header'])
        if isinstance(got, str):
            p.append(got)
        else:
            if v['text'].split()[-1] != got[0]:
                p.append('첫 블록 문구의 해시가 보관한 비트코인 헤더의 해시와 다름')
            if v['time'] != start_from_anchor(got[1], net):
                p.append('첫 블록 시각이 비트코인 기준 블록 시각 + %d시간 정각 올림과 다름' % (ANCHOR_DELAY[net] // 3600))
        if not (1735689600 <= v['time'] < 2**32):
            p.append('확정된 망의 첫 블록 시각이 비정상')
        t = target(bits)
        if t is None or t > POW_LIMIT:
            p.append('시작 난이도가 powLimit 밖')
        from worklib import Work
        w = Work(b'\0' * 32, threads=1)
        pw = w.hash(h)
        w.close()
        if int.from_bytes(pw, 'little') > t:
            p.append('첫 블록이 작업증명을 통과하지 못함')
    # .inc 에 그대로 들어가는 값은 확정 여부와 상관없이 본다(C++ 소스에 엉뚱한 글자가 들어가지 않게).
    if not isinstance(v['dns_seeds'], list) or not all(isinstance(s, str) and len(s) <= 253 and re.fullmatch(
            r'[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+', s) for s in v['dns_seeds']):
        p.append('DNS 시드 이름이 이상함')
    if not isinstance(v['fixed_seeds_hex'], str) or not re.fullmatch('([0-9a-f]{2})*', v['fixed_seeds_hex']) or len(v['fixed_seeds_hex']) > 2 * 4096:
        p.append('고정 시드는 짝수 길이 hex, 4096바이트 이하')
    if isinstance(v['dns_seeds'], list) and (len(v['dns_seeds']) > 16 or len(set(v['dns_seeds'])) != len(v['dns_seeds'])):
        p.append('DNS 시드는 16개 이하, 중복 없이')
    if not (isinstance(v['time'], int) and 0 <= v['time'] < 2 ** 32 and isinstance(v['nonce'], int) and 0 <= v['nonce'] < 2 ** 32):
        p.append('시각·nonce 는 32비트 정수')
    if not re.fullmatch('[0-9a-f]{8}', str(v['bits'])) or not re.fullmatch('[0-9a-f]{64}', str(v['hash'])):
        p.append('bits·hash 형식이 틀림')
    return p


def render(data):
    out = ['// Made by tools/launch_freeze.py from launch/qgtm-launch.json. Do not edit.',
           '// final=false: the values are placeholders and a node refuses to run that chain.']
    for net in NETS:
        v = data[net]
        name = {'main': 'QGTM_MAIN_LAUNCH', 'test': 'QGTM_TEST_LAUNCH'}[net]
        roots = ',\n'.join('        uint256{"%s"}' % bytes.fromhex(r)[::-1].hex() for r in v['founding_roots'])
        seeds = ', '.join('"%s"' % s for s in v['dns_seeds'])
        fixed = ', '.join('0x' + v['fixed_seeds_hex'][i:i + 2] for i in range(0, len(v['fixed_seeds_hex']), 2))
        out += ['static const QgtmLaunch %s{' % name,
                '    .final = %s,' % ('true' if v['final'] else 'false'),
                '    .text = "%s",' % v['text'],
                '    .time = %d,' % v['time'],
                '    .nonce = %d,' % v['nonce'],
                '    .bits = 0x%s,' % v['bits'],
                '    .hash = "%s",' % v['hash'],
                '    .founding_roots = {\n%s},' % roots,
                '    .dns_seeds = {%s},' % seeds,
                '    .fixed_seeds = {%s},' % fixed,
                '};']
    return '\n'.join(out) + '\n'


def save(data):
    for net in NETS:
        p = validate(net, data[net])
        if p:
            sys.exit('%s: %s' % (net, '; '.join(p)))
    # 둘 다 임시 파일에 다 쓴 뒤 바꿔 끼운다. 그 사이에 죽어도 check(all.sh launch_values)가 불일치를 잡는다.
    JSON_PATH.parent.mkdir(exist_ok=True)
    tmp = [(inc_path(), render(data)), (JSON_PATH, json.dumps(data, indent=1, ensure_ascii=False) + '\n')]
    for path, text in tmp:
        pathlib.Path(str(path) + '.tmp').write_text(text)
    for path, _ in tmp:
        os.replace(str(path) + '.tmp', path)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('write')
    c = sub.add_parser('check')
    c.add_argument('--online', action='store_true',
                   help='확정된 망의 기준 블록을 공개 탐색기 2곳에 다시 물어 높이 H 의 블록인지 확인(출시 묶음 서명 전 필수)')
    f = sub.add_parser('freeze')
    f.add_argument('net', choices=NETS)
    f.add_argument('--anchor-height', type=int, required=True, help='공지한 비트코인 높이 H')
    f.add_argument('--anchor-header', required=True, help='비트코인 H 블록 헤더 80바이트(160자리 hex) — 해시·시각은 여기서 계산')
    f.add_argument('--bits', required=True)
    f.add_argument('--nonce', type=int)
    f.add_argument('--hps', type=float, required=True)
    g = f.add_mutually_exclusive_group(required=True)
    g.add_argument('--roots')
    g.add_argument('--public-roots', action='store_true')
    f.add_argument('--dns-seed', action='append', default=[])
    f.add_argument('--fixed-seeds-hex', default='')
    a = ap.parse_args()
    if a.cmd in ('write', 'freeze'):
        # 둘이 동시에 쓰면 한쪽 결과가 덮이거나 JSON·.inc 가 서로 다른 실행의 것이 된다 — 읽기부터 쓰기까지 잠근다
        import fcntl
        lock = open(str(JSON_PATH) + '.lock', 'w')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('다른 launch_freeze 가 실행 중 — 끝난 뒤 다시')
    data = load()
    if a.cmd == 'write':
        save(data)
        print('작성', inc_path())
    elif a.cmd == 'check':
        bad = [f'{n}: {x}' for n in NETS for x in validate(n, data[n])]
        if not inc_path().exists() or inc_path().read_text() != render(data):
            bad.append('.inc 가 JSON 과 다름 — launch_freeze.py write')
        if a.online:
            for n in NETS:
                if data[n]['final'] and not validate(n, data[n]):
                    height, block_hash = data[n]['text'].split()
                    problem = anchor_height_matches(int(height), block_hash)
                    if problem:
                        bad.append(f'{n}: {problem}')
        for n in NETS:
            print(n, '확정' if data[n]['final'] else '미확정(자리값 — 이 망으로는 노드가 시작하지 않음)', data[n]['hash'][:16])
        if bad:
            sys.exit('\n'.join(bad))
        print('일치')
    else:
        if a.net == 'main' and a.public_roots:
            sys.exit('메인넷은 관리자 키의 공개 루트 파일(--roots)만 받는다')
        roots = public_roots(a.net) if a.public_roots else \
            [l.strip().lower() for l in open(a.roots) if l.strip() and not l.startswith('#')]
        if not re.fullmatch('[0-9a-f]{8}', a.bits.lower()):
            sys.exit('--bits 는 8자리 hex(compact): %s' % a.bits)
        bits = int(a.bits, 16)
        if not 900000 < a.anchor_height < 10 ** 8:
            sys.exit('비트코인 기준 블록 높이가 틀림(900000 초과): %d' % a.anchor_height)
        a.anchor_header = a.anchor_header.lower()
        got = anchor_from_header(a.anchor_header, now=int(time.time()))
        if isinstance(got, str):
            sys.exit(got)
        problem = anchor_height_matches(a.anchor_height, got[0])
        if problem:
            sys.exit(problem)
        a.text = '%d %s' % (a.anchor_height, got[0])
        a.time = start_from_anchor(got[1], a.net)
        if a.time <= time.time():
            sys.exit('출시 시각이 이미 지났다: %d' % a.time)
        if target(bits) is None or target(bits) > POW_LIMIT:
            sys.exit('시작 난이도가 잘못된 compact 값이거나 powLimit 밖')
        if not a.hps > 0:
            sys.exit('--hps 는 0 보다 커야 한다')
        sec = 2 ** 256 / target(bits) / a.hps
        if not 60 <= sec <= 240:
            sys.exit('시작 난이도가 측정 속도와 안 맞음: %.0f H/s 로 블록 하나에 %.0f초(60~240초여야 함)' % (a.hps, sec))
        nonce = a.nonce
        if nonce is None:
            from worklib import Work
            w = Work(b'\0' * 32, threads=2)
            nonce = w.grind(genesis_header(a.text, a.time, bits, 0), target(bits))
            w.close()
            if nonce is None:
                sys.exit('nonce 를 찾지 못함')
        data[a.net] = {'final': True, 'text': a.text, 'time': a.time, 'bits': '%08x' % bits, 'nonce': nonce,
                       'hash': sha256d(genesis_header(a.text, a.time, bits, nonce))[::-1].hex(),
                       'founding_roots': roots, 'dns_seeds': a.dns_seed, 'fixed_seeds_hex': a.fixed_seeds_hex.lower(), 'anchor_header': a.anchor_header}
        save(data)
        print(a.net, '확정', data[a.net]['hash'], 'nonce', nonce, '시작', time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(a.time)))


if __name__ == '__main__':
    main()
