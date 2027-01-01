#!/usr/bin/env python3
"""파이썬 SDK 시험 — 실제 노드 하나(지갑 둘)에 대고 주소 만들기·검사·송금·입금 확인·되돌림을 돈다.
실행: tests/run.sh sdk_test.py"""
import os, sys
import labnode
from labnode import *
sys.path.insert(0, '/opt/quagentum/sdk/python')
from qgtm import Qgtm, QgtmError, to_coin, to_sat, SAT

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

A = Node(0).start('-mocktime=1797331403')
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
for n in ('pay', 'shop'):
    A('createwallet', n)
cookie = str(A.dir / 'labreg/.cookie')
PAY, SHOP = (Qgtm(A.port, cookie, wallet=n) for n in ('pay', 'shop'))
mine(A, 110, PAY.new_address())   # 코인베이스는 100블록 뒤에 쓸 수 있다

@test('금액 변환: 정수 사토시만, 소수 8자리 문자열로')
def _():
    assert to_coin(150_000_000) == '1.50000000' and to_coin(1) == '0.00000001' and to_coin(10_000 * SAT) == '10000.00000000'
    for bad in (0, -1, 1.5, True, '1'):
        try:
            to_coin(bad); raise AssertionError(f'받아 버림: {bad!r}')
        except ValueError:
            pass
    assert to_sat('0.00000001') == 1 and to_sat('1.5') == 150_000_000
    try:
        to_sat('0.000000001'); raise AssertionError('사토시 아래를 받아 버림')
    except ValueError:
        pass

@test('주소: 새 주소는 유효, 한 글자 바꾸면·남의 체인·빈 값은 무효')
def _():
    a = SHOP.new_address()
    assert SHOP.is_valid_address(a)
    flip = a[:-1] + ('q' if a[-1] != 'q' else 'p')
    for bad in (flip, 'bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', '', 'x' * 300, None, a.upper() + 'Z'):
        assert not SHOP.is_valid_address(bad), bad
    return a[:12] + '…'

@test('틀린 주소로는 보내기 전에 거부 — 잔액 그대로')
def _():
    before = PAY.balance_sat()
    try:
        PAY.send('bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', SAT); raise AssertionError('보내 버림')
    except ValueError:
        pass
    assert PAY.balance_sat() == before

DEP = {}
@test('송금 → 확인 0 에선 입금 목록에 없고, 1블록 뒤 정확한 금액으로 나타남')
def _():
    addr = SHOP.new_address()
    txid = PAY.send(addr, 150_000_000)
    assert SHOP.confirmations(txid) in (0, None)   # 받는 지갑이 아직 모를 수 있다
    assert PAY.confirmations(txid) == 0
    got, _ = SHOP.deposits(min_conf=1)
    assert txid not in {d['txid'] for d in got}
    mine(A, 1, PAY.new_address())
    got, last = SHOP.deposits(min_conf=1)
    d = next(d for d in got if d['txid'] == txid)
    assert d['amount_sat'] == 150_000_000 and d['address'] == addr and d['confirmations'] == 1, d
    DEP.update(txid=txid, last=last)
    return f'1.5 QGTM, 확인 {d["confirmations"]}'

@test('min_conf=6 은 6확인 전에는 숨기고, 6확인에서 보여 줌')
def _():
    mine(A, 4, PAY.new_address())
    assert DEP['txid'] not in {d['txid'] for d in SHOP.deposits(min_conf=6)[0]}
    mine(A, 1, PAY.new_address())
    assert DEP['txid'] in {d['txid'] for d in SHOP.deposits(min_conf=6)[0]}

@test('since_block: 저장해 둔 블록부터 읽으면 그 뒤 새 입금이 나온다')
def _():
    txid = PAY.send(SHOP.new_address(), 2 * SAT); mine(A, 1, PAY.new_address())
    got, _ = SHOP.deposits(min_conf=1, since_block=DEP['last'])
    assert txid in {d['txid'] for d in got}, got

@test('되돌림: 입금이 든 블록을 무효로 하면 확인 0 이하·입금 목록에서 빠짐, 되살리면 돌아옴')
def _():
    txid = PAY.send(SHOP.new_address(), 3 * SAT); mine(A, 1, PAY.new_address())
    blk = A('getbestblockhash')
    assert txid in {d['txid'] for d in SHOP.deposits(min_conf=1)[0]}
    A('invalidateblock', blk)
    assert SHOP.confirmations(txid) <= 0
    assert txid not in {d['txid'] for d in SHOP.deposits(min_conf=1)[0]}
    A('reconsiderblock', blk)
    assert SHOP.confirmations(txid) == 1

@test('수수료율 지정: 정한 sat/vB 대로 냄, 범위 밖은 거부')
def _():
    txid = PAY.send(SHOP.new_address(), SAT, fee_rate_sat_vb=7)
    t = A('getmempoolentry', txid)
    rate = to_sat(t['fees']['base']) / t['vsize']
    assert 6.9 <= rate <= 7.6, rate
    for bad in (0, 1001, 2.5):
        try:
            PAY.send(SHOP.new_address(), SAT, fee_rate_sat_vb=bad); raise AssertionError(bad)
        except ValueError:
            pass
    mine(A, 1, PAY.new_address())
    return f'{rate:.2f} sat/vB'

@test('수수료 추정: 모르면 None(짐작으로 채우지 않음), 알면 1 이상 정수')
def _():
    f = PAY.fee_estimate(6)
    assert f is None or (isinstance(f, int) and f >= 1), f
    return f'추정 {f}'

@test('잔액은 정수 사토시, 잔액보다 많이 보내면 노드 오류(-6)로 실패하고 아무것도 안 바뀜')
def _():
    before = SHOP.balance_sat(); assert isinstance(before, int) and before > 0
    try:
        SHOP.send(PAY.new_address(), before + SAT); raise AssertionError('보내 버림')
    except QgtmError as e:
        assert e.code == -6, e.code
    assert SHOP.balance_sat() == before

@test('SDK 는 노드에 비밀키를 묻지 않고, 아무것도 출력·기록하지 않음(소스 검사)')
def _():
    src = open('/opt/quagentum/sdk/python/qgtm.py').read()
    for m in ('dumpprivkey', 'dumpwallet', 'exportpqseed', 'listdescriptors', 'walletpassphrase', 'print(', 'logging'):
        assert m not in src, m

@test('노드 오류는 QgtmError 로(번호 포함), 다른 서버 주소는 거부')
def _():
    assert SHOP.confirmations('00' * 32) is None
    try:
        SHOP.rpc('gettransaction', 'zz'); raise AssertionError('잘못된 txid')
    except QgtmError as e:
        assert isinstance(e.code, int), e.code
    try:
        Qgtm(1, cookie, host='10.0.0.1'); raise AssertionError('원격 허용')
    except ValueError:
        pass

A.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
