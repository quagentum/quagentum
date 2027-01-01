#!/usr/bin/env python3
"""받을 주소를 «파일로만» 옮긴다 — 손으로 베끼거나 화면 출력을 파이프(grep·tee)로 거르다 주소가 깨지는 일을 막는다.

  addr_file.py make    --chain labreg --rpcport 29443 --cookie <.cookie> [--wallet w] <카드파일>
      지갑에서 새 주소를 받아(내 지갑 주소인지 확인) 카드 파일에 쓴다. 주소는 화면에 전부 찍지 않는다.
  addr_file.py check   --chain labreg <카드파일>
      노드 없이 검사: 형식·망 접두사·bech32m 체크섬·양자내성 주소 종류(v2, 32바이트)·sha256. 지문을 보여 준다.
  addr_file.py install --chain labreg <카드파일> <채굴기 주소 파일>
      검사 → 채굴기용 주소 파일(--address-file)에 원자적으로 쓰고 다시 읽어 같은지 확인 → 지문을 보여 준다.

옮기는 쪽(make)과 받는 쪽(install)이 같은 지문을 보여야 한다. 두 지문을 눈으로 맞춰 본다.
주소 전체는 화면에 찍지 않는다(앞 10자·끝 6자·지문만) — 출력을 베끼거나 grep·tee 로 걸러 옮길 길 자체가 없다.
한 글자라도 바뀐 카드는 거부한다. 쓰기는 임시 파일 → fsync → 이름 바꾸기(중간에 끊겨도 반쪽 파일이 남지 않음).
카드 형식(줄 끝 LF 또는 CRLF, 그 밖의 공백·BOM 은 거부):
  QGTM-ADDRESS-1 / chain=<망> / address=<주소> / sha256=<주소 UTF-8 의 sha256>
"""
import argparse, hashlib, os, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

HRP = {'lab': 'qlab', 'labreg': 'qlabrt', 'qgtmtest': 'tqgtm', 'qgtm': 'qgtm'}   # 노드 kernel/chainparams.cpp 와 같다
CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
BECH32M = 0x2bc830a3
MAGIC = 'QGTM-ADDRESS-1'


class Bad(Exception):
    pass


def _polymod(values):
    g = (0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)
    c = 1
    for v in values:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ v
        for i in range(5):
            c ^= g[i] if (b >> i) & 1 else 0
    return c


def decode(addr, hrp):
    """BIP-350 bech32m 주소를 풀어 (증인 버전, 프로그램) — 어긋나면 Bad."""
    if addr != addr.lower():
        raise Bad('주소에 대문자가 있음')
    if not all(33 <= ord(ch) <= 126 for ch in addr) or len(addr) > 90:
        raise Bad('주소에 쓸 수 없는 글자 또는 너무 김')
    pos = addr.rfind('1')
    if pos < 1 or pos + 7 > len(addr):
        raise Bad('주소 형식이 아님')
    got_hrp, data = addr[:pos], addr[pos + 1:]
    if got_hrp != hrp:
        raise Bad(f'다른 망의 주소(접두사 {got_hrp!r}, 이 망은 {hrp!r})')
    if any(ch not in CHARSET for ch in data):
        raise Bad('주소에 bech32 가 아닌 글자')
    d = [CHARSET.find(ch) for ch in data]
    if _polymod([ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp] + d) != BECH32M:
        raise Bad('주소 체크섬이 맞지 않음(글자가 바뀌었음)')
    ver, five = d[0], d[1:-6]
    acc, bits, prog = 0, 0, []
    for v in five:
        acc, bits = (acc << 5) | v, bits + 5
        while bits >= 8:
            bits -= 8; prog.append((acc >> bits) & 0xff)
    if bits >= 5 or (acc << (8 - bits)) & 0xff:
        raise Bad('주소 데이터 끝이 맞지 않음')
    if ver != 2 or len(prog) != 32:
        raise Bad(f'양자내성 주소(증인 v2, 32바이트)가 아님: v{ver}, {len(prog)}바이트')
    return ver, bytes(prog)


def fingerprint(addr):
    h = hashlib.sha256(addr.encode()).hexdigest()
    return f'{addr[:10]}…{addr[-6:]}  지문 {h[:4]}-{h[4:8]}-{h[8:12]}'


def card(chain, addr):
    return f'{MAGIC}\nchain={chain}\naddress={addr}\nsha256={hashlib.sha256(addr.encode()).hexdigest()}\n'


def read_card(path, chain):
    raw = pathlib.Path(path).read_bytes()
    if len(raw) > 512:
        raise Bad('카드 파일이 너무 큼')
    if raw.startswith(b'\xef\xbb\xbf'):
        raise Bad('파일 앞에 BOM 이 붙음(편집기로 다시 저장된 파일)')
    try:
        text = raw.decode('ascii')
    except UnicodeDecodeError:
        raise Bad('ASCII 가 아닌 글자가 있음') from None
    lines = text.replace('\r\n', '\n').split('\n')
    if lines[-1] != '':
        raise Bad('마지막 줄바꿈이 없음(잘린 파일)')
    lines = lines[:-1]
    if len(lines) != 4 or lines[0] != MAGIC:
        raise Bad('카드 형식이 아님(줄 수 또는 첫 줄)')
    kv = {}
    for l, key in zip(lines[1:], ('chain', 'address', 'sha256')):
        if not l.startswith(key + '=') or l != l.strip() or ' ' in l or '\t' in l or '\r' in l:
            raise Bad(f'{key} 줄이 맞지 않음(공백·순서)')
        kv[key] = l[len(key) + 1:]
    if kv['chain'] != chain:
        raise Bad(f'카드의 망 {kv["chain"]!r} ≠ 지정한 망 {chain!r}')
    decode(kv['address'], HRP[chain])
    if hashlib.sha256(kv['address'].encode()).hexdigest() != kv['sha256']:
        raise Bad('sha256 이 주소와 맞지 않음(주소 또는 sha256 이 바뀜)')
    return kv['address']


def write_atomic(path, data, mode=0o600):
    path = pathlib.Path(path)
    tmp = path.with_name(f'.{path.name}.tmp{os.getpid()}')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        os.write(fd, data.encode()); os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('make', 'check', 'install'):
        s = sub.add_parser(name)
        s.add_argument('--chain', required=True, choices=sorted(HRP))
        if name == 'make':
            s.add_argument('--rpcport', type=int, required=True)
            s.add_argument('--cookie', required=True)
            s.add_argument('--wallet', default='')
        s.add_argument('card')
        if name == 'install':
            s.add_argument('dest')
    a = p.parse_args(argv)
    try:
        if a.cmd == 'make':
            from rpc import Rpc
            r = Rpc('127.0.0.1', a.rpcport, a.cookie)
            if a.wallet:
                r.path = f'/wallet/{a.wallet}'
            addr = r('getnewaddress')
            info = r('getaddressinfo', addr)
            if not (info.get('ismine') and info.get('solvable')):
                raise Bad('지갑이 이 주소의 주인이 아님')
            decode(addr, HRP[a.chain])
            if pathlib.Path(a.card).exists():
                raise Bad('카드 파일이 이미 있음 — 덮어쓰지 않는다')
            write_atomic(a.card, card(a.chain, addr))
            if read_card(a.card, a.chain) != addr:
                raise Bad('쓴 카드를 다시 읽으니 다름')
            print('카드 작성:', fingerprint(addr))
        elif a.cmd == 'check':
            print('카드 정상:', fingerprint(read_card(a.card, a.chain)))
        else:
            addr = read_card(a.card, a.chain)
            write_atomic(a.dest, addr + '\n', 0o644)
            back = pathlib.Path(a.dest).read_text()
            if back != addr + '\n' or read_card(a.card, a.chain) != addr:
                raise Bad('설치한 주소 파일을 다시 읽으니 다름')
            print('설치 완료:', fingerprint(addr))
    except Bad as e:
        print('거부:', e, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
