#!/usr/bin/env python3
"""RandomX 풀(시험망) — 노드의 getblocktemplate 로 작업을 만들고, 채굴기가 낸 논스를 풀이 직접 RandomX 로 다시 계산해 몫으로 센다.

왜 새로 만들었나(근거는 docs/POOL.md): nodejs-pool·monero-pool·p2pool 은 Monero 데몬 RPC(get_block_template 의
blob·reserve offset)와 Monero 블록 모양을 전제한다. 이 코인은 비트코인 블록(80바이트 머리)에 RandomX 를 쓰므로 그대로 붙지 않는다.
Miningcore 는 저장소가 보관(중단) 상태다.

규칙
  · 작업은 채굴기마다 다르다(코인베이스에 채굴기별 8바이트) — 두 채굴기가 같은 일을 하지 않는다.
  · 몫 검사: 풀이 머리+논스를 RandomX 로 다시 계산해 몫 목표 이하인지 본다(채굴기가 낸 해시는 믿지 않는다).
  · 끝 블록이 바뀐 뒤의 옛 작업은 «늦음» — 몫으로 세지 않는다. 같은 (작업, 논스)는 한 번만.
  · 블록 목표도 만족하면 submitblock, 노드가 받아들였을 때만 장부에 블록·적립을 쓴다.
  · 지급은 ledger 의 예약→전송→기록 순서. 다시 켜면 recover() 가 예약만 남은 지급을 지갑 기록으로 마무리한다.

프로토콜: 줄 단위 JSON(TCP).
  → {"id":1,"method":"login","params":{"login":"<지급 주소>"}}      ← {"id":1,"result":{"session":…,"job":{…}}}
  ← {"method":"job","params":{job_id, blob(76바이트 hex), target(몫 목표 hex), seed(RandomX 키), height}}
  → {"id":2,"method":"submit","params":{"session":…,"job_id":…,"nonce":<정수>}}  ← {"id":2,"result":{"status":"OK","block":true|false}}
"""
import argparse, hashlib, json, os, secrets, socketserver, struct, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', 'miner'), os.path.join(HERE, '..', 'tools'), os.path.join(HERE, '..', 'sdk', 'python')]
from agent_miner import build  # noqa: E402
from worklib import Work  # noqa: E402
from qgtm import Qgtm, QgtmError, to_coin, to_sat  # noqa: E402
from ledger import COMMENT, Ledger  # noqa: E402

MAX = 2 ** 256 - 1


class Reject(Exception):
    pass


class Pool:
    def __init__(self, node, ledger, payout_address, share_factor=16, maturity=100, min_payout=100_000):
        self.node, self.ledger, self.maturity, self.min_payout = node, ledger, maturity, min_payout
        if not node.is_valid_address(payout_address):
            raise SystemExit('풀 주소가 이 체인 주소가 아니다')
        self.script = bytes.fromhex(node.rpc('validateaddress', payout_address, wallet=False)['scriptPubKey'])
        self.share_factor = share_factor
        self.jobs, self.sessions, self.works = {}, {}, {}
        self.tip = None
        self.lock = threading.Lock()

    def work(self, key):
        with self.lock:
            if key not in self.works:
                self.works = {key: Work(bytes.fromhex(key), full=False, threads=1)} | {k: v for k, v in list(self.works.items())[-1:]}
            return self.works[key]

    def login(self, address):
        if not self.node.is_valid_address(address):
            raise Reject('bad_address')
        sid = secrets.token_hex(8)
        self.sessions[sid] = {'address': self.node.rpc('validateaddress', address, wallet=False)['address'], 'extra': secrets.token_bytes(8)}
        return sid, self.new_job(sid)

    def new_job(self, sid):
        t = self.node.rpc('getblocktemplate', {'rules': ['segwit']}, wallet=False)
        s = self.sessions[sid]
        head, finish, target = build(t, self.script, s['extra'] + secrets.token_bytes(4))
        share = min(MAX, target * self.share_factor)
        jid = secrets.token_hex(8)
        with self.lock:
            self.tip = t['previousblockhash']
            self.jobs[jid] = {'sid': sid, 'head': head, 'finish': finish, 'target': target, 'share': share, 'prev': t['previousblockhash'],
                              'height': t['height'], 'reward': t['coinbasevalue'], 'key': t['rx_key']}
            for old in [j for j, v in self.jobs.items() if v['prev'] != self.tip]:   # 옛 끝 블록의 작업은 버린다
                self.jobs.pop(old)
        return {'job_id': jid, 'blob': head.hex(), 'target': f'{share:064x}', 'seed': t['rx_key'], 'height': t['height']}

    def submit(self, sid, job_id, nonce):
        """→ {'status':'OK','block':bool}. 받지 않을 때는 Reject(이유)."""
        s = self.sessions.get(sid)
        j = self.jobs.get(job_id)
        if not s:
            raise Reject('unknown_session')
        if not j or j['sid'] != sid:
            raise Reject('stale')                         # 끝 블록이 바뀌어 버려진 작업이거나 남의 작업
        if not isinstance(nonce, int) or not 0 <= nonce < 2 ** 32:
            raise Reject('bad_nonce')
        if self.node.rpc('getbestblockhash', wallet=False) != j['prev']:
            raise Reject('stale')
        h = int.from_bytes(self.work(j['key']).hash(j['head'] + struct.pack('<I', nonce)), 'little')
        if h > j['share']:
            raise Reject('low_difficulty')
        share_id = self.ledger.add_share(s['address'], job_id, nonce)
        if share_id is None:
            raise Reject('duplicate')
        block = False
        if h <= j['target']:
            res = self.node.rpc('submitblock', j['finish'](nonce), wallet=False)
            if res is None:
                raw = j['head'] + struct.pack('<I', nonce)        # 블록 해시는 머리에서 계산한다(그 사이 다른 블록이 와도 틀리지 않게)
                bh = hashlib.sha256(hashlib.sha256(raw).digest()).digest()[::-1].hex()
                self.ledger.add_block(j['height'], bh, j['reward'], share_id)
                block = True
        return {'status': 'OK', 'block': block}

    # ── 정산 ──
    def settle(self):
        return self.ledger.settle(self.node, self.maturity)

    def _send(self, pid, due):
        txid = self.node.rpc('sendmany', '', {a: to_coin(v) for a, v in due.items()}, 1, f'{COMMENT}{pid}')
        fee = -to_sat(self.node.rpc('gettransaction', txid)['fee'])
        self.ledger.mark_sent(pid, txid, fee)
        return txid

    def payout(self):
        """예약 → 전송 → 기록. → txid 또는 None(지급할 것 없음)"""
        r = self.ledger.reserve_payout(self.min_payout)
        if not r:
            return None
        pid, due = r
        return self._send(pid, due)

    def recover(self):
        """예약만 남은 지급: 지갑에 그 설명란의 거래가 있으면 기록만 채우고, 없으면(보내지 않았다) 지금 보낸다."""
        done = []
        if not self.ledger.reserved():
            return done
        seen = {t.get('comment'): t['txid'] for t in self.node.rpc('listtransactions', '*', 10_000, 0, True) if t.get('category') == 'send'}
        for pid, due in self.ledger.reserved():
            txid = seen.get(f'{COMMENT}{pid}')
            if txid:
                self.ledger.mark_sent(pid, txid, -to_sat(self.node.rpc('gettransaction', txid)['fee']))
                done.append((pid, 'found', txid))
            else:
                done.append((pid, 'sent', self._send(pid, due)))
        return done


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        pool = self.server.pool
        for line in self.rfile:
            if len(line) > 4096:
                return
            try:
                m = json.loads(line)
                mid, method, p = m.get('id'), m.get('method'), m.get('params') or {}
                if method == 'login':
                    sid, job = pool.login(p.get('login'))
                    out = {'id': mid, 'result': {'session': sid, 'job': job}}
                elif method == 'submit':
                    out = {'id': mid, 'result': pool.submit(p.get('session'), p.get('job_id'), p.get('nonce'))}
                elif method == 'getjob':
                    out = {'id': mid, 'result': pool.new_job(p.get('session'))}
                else:
                    out = {'id': mid, 'error': {'code': -1, 'message': 'unknown_method'}}
            except Reject as e:
                out = {'id': mid, 'error': {'code': -2, 'message': str(e)}}
            except (ValueError, KeyError, TypeError, AttributeError):
                out = {'id': None, 'error': {'code': -3, 'message': 'bad_request'}}
            self.wfile.write((json.dumps(out) + '\n').encode())


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, pool):
        super().__init__(addr, Handler)
        self.pool = pool


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--rpc', required=True); p.add_argument('--cookie', required=True); p.add_argument('--wallet', required=True)
    p.add_argument('--db', required=True); p.add_argument('--address', required=True); p.add_argument('--listen', default='127.0.0.1:3333')
    p.add_argument('--fee-bps', type=int, default=100); p.add_argument('--window', type=int, default=50)
    a = p.parse_args(argv)
    host, port = a.rpc.rsplit(':', 1)
    node = Qgtm(int(port), a.cookie, wallet=a.wallet, host=host)
    if node.rpc('getblockchaininfo', wallet=False)['chain'] not in ('lab', 'labreg'):
        raise SystemExit('시험망 전용')
    pool = Pool(node, Ledger(a.db, a.window, a.fee_bps), a.address)
    print('지급 복구:', pool.recover(), flush=True)
    lh, lp = a.listen.rsplit(':', 1)
    srv = Server((lh, int(lp)), pool)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    while True:
        time.sleep(30)
        pool.settle(); pool.payout()


if __name__ == '__main__':
    main()
