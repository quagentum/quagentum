#!/usr/bin/env python3
"""코인 망 감시 시험 — 실제 노드 2개로 항목마다 나쁜 상태를 만들어 잡는지, 정상이면 조용한지 본다.
실행: tests/run.sh chain_test.py"""
import io, json, os, tempfile, contextlib
import labnode
from labnode import *
from pq import Address
import chain_watch as W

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
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
MINERS = [Address(f'chain-miner-{i}'.encode()).address() for i in range(3)]
link(A, B)
DATA = str(A.dir)
cfg = dict(W.DEFAULTS, window=5, long_window=40, conc_window=30, conc_min_blocks=10)
state = {}
look = lambda **k: W.measure(A.rpc, state, dict(cfg, **k.pop('cfg', {})), DATA, **k)
lv = lambda r: {k: v['level'] for k, v in r.items()}

def mine_step(n, step, addr, others=(B,)):
    """블록 사이 시각을 step 초로 정해 캔다(채굴력이 늘거나 준 것과 같은 모양)."""
    for _ in range(n):
        t = A('getblockheader', A('getbestblockhash'))['time'] + step
        settime([A, *others], t)
        A('generatetoaddress', 1, addr, 1000000)
        same(A, *others)

# 세 곳이 번갈아 40블록을 120초 간격으로 캔다 = 건강한 망
for i in range(40):
    mine_step(1, 120, MINERS[i % 3])

@test('건강한 망: 연결 1개(최소 2) 말고는 전부 ✅, 창립 출력은 캔 사람으로 안 센다')
def _():
    r = look()
    want = dict(height='ok', interval='ok', hashrate='ok', peers='warn', clock='ok', disk='ok', concentration='ok')
    assert lv(r) == want, lv(r)
    assert r['concentration']['miners'] == 3, r['concentration']
    assert r['peers']['value'] == 1
    return r['concentration']['msg']

@test('연결 2개 기준을 1로 낮추면 전부 ✅ (기준값이 실제로 쓰인다)')
def _():
    assert set(lv(look(cfg={'min_peers': 1})).values()) == {'ok'}

@test('끝 블록 30분 정지 → ⚠️, 60분 → 🔴, 새 블록이 오면 ✅')
def _():
    t0 = state['tip_seen_at']
    assert look(now=t0 + 1801)['height']['level'] == 'warn'
    assert look(now=t0 + 3601)['height']['level'] == 'crit'
    mine_step(1, 120, MINERS[0])
    assert look()['height']['level'] == 'ok'

@test('한 주소가 몰아 캐면 집중도 ⚠️(40%↑)·🔴(50%↑)')
def _():
    seen = []
    for _ in range(20):                      # MINERS[1] 만 캐서 몫을 한 블록씩 올리며, 단계마다 판정을 본다
        mine_step(1, 120, MINERS[1])
        c = look()['concentration']; seen.append((c['value'], c['level']))
        want = 'crit' if c['value'] >= 0.5 else 'warn' if c['value'] >= 0.4 else 'ok'
        assert c['level'] == want, c
        if c['level'] == 'crit':
            break
    assert {l for _, l in seen} >= {'ok', 'warn', 'crit'}, seen
    return ' → '.join(f'{v:.0%}{W.MARK[l]}' for v, l in seen)

@test('블록 간격이 목표의 3배를 넘으면 ⚠️(채굴력이 빠졌다)')
def _():
    mine_step(6, 400, MINERS[2])
    r = look(); assert r['interval']['level'] == 'warn', r['interval']
    return r['interval']['msg']

@test('채굴력 급변: 최근 블록이 갑자기 빨라지면 ⚠️/🔴 와 권장 확인 수')
def _():
    mine_step(6, 12, MINERS[0])
    r = look(); h = r['hashrate']
    assert h['level'] in ('warn', 'crit') and h['value'] >= 3, h
    return h['msg']

@test('연결 0 → 🔴')
def _():
    A('setnetworkactive', False); until(lambda: A('getconnectioncount') == 0, 30, '끊기')
    try:
        assert look()['peers']['level'] == 'crit'
    finally:
        A('setnetworkactive', True); link(A, B)

@test('한 항목을 못 재면 그 항목만 ❔, 나머지는 잰다(초록으로 접지 않는다)')
def _():
    def broken(m, *p, **k):
        if m == 'getnetworkinfo':
            raise RuntimeError('boom')
        return A.rpc(m, *p, **k)
    r = W.measure(broken, state, cfg, DATA)
    assert r['clock']['level'] == 'unknown' and r['disk']['level'] == 'ok', lv(r)

def run_main(st, *extra, port=None):
    buf = io.StringIO()
    args = ['--rpc', f'127.0.0.1:{port or A.port}', '--cookie', str(A.dir / 'labreg/.cookie'), '--datadir', DATA,
            '--state', st, '--once', '--dry', '--window', '5', '--long-window', '40', '--conc-window', '30', *extra]
    with contextlib.redirect_stdout(buf):
        rc = W.main(args)
    return rc, buf.getvalue()

@test('알림은 바뀔 때만: 처음 1번, 같은 상태로 다시 돌면 0번, 경보 있으면 종료 1')
def _():
    st = os.path.join(tempfile.mkdtemp(dir='/data'), 's.json')
    rc1, o1 = run_main(st); rc2, o2 = run_main(st)
    assert rc1 == rc2 == 1, (rc1, rc2)
    assert o1.count('[DRY 알림]') == 1 and o2.count('[DRY 알림]') == 0, (o1, o2)
    rc3, o3 = run_main(st, '--min-peers', '1', '--conc-warn', '0.99', '--conc-crit', '1.0', '--swing', '1000', '--swing-crit', '2000', '--interval-mult', '100')
    assert rc3 == 0 and o3.count('[DRY 알림]') == 1 and '✅' in o3, o3   # 좋아진 것도 한 번 알린다
    return o1.splitlines()[0]

@test('노드를 못 읽으면 종료 2, 3회째에 알림')
def _():
    st = os.path.join(tempfile.mkdtemp(dir='/data'), 's.json')
    outs = [run_main(st, port=1) for _ in range(3)]
    assert [rc for rc, _ in outs] == [2, 2, 2]
    assert sum(o.count('[DRY 알림]') for _, o in outs) == 1
    assert json.load(open(st))['fails'] == 3

for n in (A, B):
    n.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
