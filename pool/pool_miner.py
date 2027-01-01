#!/usr/bin/env python3
"""풀에 붙는 채굴기(시험용). 작업을 받아 몫 목표 이하 논스를 찾아 낸다. 끝 블록이 바뀌어 «늦음» 이면 새 작업을 받는다.
쓰임: pool_miner.py --pool 127.0.0.1:3333 --address <지급 주소> [--shares N]"""
import argparse, json, os, socket, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..', 'tools')]
from worklib import Work  # noqa: E402


class Client:
    def __init__(self, host, port, address):
        self.s = socket.create_connection((host, port), timeout=60)
        self.f = self.s.makefile('rwb')
        self.n = 0
        r = self.call('login', login=address)
        self.session, self.job = r['session'], r['job']
        self.work, self.key = None, None

    def call(self, method, **params):
        self.n += 1
        self.f.write((json.dumps({'id': self.n, 'method': method, 'params': params}) + '\n').encode()); self.f.flush()
        r = json.loads(self.f.readline())
        if 'error' in r:
            raise RuntimeError(r['error']['message'])
        return r['result']

    def raw(self, obj):
        self.f.write((json.dumps(obj) + '\n').encode()); self.f.flush()
        return json.loads(self.f.readline())

    def mine_one(self):
        """몫 하나를 찾아 낸다 → (submit 결과, 논스). 같은 작업에서는 지난 논스 다음부터 찾는다."""
        j = self.job
        start = self.next if getattr(self, 'jid', None) == j['job_id'] else 0
        self.jid = j['job_id']
        if j['seed'] != self.key:
            if self.work:
                self.work.close()
            self.work, self.key = Work(bytes.fromhex(j['seed']), full=False, threads=1), j['seed']
        nonce = self.work.grind(bytes.fromhex(j['blob']) + b'\0' * 4, int(j['target'], 16), start, 2 ** 32 - 1 - start)
        self.next = nonce + 1
        try:
            res = self.call('submit', session=self.session, job_id=j['job_id'], nonce=nonce)
        except RuntimeError as e:
            if str(e) != 'stale':
                raise
            res = {'status': 'stale', 'block': False}
        if res.get('block') or res['status'] == 'stale':
            self.job = self.call('getjob', session=self.session)
        return res, nonce

    def close(self):
        if self.work:
            self.work.close()
        self.s.close()


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--pool', required=True); p.add_argument('--address', required=True); p.add_argument('--shares', type=int, default=0)
    a = p.parse_args()
    h, port = a.pool.rsplit(':', 1)
    c = Client(h, int(port), a.address)
    k = 0
    while not a.shares or k < a.shares:
        res, _ = c.mine_one(); k += 1
        print(json.dumps(res), flush=True)
