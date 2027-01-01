#!/usr/bin/env python3
"""창립 몫(founding) 주소 48개를 «셋 중 둘» 서명으로 만든다. 키는 오프라인 기기 셋에서 각자 만들고, 기기 사이에는 파일만 옮긴다.

  founding_kit.py keys    --chain C --rpcport P --cookie F [--wallet W] --holder A|B|C <키 파일>
      (보관자 기기, 망에 붙지 않은 노드) 지갑에서 새 양자내성 공개키 48개를 받아 키 파일에 쓴다. 비밀키는 지갑 밖으로 나가지 않는다.
  founding_kit.py combine --chain C --rpcport P --cookie F <A 키 파일> <B 키 파일> <C 키 파일> <루트 파일> <설명자 파일>
      (오프라인 노드 아무것이나, 지갑 불필요) 기간 i 마다 qescrow(A_i,B_i,C_i,A_i,NEVER) — 셋 중 둘 서명, 혼자 쓰는 길(환불)은
      닿을 수 없는 높이라 없다. 루트 파일(launch_freeze.py freeze --roots 가 읽는 형식)과 설명자 파일(지출할 때 쓴다)을 만든다.
  founding_kit.py verify  --chain C --rpcport P --cookie F <A> <B> <C> <루트 파일> <설명자 파일>
      다른 사람이 다른 기기에서 처음부터 다시 만들어 두 파일이 바이트까지 같은지 본다.

화면에는 지문만 나온다(키·루트 전체를 베끼거나 grep 으로 옮길 길을 두지 않는다). 쓰기는 임시 파일 → fsync → 이름 바꾸기.
"""
import argparse, hashlib, os, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from rpc import Rpc

PERIODS = 48
NEVER = 499_999_999          # 잠금 시각 규칙에서 «높이»로 읽히는 가장 큰 값 — 2분 블록으로 약 1900년 뒤
HOLDERS = ('A', 'B', 'C')
KEY_RE = re.compile(r'[0-9a-f]{64,8192}')
fp = lambda b: hashlib.sha256(b).hexdigest()[:16]


def write_atomic(path, data):
    tmp = f'{path}.tmp{os.getpid()}'
    with open(tmp, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.chmod(tmp, 0o644); os.replace(tmp, path)
    if open(path, 'rb').read() != data:
        sys.exit(f'{path}: 다시 읽은 내용이 다르다')


def body_with_sum(lines):
    b = '\n'.join(lines) + '\n'
    return (b + f'sha256={hashlib.sha256(b.encode()).hexdigest()}\n').encode()


def read_keys(path, chain):
    raw = open(path, 'rb').read()
    try:
        text = raw.decode('ascii')
    except UnicodeDecodeError:
        sys.exit(f'{path}: ASCII 가 아님')
    lines = text.split('\n')
    if lines[-1] != '' or len(lines) != PERIODS + 5:
        sys.exit(f'{path}: 줄 수가 틀림')
    head, keys, tail = lines[:3], lines[3:3 + PERIODS], lines[3 + PERIODS]
    if head[0] != 'QGTM-FOUNDING-KEYS-1' or head[1] != f'chain={chain}' or not re.fullmatch('holder=[ABC]', head[2]):
        sys.exit(f'{path}: 머리가 틀림(형식·망·보관자)')
    if tail != 'sha256=' + hashlib.sha256(('\n'.join(lines[:3 + PERIODS]) + '\n').encode()).hexdigest():
        sys.exit(f'{path}: sha256 불일치(바뀌었거나 잘림)')
    out = []
    for i, k in enumerate(keys):
        m = re.fullmatch(rf'key{i}=([0-9a-f]+)', k)
        if not m or not KEY_RE.fullmatch(m.group(1)):
            sys.exit(f'{path}: key{i} 형식이 틀림')
        out.append(m.group(1))
    if len(set(out)) != PERIODS:
        sys.exit(f'{path}: 같은 키가 두 번 있음')
    return head[2][-1], out


def build(rpc, chain, files):
    holders = [read_keys(f, chain) for f in files]
    if [h for h, _ in holders] != list(HOLDERS):
        sys.exit('키 파일은 A·B·C 순서로 하나씩')
    allkeys = [k for _, ks in holders for k in ks]
    if len(set(allkeys)) != len(allkeys):
        sys.exit('서로 다른 보관자 파일에 같은 키가 있음(같은 지갑에서 두 번 만든 것)')
    roots, descs = ['# QGTM founding roots (2-of-3), chain=' + chain], ['# QGTM founding descriptors (2-of-3), chain=' + chain]
    for i in range(PERIODS):
        a, b, c = (ks[i] for _, ks in holders)
        d = rpc('getdescriptorinfo', f'qescrow({a},{b},{c},{a},{NEVER})')['descriptor']
        addr = rpc('deriveaddresses', d)[0]
        spk = rpc('validateaddress', addr)
        if not spk.get('isvalid') or spk.get('witness_version') != 2 or len(spk.get('witness_program', '')) != 64:
            sys.exit(f'기간 {i}: 양자내성(v2·32바이트) 주소가 아님')
        roots.append(spk['witness_program']); descs.append(f'{i} {addr} {d}')
    if len(set(roots[1:])) != PERIODS:
        sys.exit('루트가 겹침')
    return '\n'.join(roots).encode() + b'\n', '\n'.join(descs).encode() + b'\n'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0]); sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('keys', 'combine', 'verify'):
        s = sub.add_parser(name)
        s.add_argument('--chain', required=True, choices=('labreg', 'lab', 'qgtmtest', 'qgtm'))
        s.add_argument('--rpcport', type=int, required=True); s.add_argument('--cookie', required=True)
        if name == 'keys':
            s.add_argument('--wallet', default=''); s.add_argument('--holder', required=True, choices=HOLDERS); s.add_argument('out')
        else:
            s.add_argument('a'); s.add_argument('b'); s.add_argument('c'); s.add_argument('roots'); s.add_argument('descs')
    a = p.parse_args(argv)
    rpc = Rpc('127.0.0.1', a.rpcport, a.cookie)
    if a.cmd == 'keys':
        if rpc('getconnectioncount') != 0:
            sys.exit('이 노드가 망에 붙어 있다 — 보관자 키는 망에 붙지 않은 노드에서만 만든다')
        if a.wallet:
            rpc.path = '/wallet/' + a.wallet
        keys = [rpc('getnewpqkey') for _ in range(PERIODS)]
        data = body_with_sum(['QGTM-FOUNDING-KEYS-1', f'chain={a.chain}', f'holder={a.holder}', *(f'key{i}={k}' for i, k in enumerate(keys))])
        write_atomic(a.out, data); read_keys(a.out, a.chain)
        print(f'보관자 {a.holder} 키 {PERIODS}개 · 파일 지문 {fp(data)}')
        return 0
    roots, descs = build(rpc, a.chain, (a.a, a.b, a.c))
    if a.cmd == 'combine':
        write_atomic(a.roots, roots); write_atomic(a.descs, descs)
        print(f'루트 {PERIODS}개 · 루트 파일 지문 {fp(roots)} · 설명자 파일 지문 {fp(descs)}')
        return 0
    same = open(a.roots, 'rb').read() == roots and open(a.descs, 'rb').read() == descs
    print(('일치' if same else '불일치') + f' · 다시 만든 루트 지문 {fp(roots)} · 설명자 지문 {fp(descs)}')
    return 0 if same else 1


if __name__ == '__main__':
    sys.exit(main())
