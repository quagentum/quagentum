#!/usr/bin/env python3
"""getsupplyinfo 를 실노드로 확인한다: 누적 발행·남은 양이 기준 계산(tools/emission_ref.py)과 같고,
제안자 몫 합계가 실제 코인베이스가 낸 필수 금액과 같으며, RandomX 키 일정이 블록 틀(rx_key)과 같다.
제안자 몫 구간(1..299)·주소 교체(50블록마다)·구간 끝·키 교체(2113)를 모두 넘긴다.
실행: tests/run.sh supply_test.py"""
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


A = Node(0, '-disablewallet').start('-mocktime=1797331403')
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
E, P = Emission(A), emission_ref.LABREG
ME = Address(b'supply-miner').address()
sat = lambda x: round(x * COIN)
LAST, ROT, BPS, EPOCH, LAG = 299, 50, 500, 2048, 64


def key_height(h):
    """rxpow::KeyHeight 를 그대로 옮긴 것이 아니라 정의에서 다시 셈: 키 블록은 EPOCH 배수, LAG 블록 뒤부터 쓴다."""
    best = 0
    for k in range(EPOCH, h, EPOCH):
        if h > k + LAG:
            best = k
    return best


def founding_paid(n, upto):
    """블록 1..upto 의 코인베이스가 실제로 제안자 주소들에 낸 금액(필수 금액 이상이면 필수 금액만 센다)."""
    total = 0
    for h in range(1, min(upto, LAST) + 1):
        reward = E.height(h)[0]; need = reward * BPS // 10000
        vout = n('getblock', n('getblockhash', h), 2)['tx'][0]['vout']
        assert any(sat(o['value']) >= need for o in vout[1:]) or need == 0, (h, need)
        total += need
    return total


def check(n, label):
    s, h = n('getsupplyinfo'), n('getblockcount')
    reward, issued = E.height(h)
    assert s['height'] == h and s['bestblockhash'] == n('getbestblockhash'), label
    assert s['rule'] == 'work' and sat(s['max_supply']) == P['supply'], s
    assert sat(s['issued']) == issued and sat(s['remaining']) == P['supply'] - issued, (label, s['issued'], issued)
    t = n('getblocktemplate', {'rules': ['segwit']})
    assert sat(s['next_block_subsidy']) == E.next(t), (label, s['next_block_subsidy'], E.next(t))
    f = s['founding']
    assert f['last_height'] == LAST and f['rotation'] == ROT and len(f['outputs']) == 1 and f['outputs'][0]['bps'] == BPS, f
    want = founding_paid(n, h)
    assert sat(f['required_total']) == sat(f['outputs'][0]['required']) == want, (label, f['required_total'], want)
    o = f['outputs'][0]
    if h + 1 <= LAST:
        assert o['script_index'] == h // ROT, (label, o)
        req = t.get('coinbase_required_outputs', [])
        assert len(req) == 1 and req[0]['script'] == o['script'], (label, req, o)
    else:
        assert 'script_index' not in o and 'script' not in o and not t.get('coinbase_required_outputs'), (label, o)
    rx = s['randomx']
    assert rx['key_interval'] == EPOCH and rx['key_lag'] == LAG, rx
    assert rx['next_key_height'] == key_height(h + 1) and rx['next_key'] == t['rx_key'], (label, rx, t['rx_key'])
    nxt = next(k for k in range(h + 2, h + 2 + EPOCH + LAG + 2) if key_height(k) != key_height(h + 1))
    assert rx['next_key_change_height'] == nxt, (label, rx['next_key_change_height'], nxt)
    return s


@test('제네시스만: 발행 0, 남은 양 = 상한, 다음 블록이 1번 주소(0)를 내야 함')
def _():
    s = check(A, 'h0')
    assert sat(s['issued']) == 0 and s['founding']['outputs'][0]['script_index'] == 0
    return f"다음 보상 {s['next_block_subsidy']}"


@test('제안자 구간 안: 1·49·50·51·100블록 — 누적·남은 양·제안자 몫·주소 번호가 실제와 같음')
def _():
    for target in (1, 49, 50, 51, 100):
        mine(A, target - A('getblockcount'), ME); check(A, f'h{target}')
    return f"100번까지 제안자 몫 {A('getsupplyinfo')['founding']['required_total']}"


@test('제안자 구간 끝(298·299·300·310): 299 뒤로는 몫이 더 늘지 않고 주소 칸이 없어짐')
def _():
    for target in (298, 299, 300, 310):
        mine(A, target - A('getblockcount'), ME); check(A, f'h{target}')
    a, b = A('getsupplyinfo')['founding']['required_total'], None
    mine(A, 5, ME); b = A('getsupplyinfo')['founding']['required_total']
    assert a == b, (a, b)
    return f'고정 {b}'


@test('RandomX 키 교체(2112·2113·2114): 다음 블록 키 높이 0 → 2048, 키는 블록 틀과 같음')
def _():
    for target in (2111, 2112, 2113, 2114):
        mine(A, target - A('getblockcount'), ME); check(A, f'h{target}')
    rx = A('getsupplyinfo')['randomx']
    assert rx['next_key_height'] == 2048 and rx['next_key_change_height'] == 2048 * 2 + LAG + 1, rx
    return f"키 블록 {rx['next_key_height']}, 다음 교체 {rx['next_key_change_height']}"


@test('되돌림: 갈라진 가지로 바뀌면 값도 그 가지를 따른다')
def _():
    before = A('getsupplyinfo'); h = A('getblockcount')
    A('invalidateblock', A('getblockhash', h - 3)); check(A, 'after-invalidate')
    mine(A, 5, Address(b'supply-other').address()); after = check(A, 'other-branch')
    assert after['height'] == h + 1 and after['bestblockhash'] != before['bestblockhash']
    return f"{before['issued']} → {after['issued']}"


@test('재시작 뒤에도 같은 값')
def _():
    before = A('getsupplyinfo'); t = A('getblockheader', A('getbestblockhash'))['time']
    A.stop(); A.start(f'-mocktime={t}')
    after = A('getsupplyinfo')
    assert before == after, (before, after)
    check(A, 'restart')


print('모두 통과' if not failed else f'실패 {failed}'); sys.exit(1 if failed else 0)
