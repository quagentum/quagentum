#!/usr/bin/env python3
"""발행 규칙을 실노드로 확인한다: 1사토시 초과 거부, 난이도에 따른 보상과 상한, 되돌림, 재시작·재색인, 처음부터 동기화.
실행: tests/run.sh emission_test.py"""
import labnode
from labnode import *
from pq import Address

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, f'(줄 {e.__traceback__.tb_next and e.__traceback__.tb_next.tb_lineno})', flush=True)
        return f
    return deco


OPT = ('-disablewallet', '-coinstatsindex=1')
A, B = (Node(i, *OPT).start('-mocktime=1797331403') for i in range(2))
labnode.A = A; labnode.T0 = T0 = A('getblockheader', A('getblockhash', 0))['time']
E, P = Emission(A), emission_ref.LABREG
me = Address(b'emission-miner'); ME, MB = me.address(), Address(b'emission-miner-b').address()
sat = lambda x: round(x * COIN)
tip = lambda n: n('getblockheader', n('getbestblockhash'))


def step(n, count, addr, gap):
    """앞 블록보다 gap 초 늦은 블록을 count 개. 120초보다 짧으면 난이도가 오르고, 길면 내린다."""
    for _ in range(count):
        settime([n], tip(n)['time'] + gap); n('generatetoaddress', 1, addr, 1000000)


def split():
    for n in (A, B):
        n('setnetworkactive', False)
    until(lambda: A('getconnectioncount') == B('getconnectioncount') == 0, 30, '가르기')


def join(sec=120):
    settime([A, B], max(tip(A)['time'], tip(B)['time']) + 1)
    for n in (A, B):
        n('setnetworkactive', True)
    link(A, B); same(A, B, sec=sec)


def submit(change=None):
    settime([A, B], tip(A)['time'] + 120)
    t = A('getblocktemplate', {'rules': ['segwit']}); want = E.next(t)
    assert t['coinbasevalue'] + sum(o['value'] for o in t.get('coinbase_required_outputs', [])) == want, (t['coinbasevalue'], want)
    if change:
        change(t)
    return A('submitblock', solve(*build(t, bytes(me.script), os.urandom(8)), bytes.fromhex(t['rx_key'])))


def agree(n, full=False):
    """노드의 누적 발행·보상이 기준 계산과 같은가. full 이면 모든 블록."""
    e, h = Emission(n), n('getblockcount')
    for k in range(1 if full else h, h + 1):
        x = n('getblockhash', k); reward, issued = e.at(x)
        assert sat(n('getblockheader', x)['chainissued']) == sat(n('getblock', x)['chainissued']) == issued, (k, issued)
        assert n('getblockstats', x, ['subsidy'])['subsidy'] == reward, (k, reward)
    return e.at(n('getbestblockhash'))


link(A, B); mine(A, 40, ME, (B,))


@test('처음 40블록: 첫 보상 10개, 누적·보상·받은 금액이 기준 계산과 같음')
def _():
    assert 'chainissued' not in A('getblockheader', A('getblockhash', 0)) and E.height(1) == (10 * COIN, 10 * COIN)
    agree(A, True)
    for k in range(1, 41):
        assert sum(sat(o['value']) for o in A('getblock', A('getblockhash', k), 2)['tx'][0]['vout']) == E.height(k)[0], k
    return f'40번 보상 {E.height(40)[0] / COIN}'


@test('1사토시라도 더 받으면 거부, 정확히 받으면 통과')
def _():
    def over(t): t['coinbasevalue'] += 1
    def old(t): t['coinbasevalue'] = 10 * COIN - t['coinbase_required_outputs'][0]['value']      # 옛 규칙의 10개
    r = [submit(over), submit(old), submit()]
    assert r == ['bad-cb-amount', 'bad-cb-amount', None], r
    same(A, B)


@test('덜 받아 간 몫은 되살아나지 않음')
def _():
    before = E.at(A('getbestblockhash'))[1]; gap = before - sat(A('gettxoutsetinfo')['total_amount'])
    def less(t): t['coinbasevalue'] -= COIN
    def back(t): t['coinbasevalue'] += COIN
    assert submit(less) is None
    reward, issued = agree(A); assert issued == before + reward
    assert issued - sat(A('gettxoutsetinfo')['total_amount']) == gap + COIN
    assert submit(back) == 'bad-cb-amount' and submit() is None
    same(A, B)


@test('난이도가 오르면 일한 만큼 더 받고 블록당 상한에서 멈춤, 내리면 다시 줄어듦')
def _():
    split(); low = agree(A)[0]; start = A('getblockcount'); step(A, 200, ME, 1)
    agree(A, True); shares, capped = [], 0
    for k in range(start + 1, A('getblockcount') + 1):
        w = emission_ref.work(int(A('getblockheader', A('getblockhash', k))['bits'], 16)); reward, issued = E.height(k); left = P['supply'] - (issued - reward)
        shares.append(w)
        if w * P['unit'] > P['cap']:
            capped += 1; assert reward == P['cap'] * left // P['supply'], (k, reward)
    top = agree(A)[0]; assert capped >= 50 and max(shares) >= 2 * P['cap'] // P['unit'] and top > 1.3 * low, (capped, max(shares), low, top)
    def over(t): t['coinbasevalue'] += 1
    assert submit(over) == 'bad-cb-amount', '상한에 걸린 블록'
    mine(A, 3, ME); assert agree(A)[0] < top / 1.3, (agree(A)[0], top)
    join()
    return f'보상 {low / COIN:.4f} → {top / COIN:.4f} → {agree(A)[0] / COIN:.4f}, 상한에 걸린 블록 {capped}개'


@test('되돌림: 같은 높이라도 가지마다 누적이 다르고, 이긴 가지의 값으로 바뀜')
def _():
    split(); fork = A('getblockcount'); step(A, 70, ME, 120); step(B, 120, MB, 1)
    a, b = agree(A), agree(B); side = [A('getblockheader', A('getblockhash', fork + 70))['chainissued'], B('getblockheader', B('getblockhash', fork + 70))['chainissued']]
    assert side[0] != side[1], side
    lost = A('getbestblockhash'); join()
    assert A('getbestblockhash') != lost and agree(A) == b != a and agree(A) == agree(B)
    assert sat(A('getblockheader', lost)['chainissued']) == a[1], '진 가지의 값은 그대로'
    assert submit() is None; same(A, B)
    x = A('getblockhash', fork + 1); split(); A('invalidateblock', x); assert A('getbestblockhash') == lost and agree(A) == a
    A('reconsiderblock', x); join(); agree(A)
    return f'높이 {fork + 70}: {side[0]} / {side[1]}'


@test('재시작·강제 종료·장부 재작성·전체 재색인 뒤에도 같은 값')
def _():
    for kill, more in ((False, ()), (True, ()), (False, ('-reindex-chainstate',)), (False, ('-reindex',))):
        A('gettxoutsetinfo'); flushed = A('getblockcount')                    # 여기까지는 디스크에 있다
        for _ in range(3):                                                    # 뒤의 3개는 강제 종료하면 잃을 수 있고, B 에서 다시 받아야 한다
            assert submit() is None; same(A, B)
        want = agree(A, True); best, total = B('getbestblockhash'), B('gettxoutsetinfo')['total_amount']; t = tip(A)['time'] + 1
        A.stop(kill=kill); A.start(f'-mocktime={t}', *more)
        until(lambda: A('getblockcount') >= flushed, 120, f'디스크에서 되찾기 {more}')
        link(A, B); until(lambda: A('getbestblockhash') == best, 120, f'되찾기 {more}')
        assert agree(A, True) == want and A('gettxoutsetinfo')['total_amount'] == total, (kill, more)
        E.known.clear(); assert submit() is None; same(A, B)                  # 되찾은 값으로 다음 블록도 맞게 만든다


@test('통계 색인: 남은 코인 + 사라진 코인 = 누적 발행')
def _():
    until(lambda: A('getindexinfo')['coinstatsindex']['synced'], 60, '통계 색인')
    for h in (1, 45, A('getblockcount')):
        s = A('gettxoutsetinfo', 'none', h); assert sat(s['total_amount']) + sat(s['total_unspendable_amount']) == E.height(h)[1], (h, s)


@test('빈 노드가 처음부터 받아도 같은 값')
def _():
    C = Node(2, *OPT).start(f"-mocktime={tip(A)['time'] + 1}")
    try:
        link(C, A); same(A, C); assert agree(C, True) == agree(A) and C('verifychain', 4, 0)
    finally:
        C.stop()
    return f"높이 {A('getblockcount')}, 누적 {agree(A)[1] / COIN}"


for n in (A, B):
    n.stop()


@test('시작 예고: 첫 블록 시각 전에는 재시작은 되고 채굴은 안 되며, 시각이 되면 첫 블록이 받아진다')
def _():
    D = Node(3, *OPT)
    for _ in range(2):                                                        # 두 번째가 재시작. 예전에는 «미래 블록»이라며 켜지지 않았다
        D.start(f'-mocktime={T0 - 86400}'); assert D('getblockcount') == 0
        D.stop()
    D.start(f'-mocktime={T0 - 86400}')
    try:
        for early in (86400, 601):
            settime([D], T0 - early)
            try: D('generatetoaddress', 1, ME, 1000000); raise AssertionError(f'시작 {early}초 전에 채굴됨')
            except RpcError as e: assert 'time-too-new' in str(e), e
        settime([D], T0 + 1); D('generatetoaddress', 1, ME, 1000000); assert D('getblockcount') == 1
    finally:
        D.stop()


@test('lab 값: 실제 나눗수·상한으로 보상·기금·1사토시 초과 거부·재시작')
def _():
    L, K = (Node(i, *OPT, '-maxtipage=999999999', chain='lab').start() for i in (4, 5)); link(L, K); ref = Emission(L, emission_ref.LAB)
    script = bytes(me.script)
    try:                                                                      # lab 은 시계를 바꿀 수 없어 블록 시각만 일정대로 적는다
        for h in range(1, 13):
            for extra in (1, 0):
                t = L('getblocktemplate', {'rules': ['segwit']}); fund = sum(o['value'] for o in t['coinbase_required_outputs'])
                want = emission_ref.subsidy(emission_ref.work(int(t['bits'], 16)), ref.at(L('getbestblockhash'))[1], emission_ref.LAB)
                assert t['coinbasevalue'] + fund == want and fund == want * 500 // 10000, (h, t['coinbasevalue'], fund, want)
                t['curtime'] = T0 + 120 * h
                if h == 1: assert (want, fund) == (1420, 71), (want, fund)
                t['coinbasevalue'] += extra
                block = solve(*build(t, script, os.urandom(8)), bytes.fromhex(t['rx_key']))
                if extra:                                                     # 틀린 블록도 작업증명만 맞으면 먼저 알려져, 상대가 받으려다 120초 뒤 끊는다. 망을 끊고 낸다
                    L('setnetworkactive', False); until(lambda: L('getconnectioncount') == K('getconnectioncount') == 0, 30, '망 끊기')
                r = L('submitblock', block); assert r == ('bad-cb-amount' if extra else None), (h, extra, r)
                if extra: L('setnetworkactive', True); link(L, K)
        same(L, K); K.stop(); total = ref.at(L('getbestblockhash'))[1]             # 받은 쪽도 같은 값으로 검증했다
        for more in ((), ('-reindex',)):
            L.stop(); L.start(*more); until(lambda: L('getblockcount') == 12, 120, 'lab 되찾기')
            assert sat(L('getblockheader', L('getbestblockhash'))['chainissued']) == total == sat(L('gettxoutsetinfo')['total_amount'])
        return f'12블록 {total}사토시'
    finally:
        for n in (L, K):
            if n.proc.poll() is None: n.stop()


print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
