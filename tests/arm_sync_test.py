#!/usr/bin/env python3
"""ARM64 노드 = x86 노드: 같은 체인을 같은 판정으로. 실행: tests/arm_test.sh  결과: results/arm_sync_test.json

한 컨테이너에서 x86 노드 A(그대로 실행)와 ARM64 노드 B(qemu-aarch64)를 띄운다. 망은 루프백뿐.
  1 A 가 블록 150개 + 양자내성 서명 거래 20건(10건은 B 지갑으로)을 만든다 → B 가 받아 RandomX 작업증명·서명·보상을 «ARM 으로» 검증해 같은 끝에 닿는다
  2 B 가 블록 20개 + 거래 5건을 만든다(ARM 이 RandomX 해시·받은 돈을 ARM 이 서명해 보냄) → A 가 받아들인다
  3 두 노드의 블록 해시(전 높이)·UTXO 집합 해시·총 발행량이 같고, verifychain 4 가 둘 다 참
"""
import json, os, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import labnode
from labnode import Node, until, link, ROOT, mine

OUT = ROOT / 'results/arm_sync_test.json'
ARM = ROOT / os.environ.get('ARM_BUILD', 'build-arm') / 'bin'
results = []


def check(name):
    def deco(f):
        t0 = time.time()
        try:
            d = f() or {}; ok = True
        except Exception as e:
            ok, d = False, {'error': f'{type(e).__name__}: {e}'}
        results.append({'name': name, 'ok': ok, 'sec': round(time.time() - t0, 1), **d})
        print('PASS' if ok else 'FAIL', f'{time.time() - t0:6.1f}s', name, '|', json.dumps(d, ensure_ascii=False)[:400], flush=True)
    return deco


t = time.time()
A = Node(0).start('-mocktime=1797331403')
B = Node(1, bin=ARM, prefix=('qemu-aarch64',)).start('-mocktime=1797331403')
print(f'두 노드 시작 ({time.time() - t:.0f}s)', flush=True)
labnode.A, labnode.T0 = A, A('getblockheader', A('getblockhash', 0))['time']
for n in (A, B):
    n('createwallet', 'w')
arch = {'A': A('getnetworkinfo')['subversion'], 'B': B('getnetworkinfo')['subversion']}


def sends(src, k, dst):
    for _ in range(k):
        src('sendtoaddress', dst('getnewaddress'), 1.25)


def same_everywhere():
    h = A('getblockcount')
    assert B('getblockcount') == h
    diff = [i for i in range(h + 1) if A('getblockhash', i) != B('getblockhash', i)]
    assert not diff, f'블록 해시가 다른 높이 {diff[:5]}'
    ua, ub = A('gettxoutsetinfo', 'hash_serialized_3'), B('gettxoutsetinfo', 'hash_serialized_3')
    assert ua['hash_serialized_3'] == ub['hash_serialized_3'] and ua['total_amount'] == ub['total_amount'], (ua, ub)
    return h, ua


@check('1 x86 이 만든 체인을 ARM 노드가 검증해 같은 끝에 닿는다')
def _():
    WA = A('getnewaddress')
    t0 = time.time(); mine(A, 120, WA)
    sends(A, 10, A); sends(A, 10, B)  # B 가 2번에서 쓸 성숙한 돈(블록 보상은 100블록 뒤에야 쓸 수 있다)
    mine(A, 30, WA)
    made = round(time.time() - t0, 1)
    B('setmocktime', A('getblockheader', A('getbestblockhash'))['time'])  # B 시계를 A 와 맞춘다(아니면 미래 블록으로 거부)
    link(A, B)
    t1 = time.time()
    until(lambda: B('getbestblockhash') == A('getbestblockhash'), 1800, 'ARM 노드가 따라옴')
    h, u = same_everywhere()
    return {'height': h, 'x86_mine_s': made, 'arm_sync_s': round(time.time() - t1, 1), 'address_kind': WA[:7], 'utxo': u['hash_serialized_3'][:16]}


@check('2 ARM 이 RandomX 로 캔 블록과 ARM 이 서명한 거래를 x86 노드가 받아들인다')
def _():
    WB = B('getnewaddress')
    t0 = time.time(); mine(B, 12, WB, (A,))
    sends(B, 5, A); mine(B, 8, WB, (A,))
    until(lambda: A('getbestblockhash') == B('getbestblockhash'), 600, 'x86 노드가 따라옴')
    h, u = same_everywhere()
    mined = [A('getblock', A('getblockhash', i), 2)['tx'][0]['vout'][0]['scriptPubKey'].get('address') for i in range(h - 19, h + 1)]
    assert all(m == WB for m in mined), '마지막 20블록이 ARM 노드 주소로 캐지지 않음'
    return {'height': h, 'arm_mine_s': round(time.time() - t0, 1), 'arm_blocks': len(mined), 'utxo': u['hash_serialized_3'][:16]}


@check('3 verifychain 4 — 두 노드 다 참, 총 발행량 같음')
def _():
    assert A('verifychain', 4, 0) and B('verifychain', 4, 0)
    h, u = same_everywhere()
    return {'height': h, 'total_amount': u['total_amount']}


for n in (A, B):
    try: n.stop()
    except Exception: pass
ok = all(r['ok'] for r in results)
OUT.write_text(json.dumps({'ok': ok, 'when': int(time.time()), 'nodes': arch, 'results': results}, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok else 'FAIL', f'{sum(r["ok"] for r in results)}/{len(results)}')
sys.exit(0 if ok else 1)
