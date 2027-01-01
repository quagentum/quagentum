#!/usr/bin/env python3
"""백업·복구·업그레이드·되돌리기 예행 — 이전 판(build-prev, tools/build_prev.sh)과 지금 판(build-q)을 같은 데이터 폴더에 번갈아 켠다.
두 판은 합의 규칙이 같다(지금 판은 getsupplyinfo RPC 만 더했다). 합의가 바뀌는 판은 이 절차로 올리지 않는다 — 새 체인이다.
실행: tests/run.sh upgrade_test.py"""
import shutil, subprocess
import labnode
from labnode import *

LAST_T = [1797331403]
OLD, NEW = ROOT / 'build-prev' / 'bin', ROOT / 'build-q' / 'bin'   # 이전 판은 tools/build_prev.sh 로 만든다
assert (OLD.parent / 'PREV_SOURCE').is_file(), '이전 판이 없다 — tools/build_prev.sh 로 만든다'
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


class Versioned(Node):
    """같은 Node 지만 실행 파일 폴더를 고른다."""
    def __init__(self, i, bindir, datadir=None):
        super().__init__(i)
        self.bindir = bindir
        if datadir:
            self.dir = datadir; self.dir.mkdir(parents=True, exist_ok=True)
            self.rpc = Rpc('127.0.0.1', self.port, self.dir / self.chain / '.cookie')

    def start(self, *more):
        global BIN
        saved = labnode.BIN
        labnode.BIN = self.bindir
        try:
            self.proc = subprocess.Popen([self.bindir / 'bitcoind', f'-chain={self.chain}', f'-datadir={self.dir}', f'-bind=127.0.0.1:{self.p2p}',
                                          f'-rpcport={self.port}', '-listenonion=0', '-natpmp=0', '-dnsseed=0', '-fixedseeds=0', '-rxcaches=1',
                                          '-rxthreads=2', '-dbcache=8', '-par=1', '-fallbackfee=0.0001', '-txindex=1', '-printtoconsole=0',
                                          f'-mocktime={LAST_T[0]}', *more])
            until(lambda: self.rpc('getblockcount') >= 0, 60, f'노드 {self.i} 시작 ({self.bindir.parent.name})')
        finally:
            labnode.BIN = saved
        return self

    def stop(self, kill=False):
        # 다시 켤 때 «미래 블록» 으로 보지 않게, 멈추기 전 끝 블록 시각을 기억한다
        LAST_T[0] = max(LAST_T[0], self('getblockheader', self('getbestblockhash'))['time'] + 1)
        super().stop(kill)

    def w(self, *a):
        return self.wallet('w')(*a)


def snapshot(n):
    """같은 체인인지 판정할 값들: 높이·끝 블록·UTXO 집합 해시·지갑 잔액."""
    u = n('gettxoutsetinfo', 'muhash')
    return {'height': n('getblockcount'), 'tip': n('getbestblockhash'), 'utxo': u['muhash'],
            'balance': n.w('getbalances')['mine']['trusted'] if 'w' in n('listwallets') else None}


version = lambda n: n('getnetworkinfo')['subversion']
DIR = DATA / 'main'
A = Versioned(0, OLD, DIR).start()
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
A('createwallet', 'w'); ME = A.w('getnewaddress')
mine(A, 115, ME)
A.w('sendtoaddress', A.w('getnewaddress'), 3); mine(A, 1, ME)
S = {}

@test('이전 판에는 새 RPC 가 없다(정말 다른 판을 켰다)')
def _():
    try:
        A('getsupplyinfo'); raise AssertionError('이전 판에 getsupplyinfo 가 있음')
    except RpcError as e:
        assert e.code == -32601, e.code
    S['old_ver'] = version(A); S['before'] = snapshot(A)
    return S['old_ver']

@test('백업: 지갑은 backupwallet, 체인 데이터는 노드를 멈춘 뒤 폴더째 복사')
def _():
    A.w('backupwallet', str(DATA / 'wallet.bak'))
    A.stop()
    shutil.copytree(DIR, DATA / 'cold-copy', ignore=shutil.ignore_patterns('.cookie', '*.lock', 'debug.log'))
    assert (DATA / 'wallet.bak').stat().st_size > 0
    return f"{sum(f.stat().st_size for f in (DATA / 'cold-copy').rglob('*') if f.is_file()) // 1024} KiB"

@test('복구 1: 복사본 폴더로 새 노드 → 같은 높이·끝 블록·UTXO·잔액')
def _():
    R = Versioned(1, NEW, DATA / 'cold-copy').start()
    try:
        R('loadwallet', 'w')
        got = snapshot(R); assert got == S['before'], (got, S['before'])
    finally:
        R.stop()

@test('복구 2: 빈 노드 + 지갑 백업 파일만 → 체인을 받아 오면 같은 잔액')
def _():
    E = Versioned(2, NEW, DATA / 'empty').start()
    A.start()
    try:
        link(A, E); same(A, E)
        E('restorewallet', 'w', str(DATA / 'wallet.bak'))
        assert E.w('getbalances')['mine']['trusted'] == S['before']['balance']
    finally:
        A.stop(); E.stop()

@test('업그레이드: 같은 폴더에 지금 판을 켜면 체인·지갑이 그대로이고 새 RPC 가 됨')
def _():
    global A
    A = Versioned(0, NEW, DIR).start(); A('loadwallet', 'w'); labnode.A = A
    assert snapshot(A) == S['before'], snapshot(A)
    assert version(A) != S['old_ver'] or A('getsupplyinfo')['height'] == S['before']['height']
    mine(A, 3, ME)                       # 새 판으로 블록을 더 쌓는다
    S['after_new'] = snapshot(A)
    A.stop()
    return f"높이 {S['after_new']['height']}"

@test('되돌리기: 같은 폴더에 이전 판을 다시 켜도 새 판이 쌓은 블록·지갑을 그대로 읽음')
def _():
    global A
    A = Versioned(0, OLD, DIR).start(); A('loadwallet', 'w'); labnode.A = A
    assert snapshot(A) == S['after_new'], (snapshot(A), S['after_new'])
    A('verifychain', 4, 0) or (_ for _ in ()).throw(AssertionError('verifychain 실패'))
    A.stop()

@test('되돌린 뒤 다시 올려도 같은 상태(왕복 2회)')
def _():
    global A
    for b in (NEW, OLD, NEW):
        A = Versioned(0, b, DIR).start(); A('loadwallet', 'w')
        assert snapshot(A) == S['after_new'], b
        A.stop()

print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
