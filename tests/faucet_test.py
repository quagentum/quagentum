#!/usr/bin/env python3
"""시험 코인 배포기 시험 — 실제 노드와 실제 HTTP 로. 실행: tests/run.sh faucet_test.py"""
import http.client, json, os, sys, tempfile, threading
import labnode
from labnode import *
sys.path.insert(0, '/opt/quagentum/sdk/python'); sys.path.insert(0, '/opt/quagentum/faucet')
from qgtm import Qgtm, SAT
import faucet as F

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
for n in ('faucet', 'user'):
    A('createwallet', n)
cookie = str(A.dir / 'labreg/.cookie')
FW, USER = Qgtm(A.port, cookie, wallet='faucet'), Qgtm(A.port, cookie, wallet='user')
mine(A, 115, FW.new_address())
DB = os.path.join(tempfile.mkdtemp(dir='/data'), 'f.db')
clock = [1_000_000.0]
fa = F.Faucet(FW, DB, amount_sat=2 * SAT, window=3600, per_ip=3, budget_sat=20 * SAT, now=lambda: clock[0])
srv = F.ThreadingHTTPServer(('127.0.0.1', 0), F.make_handler(fa, set()))   # 믿는 프록시 없음
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]

def post(addr, xff=None, raw=None):
    c = http.client.HTTPConnection('127.0.0.1', PORT, timeout=30)
    h = {'content-type': 'application/json'}
    if xff:
        h['x-forwarded-for'] = xff
    c.request('POST', '/claim', raw if raw is not None else json.dumps({'address': addr}), h)
    r = c.getresponse(); b = json.loads(r.read()); c.close()
    return r.status, b

@test('첫 요청은 정해진 양을 보내고, 블록 뒤 받는 지갑에 그대로 들어옴')
def _():
    a = USER.new_address()
    code, b = post(a); assert code == 200 and b['amount_sat'] == 2 * SAT, (code, b)
    mine(A, 1, FW.new_address())
    got = {d['txid']: d['amount_sat'] for d in USER.deposits(min_conf=1)[0]}
    assert got.get(b['txid']) == 2 * SAT, got
    return b['txid'][:12]

@test('같은 주소 다시 → 429(주소), 대문자로 바꿔도 같은 주소로 셈')
def _():
    clock[0] += 10
    a = USER.new_address(); assert post(a)[0] == 200
    code, b = post(a); assert code == 429 and b['by'] == 'address' and 0 < b['retry_after'] <= 3600, b
    code, b = post(a.upper()); assert code == 429 and b['by'] == 'address', (code, b)

@test('틀린 주소·다른 체인 주소·깨진 본문은 400, 한도를 쓰지 않음')
def _():
    for bad in ('nope', 'bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', None, 5):
        assert post(bad)[0] == 400, bad
    assert post(None, raw='{not json')[0] == 400
    assert post(None, raw='[1,2]')[0] == 400

@test('한 IP 는 창 안에 3번까지(앞의 2번 포함) → 세 번째 주소까지 받고 네 번째는 429(ip)')
def _():
    code, b = post(USER.new_address()); assert code == 200, b
    code, b = post(USER.new_address()); assert code == 429 and b['by'] == 'ip', b

@test('X-Forwarded-For 는 믿는 프록시가 아니면 무시 — 머리글로 IP 를 바꿔 한도를 못 피함')
def _():
    code, b = post(USER.new_address(), xff='203.0.113.9'); assert code == 429 and b['by'] == 'ip', b

@test('믿는 프록시 뒤에서는 X-Forwarded-For 의 마지막 값으로 셈')
def _():
    s2 = F.ThreadingHTTPServer(('127.0.0.1', 0), F.make_handler(fa, {'127.0.0.1'}))
    threading.Thread(target=s2.serve_forever, daemon=True).start()
    global PORT
    old, PORT = PORT, s2.server_address[1]
    try:
        code, b = post(USER.new_address(), xff='1.1.1.1, 203.0.113.10'); assert code == 200, b
        n = fa.db.execute("SELECT count(*) FROM claims WHERE ipkey='203.0.113.10'").fetchone()[0]
        assert n == 1, n
    finally:
        PORT = old

@test('창이 지나면 다시 받음, 다시 켜도(같은 DB) 한도가 이어짐')
def _():
    clock[0] += 3601
    a = USER.new_address(); assert post(a)[0] == 200
    fb = F.Faucet(FW, DB, amount_sat=2 * SAT, window=3600, per_ip=3, budget_sat=20 * SAT, now=lambda: clock[0])
    code, b = fb.claim(a, '127.0.0.1'); assert code == 429 and b['by'] == 'address', b

@test('동시에 20개(같은 IP, 다른 주소) → 정확히 한도(3)만큼만 보냄')
def _():
    clock[0] += 3601
    addrs = [USER.new_address() for _ in range(20)]
    res = [None] * 20
    def go(i):
        res[i] = fa.claim(addrs[i], '198.51.100.7')
    ts = [threading.Thread(target=go, args=(i,)) for i in range(20)]
    [t.start() for t in ts]; [t.join() for t in ts]
    ok = [r for r in res if r[0] == 200]
    assert len(ok) == 3 and all(r[0] == 429 for r in res if r[0] != 200), [r[0] for r in res]
    assert len({r[1]['txid'] for r in ok}) == 3
    return '200 ×3, 429 ×17'

@test('프로세스 둘(따로 연 DB 연결)이 판정과 기록 사이에 겹쳐도 한도(3)를 넘지 않음 — DB 잠금이 지킨다')
def _():
    clock[0] += 3601
    fs = [F.Faucet(FW, DB, amount_sat=2 * SAT, window=3600, per_ip=3, budget_sat=20 * SAT, now=lambda: clock[0]) for _ in range(4)]
    for f in fs:
        f._between = lambda: time.sleep(0.05)
    addrs = [USER.new_address() for _ in range(8)]
    res = [None] * 8
    def go(i):
        res[i] = fs[i % 4].claim(addrs[i], '198.51.100.8')
    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(r[0] for r in res) == [200] * 3 + [429] * 5, [r[0] for r in res]
    return '200 ×3, 429 ×5'

@test('IPv6 은 /64 를 한 사람으로 셈, IPv4 대응 표기는 IPv4 로')
def _():
    assert F.ip_key('2001:db8:1:2::1') == F.ip_key('2001:db8:1:2:ffff::9') == '2001:db8:1:2::/64'
    assert F.ip_key('2001:db8:1:3::1') != F.ip_key('2001:db8:1:2::1')
    assert F.ip_key('::ffff:198.51.100.7') == '198.51.100.7'

@test('하루 예산을 넘으면 503(empty), 노드가 거절하면 예약을 지워 한도를 먹지 않음')
def _():
    clock[0] += 3601
    small = F.Faucet(FW, os.path.join(tempfile.mkdtemp(dir='/data'), 'b.db'), amount_sat=2 * SAT, window=3600, per_ip=99, budget_sat=4 * SAT, now=lambda: clock[0])
    r = [small.claim(USER.new_address(), f'192.0.2.{i}')[0] for i in range(3)]
    assert r == [200, 200, 503], r
    huge = F.Faucet(FW, os.path.join(tempfile.mkdtemp(dir='/data'), 'h.db'), amount_sat=10 ** 6 * SAT, window=3600, per_ip=1, budget_sat=10 ** 7 * SAT, now=lambda: clock[0])
    code, b = huge.claim(USER.new_address(), '192.0.2.50'); assert code == 503, (code, b)
    assert huge.db.execute('SELECT count(*) FROM claims').fetchone()[0] == 0
    return b.get('detail', '')[:60]

@test('시험망이 아닌 노드에는 붙지 않음')
def _():
    class Main:
        def rpc(self, m, *a, **k):
            return {'chain': 'main'}
    try:
        F.Faucet(Main(), ':memory:', SAT); raise AssertionError('붙어 버림')
    except SystemExit:
        pass

A.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
