#!/usr/bin/env python3
"""시험 코인 배포기 — 주소와 IP 마다 한도를 두고 정해진 양을 보낸다. 시험망 전용(가치 없는 코인).

지키는 것
  · 한 주소: window 초 안에 1번. 한 IP(IPv6 은 /64 묶음): window 안에 per_ip 번. 하루 전체 예산 budget_sat.
  · 한도 판정과 기록은 한 SQLite 거래(BEGIN IMMEDIATE) 안에서 — 동시에 들어온 요청 둘이 같은 한도를 둘 다 통과하지 못한다.
  · 보내기 전에 «예약» 을 먼저 쓰고, 보낸 뒤 txid 를 채운다. 보내다 죽으면 예약은 한도에 남는다(두 번 주는 쪽보다 안 주는 쪽).
  · 주소 검사는 노드(validateaddress)가 한다 — 다른 체인 주소는 거부.
  · 클라이언트 IP 는 소켓 주소다. 앞에 프록시가 있을 때만(--trust-proxy 로 그 주소를 적었을 때만) X-Forwarded-For 마지막 값을 쓴다.
  · 시험망(lab·labreg)이 아닌 노드에는 붙지 않는다.

쓰임: python3 -I faucet/faucet.py --rpc 127.0.0.1:29332 --cookie … --wallet faucet --db /var/lib/quagentum-faucet/f.db --listen 127.0.0.1:8099
요청: POST /claim {"address": "qlab1…"} → 200 {"txid", "amount_sat"} | 400 bad_address | 429 limit (+retry_after) | 503 empty
"""
import argparse, ipaddress, json, math, os, sqlite3, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sdk', 'python'))
from qgtm import Qgtm, QgtmError  # noqa: E402

SCHEMA = """CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY, at REAL NOT NULL, address TEXT NOT NULL,
  ipkey TEXT NOT NULL, amount INTEGER NOT NULL, txid TEXT, state TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claims_addr ON claims(address, at); CREATE INDEX IF NOT EXISTS claims_ip ON claims(ipkey, at);"""


def ip_key(ip):
    """IPv6 은 /64 를 한 사람으로 본다(한 집·한 서버가 주소를 마음대로 바꿀 수 있는 범위). IPv4 안의 IPv6 표기는 IPv4 로."""
    a = ipaddress.ip_address(ip)
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return str(a) if a.version == 4 else str(ipaddress.ip_network(f'{a}/64', strict=False))


class Faucet:
    def __init__(self, node, db, amount_sat, window=86400, per_ip=3, budget_sat=None, now=time.time):
        chain = node.rpc('getblockchaininfo', wallet=False)['chain']
        if chain not in ('lab', 'labreg'):
            raise SystemExit(f'시험망이 아니다({chain}) — 배포기는 시험망에서만 돈다')
        self.node, self.amount, self.window, self.per_ip, self.now = node, amount_sat, window, per_ip, now
        self.budget = budget_sat if budget_sat is not None else 50 * amount_sat
        self.db = sqlite3.connect(db, isolation_level=None, check_same_thread=False, timeout=30)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self._between = lambda: None

    def _reserve(self, address, ipk):
        t = self.now(); since = t - self.window
        with self.lock:
            c = self.db
            c.execute('BEGIN IMMEDIATE')
            try:
                q = lambda sql, *a: c.execute(sql, a).fetchone()
                last = q('SELECT max(at) FROM claims WHERE address=? AND at>?', address, since)[0]
                if last is not None:
                    c.execute('ROLLBACK'); return None, ('address', max(1, math.ceil(last + self.window - t)))
                n, first = q('SELECT count(*), min(at) FROM claims WHERE ipkey=? AND at>?', ipk, since)
                if n >= self.per_ip:
                    c.execute('ROLLBACK'); return None, ('ip', max(1, math.ceil(first + self.window - t)))
                spent = q('SELECT coalesce(sum(amount),0) FROM claims WHERE at>?', since)[0]
                if spent + self.amount > self.budget:
                    c.execute('ROLLBACK'); return None, ('budget', None)
                self._between()       # 시험용 틈: 판정과 기록 사이를 일부러 벌려 경합을 재현한다
                rid = c.execute("INSERT INTO claims(at,address,ipkey,amount,state) VALUES(?,?,?,?,'reserved')",
                                (t, address, ipk, self.amount)).lastrowid
                c.execute('COMMIT')
                return rid, None
            except BaseException:
                c.execute('ROLLBACK'); raise

    def claim(self, address, ip):
        """→ (HTTP 상태, 본문)"""
        if not isinstance(address, str) or not self.node.is_valid_address(address):
            return 400, {'error': 'bad_address'}
        # 같은 주소를 대소문자만 바꿔 다시 받지 못하게 노드가 돌려준 정규 표기로 센다
        address = self.node.rpc('validateaddress', address, wallet=False)['address']
        rid, why = self._reserve(address, ip_key(ip))
        if why:
            kind, retry = why
            if kind == 'budget':
                return 503, {'error': 'empty', 'detail': 'today\'s budget is used up'}
            return 429, {'error': 'limit', 'by': kind, 'retry_after': retry}
        try:
            txid = self.node.send(address, self.amount, comment='faucet')
        except QgtmError as e:
            # 노드가 거절했다(잔액 부족 등) — 보내지지 않은 것이 확실하므로 예약을 지운다
            with self.lock:
                self.db.execute("DELETE FROM claims WHERE id=? AND state='reserved'", (rid,))
            return 503, {'error': 'empty' if e.code == -6 else 'node', 'detail': str(e)[:120]}
        with self.lock:
            self.db.execute("UPDATE claims SET txid=?, state='sent' WHERE id=?", (txid, rid))
        return 200, {'txid': txid, 'amount_sat': self.amount}


def make_handler(f, trust_proxy):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj, extra=None):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(b)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(b)

        def client_ip(self):
            peer = self.client_address[0]
            if peer in trust_proxy and self.headers.get('x-forwarded-for'):
                return self.headers['x-forwarded-for'].split(',')[-1].strip()
            return peer

        def do_POST(self):
            if self.path != '/claim':
                return self._send(404, {'error': 'not_found'})
            n = int(self.headers.get('content-length') or 0)
            if n > 1024:
                return self._send(413, {'error': 'too_large'})
            try:
                body = json.loads(self.rfile.read(n) or b'{}')
                ip = self.client_ip(); ipaddress.ip_address(ip)
            except ValueError:
                return self._send(400, {'error': 'bad_request'})
            code, out = f.claim(body.get('address') if isinstance(body, dict) else None, ip)
            self._send(code, out, {'retry-after': str(out['retry_after'])} if out.get('retry_after') else None)
    return H


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--rpc', required=True); p.add_argument('--cookie', required=True); p.add_argument('--wallet', required=True)
    p.add_argument('--db', required=True); p.add_argument('--listen', default='127.0.0.1:8099')
    p.add_argument('--amount-sat', type=int, default=10 * 100_000_000)
    p.add_argument('--window', type=int, default=86400); p.add_argument('--per-ip', type=int, default=3)
    p.add_argument('--budget-sat', type=int); p.add_argument('--trust-proxy', action='append', default=[])
    a = p.parse_args(argv)
    host, port = a.rpc.rsplit(':', 1)
    f = Faucet(Qgtm(int(port), a.cookie, wallet=a.wallet, host=host), a.db, a.amount_sat, a.window, a.per_ip, a.budget_sat)
    lh, lp = a.listen.rsplit(':', 1)
    ThreadingHTTPServer((lh, int(lp)), make_handler(f, set(a.trust_proxy))).serve_forever()


if __name__ == '__main__':
    main()
