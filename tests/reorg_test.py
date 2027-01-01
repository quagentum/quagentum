#!/usr/bin/env python3
"""되돌림 감시 시험 — 두 노드를 끊어 따로 캐게 한 뒤 다시 이어 실제 되돌림을 만든다.
실행: tests/run.sh reorg_test.py"""
import json, os, tempfile
import labnode
from labnode import *
from pq import Address
import reorg_watch as W

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco

A, B = (Node(i).start('-mocktime=1797331403', '-disablewallet') for i in range(2))
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']  # 공용 mine() 의 시각 기준(pq_test 와 같다)
ME = Address(b'reorg-miner').address()
MB = Address(b'reorg-miner-b').address()  # 같은 주소·같은 시각·같은 높이면 두 노드가 «똑같은» 블록을 캐서 갈라지지 않는다
link(A, B); mine(A, 10, ME, (B,)); same(A, B)
def split(on):
    """가르기/잇기. disconnectnode 만으로는 주소록에서 스스로 다시 붙는다 → 망 자체를 끈다."""
    if on:
        for n in (A, B):
            n('setnetworkactive', False)
        until(lambda: A('getconnectioncount') == B('getconnectioncount') == 0, 30, '가르기')
    else:
        for n in (A, B):
            n('setnetworkactive', True)
        link(A, B)

state = {}
look = lambda: W.check(A.rpc, state, 2, 6)
kinds = lambda ev: [(e['kind'], e.get('depth') or e.get('branchlen'), e['level']) for e in ev]

@test('기준선·정상 진행은 사건 0')
def _():
    assert look() == []
    mine(A, 2, ME, (B,)); ev = look(); assert ev == [], kinds(ev)
    return f"높이 {state['height']}"

@test('2블록 되돌림 → ⚠️ 1건(옛 가지를 경쟁 가지로 또 알리지 않음)')
def _():
    split(True); mine(A, 2, ME); look()
    mine(B, 4, MB); split(False); same(A, B)
    ev = look(); assert kinds(ev) == [('reorg', 2, 'warn')], kinds(ev)
    return ev[0]['msg']

@test('1블록 되돌림은 경보 아님(흔한 일)')
def _():
    split(True); mine(A, 1, ME); look()
    mine(B, 3, MB); split(False); same(A, B)
    ev = look(); assert kinds(ev) == [('reorg', 1, None)], kinds(ev)

@test('지는 경쟁 가지 공개 → 경쟁 가지 ⚠️ (되돌림 없음)')
def _():
    split(True); mine(B, 3, MB); mine(A, 5, ME); look()
    split(False); same(A, B)
    until(lambda: any(t['branchlen'] == 3 and t['status'] in W.FORK_STATUSES for t in A('getchaintips')), 30, '경쟁 가지 수신')
    ev = look(); assert kinds(ev) == [('fork', 3, 'warn')], kinds(ev)
    ev = look(); assert ev == [], ('같은 가지 두 번', kinds(ev))
    return ev

@test('6블록 되돌림 → 🔴')
def _():
    split(True); mine(A, 6, ME); look()
    mine(B, 8, MB); split(False); same(A, B, sec=180)
    ev = look(); assert kinds(ev) == [('reorg', 6, 'crit')], kinds(ev)
    assert state['max_depth'] == 6
    return ev[0]['msg']

@test('노드를 못 읽으면 실패로 남기고 3회째 알림, 종료 코드 2')
def _():
    st = os.path.join(tempfile.mkdtemp(dir='/data'), 's.json')
    args = ['--rpc', '127.0.0.1:1', '--cookie', str(A.dir / 'labreg/.cookie'), '--state', st, '--once', '--dry']
    rcs = [W.main(args) for _ in range(3)]
    assert rcs == [2, 2, 2], rcs
    assert json.load(open(st))['fails'] == 3

@test('한 번 실행(--once --dry)이 상태 파일을 쓰고 0 으로 끝남')
def _():
    st = os.path.join(tempfile.mkdtemp(dir='/data'), 's.json')
    args = ['--rpc', f'127.0.0.1:{A.port}', '--cookie', str(A.dir / 'labreg/.cookie'), '--state', st, '--once', '--dry']
    assert W.main(args) == 0 and json.load(open(st))['height'] == A('getblockcount')

for n in (A, B):
    n.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
