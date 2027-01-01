#!/usr/bin/env python3
"""풀 시험 — 실제 노드, 실제 TCP 풀, 채굴기 2개.
지급 위험 네 가지(중복 지급·같은 작업 이중 인정·고아 블록·지급 중 재시작)를 각각 일부러 일으키고, 매일 대조가 어긋난 장부를 잡는지 본다.
실행: tests/run.sh pool_test.py"""
import json, os, shutil, sqlite3, sys, tempfile, threading
import labnode
from labnode import *
sys.path[:0] = ['/opt/quagentum/pool', '/opt/quagentum/sdk/python']
from qgtm import Qgtm, SAT
import ledger as L, pool as P, pool_miner as M, reconcile as R

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            import traceback; traceback.print_exc()
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco

A = Node(0).start('-mocktime=1797331403')
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
cookie = str(A.dir / 'labreg/.cookie')
for n in ('pool', 'm1', 'm2', 'other'):
    A('createwallet', n)
POOLW, M1, M2, OTHER = (Qgtm(A.port, cookie, wallet=n) for n in ('pool', 'm1', 'm2', 'other'))
OTHER_ADDR = OTHER.new_address()
mine(A, 3, OTHER_ADDR)
POOL_ADDR = POOLW.new_address()
SCRIPT = A('validateaddress', POOL_ADDR)['scriptPubKey']
DBP = os.path.join(tempfile.mkdtemp(dir='/data'), 'pool.db')
ledger = L.Ledger(DBP, window=20, fee_bps=100)
pool = P.Pool(POOLW, ledger, POOL_ADDR, share_factor=8, min_payout=1)
srv = P.Server(('127.0.0.1', 0), pool)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]
A1, A2 = M1.new_address(), M2.new_address()
c1, c2 = M.Client('127.0.0.1', PORT, A1), M.Client('127.0.0.1', PORT, A2)

def ext(n):
    """풀 밖에서 블록을 캔다(시각을 120초씩 올려서)."""
    for _ in range(n):
        settime([A], A('getblockheader', A('getbestblockhash'))['time'] + 120)
        A('generatetoaddress', 1, OTHER_ADDR, 1000000)

def settle_time():
    settime([A], A('getblockheader', A('getbestblockhash'))['time'] + 120)

@test('채굴기 2개가 풀로 몫을 내고 블록을 만든다(풀이 RandomX 로 다시 계산해 셈)')
def _():
    blocks = 0; k = 0
    while (blocks < 3 or k < 20) and k < 400:
        for c in (c1, c2):
            settle_time()
            res, _ = c.mine_one(); k += 1
            blocks += bool(res.get('block'))
    rows = ledger.q("SELECT hash, height FROM blocks")
    assert len(rows) >= 3, rows
    for h, height in rows:
        assert A('getblockheader', h)['confirmations'] >= 1
        cb = A('getblock', h, 2)['tx'][0]
        assert any(o['scriptPubKey']['hex'] == SCRIPT for o in cb['vout']), '코인베이스가 풀 주소로 안 감'
    who = dict(ledger.q('SELECT address, count(*) FROM shares GROUP BY address'))
    assert who.get(A1) and who.get(A2), who
    return f'몫 {sum(who.values())}개, 블록 {len(rows)}개'

@test('PPLNS: 블록마다 적립 합 + 수수료 = 보상, 적립은 창 안 몫 수에 비례')
def _():
    for bid, reward, fee, last in ledger.q('SELECT id, reward, fee, last_share FROM blocks'):
        cr = dict(ledger.q('SELECT address, amount FROM credits WHERE block_id=?', bid))
        assert sum(cr.values()) + fee == reward, (bid, cr, fee, reward)
        win = ledger.q('SELECT address FROM shares WHERE id<=? ORDER BY id DESC LIMIT 20', last)
        cnt = {}
        for (a,) in win:
            cnt[a] = cnt.get(a, 0) + 1
        pot = reward - reward // 100
        for a, v in cr.items():
            assert abs(v - pot * cnt[a] // len(win)) <= 1, (a, v, cnt)

@test('같은 작업 이중 인정: 같은 (작업, 논스)를 다시 내면 duplicate, 몫 수 그대로')
def _():
    ext(0); settle_time()
    res, nonce = c1.mine_one()
    if res.get('block'):
        res, nonce = c1.mine_one()
    before = ledger.q('SELECT count(*) FROM shares')[0][0]
    r = c1.raw({'id': 99, 'method': 'submit', 'params': {'session': c1.session, 'job_id': c1.jid, 'nonce': nonce}})
    assert r.get('error', {}).get('message') in ('duplicate', 'stale'), r
    assert ledger.q('SELECT count(*) FROM shares')[0][0] == before
    return r['error']['message']

@test('늦은 몫: 풀 밖에서 블록이 나온 뒤 옛 작업으로 낸 몫은 stale, 몫으로 안 셈')
def _():
    job = c2.job
    ext(1)
    before = ledger.q('SELECT count(*) FROM shares')[0][0]
    r = c2.raw({'id': 98, 'method': 'submit', 'params': {'session': c2.session, 'job_id': job['job_id'], 'nonce': 1}})
    assert r['error']['message'] == 'stale', r
    assert ledger.q('SELECT count(*) FROM shares')[0][0] == before
    c2.job = c2.call('getjob', session=c2.session)

@test('남의 세션으로 낸 몫·범위 밖 논스·깨진 줄은 거부')
def _():
    j = c1.call('getjob', session=c1.session); c1.job = j
    r = c2.raw({'id': 1, 'method': 'submit', 'params': {'session': c2.session, 'job_id': j['job_id'], 'nonce': 1}})
    assert r['error']['message'] == 'stale', r
    r = c1.raw({'id': 2, 'method': 'submit', 'params': {'session': c1.session, 'job_id': j['job_id'], 'nonce': 2 ** 32}})
    assert r['error']['message'] == 'bad_nonce', r
    c1.f.write(b'{not json\n'); c1.f.flush(); assert json.loads(c1.f.readline())['error']['message'] == 'bad_request'

@test('같은 블록을 두 번 장부에 쓰면 두 번째는 무시(적립 그대로)')
def _():
    bid, h, height, reward, last = ledger.q('SELECT id, hash, height, reward, last_share FROM blocks LIMIT 1')[0]
    before = ledger.q('SELECT count(*), sum(amount) FROM credits')[0]
    assert ledger.add_block(height, h, reward, last) is None
    assert ledger.q('SELECT count(*), sum(amount) FROM credits')[0] == before

ORPH = {}

@test('고아 블록: 풀 블록이 주 체인에서 빠지면 orphan, 그 적립은 지급 대상 아님')
def _():
    settle_time()
    while not c1.mine_one()[0].get('block'):
        settle_time()
    h = ledger.q('SELECT hash FROM blocks ORDER BY id DESC LIMIT 1')[0][0]
    A('invalidateblock', h); ext(2)                 # 같은 높이에 다른 가지가 이긴다
    changed = pool.settle()
    assert changed.get(h) == 'orphan', changed
    assert ledger.q('SELECT state FROM blocks WHERE hash=?', h)[0][0] == 'orphan'
    ORPH['h'] = h
    c1.job = c1.call('getjob', session=c1.session); c2.job = c2.call('getjob', session=c2.session)

@test('성숙(100확인) 전에는 지급할 것 없음, 지나면 confirmed 가 되고 지급 가능')
def _():
    assert ledger.payable() == {} and pool.payout() is None
    ext(100)
    ch = pool.settle(); assert ch and all(v == 'confirmed' for v in ch.values()), ch
    due = ledger.payable(); assert set(due) == {A1, A2}, due
    orphan_credit = dict(ledger.q('SELECT c.address, c.amount FROM credits c JOIN blocks b ON b.id=c.block_id WHERE b.hash=?', ORPH['h']))
    earned = dict(ledger.q("SELECT address, sum(amount) FROM credits JOIN blocks ON blocks.id=credits.block_id WHERE state='confirmed' GROUP BY address"))
    assert due == earned and orphan_credit, (due, earned)
    return {a[:10]: v for a, v in due.items()}

@test('지급: 한 거래로 두 채굴기에게 정확한 금액, 다시 부르면 지급할 것 없음')
def _():
    due = ledger.payable()
    b1, b2 = M1.balance_sat(), M2.balance_sat()
    txid = pool.payout(); assert txid
    settle_time(); A('generatetoaddress', 1, OTHER_ADDR, 1000000)
    assert M1.balance_sat() - b1 == due[A1] and M2.balance_sat() - b2 == due[A2]
    assert pool.payout() is None and ledger.payable() == {}

def more_confirmed():
    """새 블록 하나를 풀로 찾고 성숙시켜 지급할 것을 만든다."""
    settle_time()
    while not c1.mine_one()[0].get('block'):
        settle_time()
    c2.job = c2.call('getjob', session=c2.session)
    ext(100); pool.settle()
    assert ledger.payable()

@test('중복 지급: 풀 두 개(따로 연 DB)가 동시에 지급해도 예약은 하나 — DB 잠금이 지킨다')
def _():
    more_confirmed()
    pools = [P.Pool(POOLW, L.Ledger(DBP, 20, 100), POOL_ADDR, 8, min_payout=1) for _ in range(3)]
    for p in pools:
        p.ledger._between = lambda: time.sleep(0.05)
    before = ledger.q('SELECT count(*) FROM payouts')[0][0]
    out, errs = [None] * 3, []
    def run(i):
        try:
            out[i] = pools[i].payout()
        except Exception as e:                       # 잠금 충돌로 터지는 것도 실패다(정상이면 기다렸다가 «지급할 것 없음»)
            errs.append(repr(e))
    ts = [threading.Thread(target=run, args=(i,)) for i in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs, errs
    assert sum(1 for x in out if x) == 1, out
    assert ledger.q('SELECT count(*) FROM payouts')[0][0] == before + 1
    settle_time(); A('generatetoaddress', 1, OTHER_ADDR, 1000000)

def sends(pid):
    return [t for t in POOLW.rpc('listtransactions', '*', 10000, 0, True) if t.get('category') == 'send' and t.get('comment') == f'{L.COMMENT}{pid}']

@test('지급 중 재시작(보낸 뒤 기록 전에 죽음): 다시 켜면 지갑에서 찾아 기록만, 두 번 보내지 않음')
def _():
    more_confirmed()
    p = P.Pool(POOLW, L.Ledger(DBP, 20, 100), POOL_ADDR, 8, min_payout=1)
    def die(*a):
        raise SystemExit('기록 직전에 죽음')
    p.ledger.mark_sent = die
    try:
        p.payout(); raise AssertionError('안 죽음')
    except SystemExit:
        pass
    pid = ledger.reserved()[0][0]
    assert len({t['txid'] for t in sends(pid)}) == 1
    q = P.Pool(POOLW, L.Ledger(DBP, 20, 100), POOL_ADDR, 8, min_payout=1)
    r = q.recover(); assert r and r[0][:2] == (pid, 'found'), r
    assert len({t['txid'] for t in sends(pid)}) == 1 and not ledger.reserved()
    settle_time(); A('generatetoaddress', 1, OTHER_ADDR, 1000000)
    return r[0][1]

@test('지급 중 재시작(예약 후 보내기 전에 죽음): 다시 켜면 그때 한 번 보냄')
def _():
    more_confirmed()
    pid, due = ledger.reserve_payout(1)
    assert sends(pid) == []
    r = P.Pool(POOLW, L.Ledger(DBP, 20, 100), POOL_ADDR, 8, min_payout=1).recover()
    assert r and r[0][:2] == (pid, 'sent'), r
    assert len({t['txid'] for t in sends(pid)}) == 1
    assert P.Pool(POOLW, L.Ledger(DBP, 20, 100), POOL_ADDR, 8, min_payout=1).recover() == []
    settle_time(); A('generatetoaddress', 1, OTHER_ADDR, 1000000)

@test('대조: 지금 장부는 체인과 일치')
def _():
    bad = R.reconcile(DBP, POOLW, SCRIPT); assert bad == [], bad
    rc = R.main(['--rpc', f'127.0.0.1:{A.port}', '--cookie', cookie, '--wallet', 'pool', '--db', DBP, '--address', POOL_ADDR])
    assert rc == 0
    return f"블록 {ledger.q('SELECT count(*) FROM blocks')[0][0]} · 지급 {ledger.q('SELECT count(*) FROM payouts')[0][0]}"

def tampered(sql, *a):
    d = os.path.join(tempfile.mkdtemp(dir='/data'), 't.db')
    src = sqlite3.connect(DBP); dst = sqlite3.connect(d); src.backup(dst); src.close()
    dst.execute('PRAGMA foreign_keys=OFF'); dst.execute(sql, a); dst.commit(); dst.close()
    return R.reconcile(d, POOLW, SCRIPT)

@test('대조: 일부러 어긋낸 장부 다섯 가지를 각각 잡는다(항상 초록 금지)')
def _():
    cases = {
        '지급 금액': ('UPDATE payout_items SET amount=amount+1 WHERE rowid=(SELECT min(rowid) FROM payout_items)',),
        '고아를 확정으로': ("UPDATE blocks SET state='confirmed' WHERE state='orphan'",),
        '지급 기록 삭제': ('DELETE FROM payouts WHERE id=(SELECT max(id) FROM payouts)',),
        '보상액': ("UPDATE blocks SET reward=reward+5 WHERE state='confirmed' AND id=(SELECT min(id) FROM blocks WHERE state='confirmed')",),
        '멈춘 예약': ("INSERT INTO payouts(at,items,total,state) VALUES(0,'{}',0,'reserved')",),
        '확정 블록을 고아로': ("UPDATE blocks SET state='orphan' WHERE id=(SELECT min(id) FROM blocks WHERE state='confirmed')",),
    }
    got = {}
    for name, (sql,) in cases.items():
        got[name] = tampered(sql)
        assert got[name], f'{name}: 못 잡음'
    return ' · '.join(f'{k} {len(v)}' for k, v in got.items())

@test('대조: 노드를 못 읽으면 종료 2(일치로 접지 않음)')
def _():
    assert R.main(['--rpc', '127.0.0.1:1', '--cookie', cookie, '--wallet', 'pool', '--db', DBP, '--address', POOL_ADDR]) == 2

for c in (c1, c2):
    c.close()
A.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
