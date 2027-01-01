#!/usr/bin/env python3
"""주소 파일 이동 도구(tools/addr_file.py) 시험. 실행: tests/run.sh addr_file_test.py
노드에서 실제로 받은 주소로: 정상 이동 · 한 글자 변조 전수 · 다른 망/종류 · sha256·형식 변조 · 출력에 주소 전체 없음."""
import hashlib, json, os, subprocess, sys, time
from labnode import *
sys.path.insert(0, str(ROOT / os.environ.get('LAB_SRC', 'node') / 'test/functional'))  # 대조용 주소 인코더(원본 시험 도구)
from test_framework.segwit_addr import encode_segwit_address

TOOL = ROOT / 'tools/addr_file.py'
A = Node(0).start('-mocktime=1797331403'); A('createwallet', 'w')
W = DATA / 'af'; W.mkdir(exist_ok=True)
CK = str(A.dir / 'labreg/.cookie')
results = []


def tool(*args):
    r = subprocess.run([sys.executable, '-I', TOOL, *map(str, args)], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr


def test(name):
    def deco(f):
        t = time.time()
        try:
            d = f() or ''; ok = True
        except Exception as e:
            ok, d = False, f'{type(e).__name__}: {e}'
        results.append({'name': name, 'ok': ok, 'detail': str(d)[:300]})
        print('PASS' if ok else 'FAIL', f'{time.time() - t:6.1f}s', name, '|', str(d)[:300], flush=True)
    return deco


card = W / 'card.txt'
state = {}


@test('make → check → install: 노드 주소가 채굴기 주소 파일에 그대로, 세 단계 지문이 같다')
def _():
    c, o1 = tool('make', '--chain', 'labreg', '--rpcport', A.port, '--cookie', CK, '--wallet', 'w', card); assert c == 0, o1
    addr = card.read_text().split('\n')[2].split('=', 1)[1]; state['addr'] = addr
    assert A('getaddressinfo', addr)['ismine']
    c, o2 = tool('check', '--chain', 'labreg', card); assert c == 0, o2
    dest = W / 'payout.txt'; dest.write_text('옛 주소\n')
    c, o3 = tool('install', '--chain', 'labreg', card, dest); assert c == 0, o3
    assert dest.read_text() == addr + '\n' and dest.read_text().strip() == addr   # 채굴기는 read_text().strip()
    assert A('validateaddress', dest.read_text().strip())['isvalid']
    fp = lambda o: o.split('지문 ')[1].split()[0]
    assert fp(o1) == fp(o2) == fp(o3), (o1, o2, o3)
    assert not list(W.glob('.*tmp*')), '임시 파일이 남음'
    return fp(o1)


@test('출력 어디에도 주소 전체가 없다(베끼거나 걸러서 옮길 길이 없음)')
def _():
    outs = [tool('check', '--chain', 'labreg', card)[1], tool('install', '--chain', 'labreg', card, W / 'p2.txt')[1]]
    assert all(state['addr'] not in o for o in outs), outs
    c, o = tool('make', '--chain', 'labreg', '--rpcport', A.port, '--cookie', CK, '--wallet', 'w', W / 'card2.txt')
    assert c == 0 and (W / 'card2.txt').read_text().split('\n')[2].split('=', 1)[1] not in o
    return 'make·check·install 3종'


def bad(text, why, raw=None):
    f = W / 'bad.txt'
    f.write_bytes(raw if raw is not None else text.encode())
    c, o = tool('check', '--chain', 'labreg', f)
    assert c == 2 and '거부' in o, (why, c, o)
    c2, o2 = tool('install', '--chain', 'labreg', f, W / 'never.txt')
    assert c2 == 2 and not (W / 'never.txt').exists(), (why, o2)
    return o.strip().split('거부: ')[-1]


def mk(chain, addr, sha=None):
    return f'QGTM-ADDRESS-1\nchain={chain}\naddress={addr}\nsha256={sha or hashlib.sha256(addr.encode()).hexdigest()}\n'


@test('한 글자 변조 전수: 모든 위치 × 다른 글자 3개 → 전부 거부(sha256 도 맞춰 준 경우까지)')
def _():
    a = state['addr']; cs = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'; n = 0
    for i in range(len('qlabrt1'), len(a)):
        for ch in [x for x in cs if x != a[i]][:3]:
            m = a[:i] + ch + a[i + 1:]
            bad(mk('labreg', m), f'pos {i}'); n += 1     # sha256 을 변조 주소에 맞춰 줘도 체크섬이 잡는다
    return f'{n}건 거부'


@test('다른 망·다른 종류·대문자 주소는 거부')
def _():
    prog = bytes.fromhex(hashlib.sha256(b'x').hexdigest())
    why = [bad(mk('labreg', encode_segwit_address('qlab', 2, prog)), '다른 망 lab'),
           bad(mk('labreg', encode_segwit_address('qgtm', 2, prog)), '메인넷 주소'),
           bad(mk('labreg', encode_segwit_address('qlabrt', 0, prog)), 'v0'),
           bad(mk('labreg', encode_segwit_address('qlabrt', 1, prog)), 'v1'),
           bad(mk('labreg', state['addr'].upper()), '대문자')]
    c, o = tool('check', '--chain', 'qgtm', card); assert c == 2, o      # 카드 망 ≠ 지정 망
    return why


@test('형식 변조: sha256·공백·BOM·잘림·순서·줄 추가·바뀐 주소+옛 sha → 거부, CRLF 는 허용')
def _():
    a, good = state['addr'], card.read_text()
    other = A.wallet('w')('getnewaddress')
    why = [bad(mk('labreg', a, '0' * 64), 'sha'),
           bad(mk('labreg', other, hashlib.sha256(a.encode()).hexdigest()), '다른 정상 주소 + 옛 sha'),
           bad(good.replace('address=', 'address= '), '공백'),
           bad(good.rstrip('\n') + ' \n', '끝 공백'),
           bad('', 'BOM', b'\xef\xbb\xbf' + good.encode()),
           bad(good[:-1], '잘림'),
           bad(good[:len(good) // 2], '반쪽'),
           bad('\n'.join([good.split('\n')[0], good.split('\n')[2], good.split('\n')[1], good.split('\n')[3], '']), '순서'),
           bad(good + 'note=x\n', '줄 추가'),
           bad(good.replace('QGTM-ADDRESS-1', 'QGTM-ADDRESS-2'), '머리')]
    f = W / 'crlf.txt'; f.write_bytes(good.replace('\n', '\r\n').encode())
    c, o = tool('check', '--chain', 'labreg', f); assert c == 0, o
    return why


@test('make 는 있는 카드를 덮어쓰지 않는다')
def _():
    before = card.read_text()
    c, o = tool('make', '--chain', 'labreg', '--rpcport', A.port, '--cookie', CK, '--wallet', 'w', card)
    assert c == 2 and card.read_text() == before, o
    return o.strip()


A.stop()
ok = all(r['ok'] for r in results)
(ROOT / 'results/addr_file.json').write_text(json.dumps({'ok': ok, 'when': int(time.time()), 'results': results}, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok else 'FAIL', f'{sum(r["ok"] for r in results)}/{len(results)}')
sys.exit(0 if ok else 1)
