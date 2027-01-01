#!/usr/bin/env python3
"""헤더 동기화: 진행 로그 + 저작업(사전) 동기화는 한 번에 1개. 실행: tests/run.sh headersync_test.py  결과: results/headersync_test.json

RandomX 체인은 사전 동기화에서 헤더 64개마다 RandomX 해시 1번을 계산한다(SHA256 의 수백 배). 여러 상대가 동시에 낮은 작업량
헤더를 밀어 넣으면 그 비용이 상대 수만큼 곱해진다 → 패치 0031: RandomX 체인에서는 한 번에 한 상대만, 그 상대가 10초 넘게
멈추면 다른 상대가, 우리가 고른 동기화 상대는 우리가 고르지 않은 상대에게서 언제든 넘겨받는다.

S: 체인을 가진 노드(N 블록). F: 빈 노드(-minimumchainwork=S → 반드시 사전 동기화를 거친다). 가짜 상대는 «진짜 헤더» 를 준다.
판정은 F 의 로그로 한다: 사전 동기화 묶음을 처리할 때마다 찍히는 «more getheaders … to peer=X» 의 X 가 바뀐 횟수가
허락된 넘겨받기(«takes over») 횟수를 넘으면 동시에 돌았다는 뜻이다.
  A 동시 6개: 6개가 한꺼번에 밀어 넣는다 → 끝까지 받고, 바뀜 ≤ 넘겨받기
  B 멈춘 상대: 첫 묶음만 주고 침묵하는 상대가 자리를 잡는다 → 10초 뒤 다른 상대가 넘겨받아 끝까지 받는다
  C 고른 상대 우선: 우리가 고르지 않은 느린 상대(블록 제공 안 함)가 자리를 잡은 뒤 진짜 노드 S 에 나가 연결 → S 가 넘겨받는다
  (바뀜은 체인을 받아들인 순간까지만 센다)
  로그: «Pre-synchronizing blockheaders»(사전)·«Synchronizing blockheaders»(본) 진행 줄이 찍힌다
"""
import json, os, pathlib, re, socket, struct, sys, threading, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import labnode
from labnode import Node, Peer, until, link, ROOT, dsha, MAGIC

N = int(os.environ.get('B07_N', 3000))
OUT, EXC = ROOT / 'results/headersync_test.json', ROOT / 'results/headersync_debug_excerpt.log'
G, SP = 1797331402, 120
results = []


def varint(n):
    return bytes([n]) if n < 0xfd else b'\xfd' + struct.pack('<H', n) if n <= 0xffff else b'\xfe' + struct.pack('<I', n)


def rvarint(b, i):
    c = b[i]
    if c < 0xfd: return c, i + 1
    if c == 0xfd: return struct.unpack_from('<H', b, i + 1)[0], i + 3
    return struct.unpack_from('<I', b, i + 1)[0], i + 5


S = Node(0, '-mocktime=%d' % (G + 1)).start()
desc = S('getdescriptorinfo', 'raw(5220' + '11' * 32 + ')')['descriptor']
t = time.time()
for h in range(1, N + 1):
    S('setmocktime', G + SP * h)
    S('generatetodescriptor', 1, desc, 10 ** 7)
print(f'S 체인 {N} 블록 ({time.time() - t:.0f}s)', flush=True)
WORK = S('getblockchaininfo')['chainwork']
hashes = [S('getblockhash', h) for h in range(N + 1)]
raw = [bytes.fromhex(S('getblockheader', x, False)) for x in hashes]
index = {bytes.fromhex(x)[::-1]: i for i, x in enumerate(hashes)}
END = G + SP * N + 1
S('setmocktime', END)


def batch(after, n=400):
    hs = raw[after + 1:after + 1 + n]
    return varint(len(hs)) + b''.join(x + b'\0' for x in hs)


class Fake(threading.Thread):
    """진짜 헤더를 청하지 않은 채 먼저 밀어 넣고, getheaders 가 오면 이어서 준다.
    mode: normal | silent(첫 묶음 뒤 침묵) | slow(답을 delay 초 늦춤) | repush(첫 묶음을 every 초마다 다시 민다)"""
    def __init__(self, node, mode='normal', services=9, delay=0.0, every=3.0):
        super().__init__(daemon=True)
        self.node, self.mode, self.services, self.delay, self.every = node, mode, services, delay, every
        self.err, self.stop, self.answered, self.asked = None, False, {0}, False

    def connect(self):
        p = Peer.__new__(Peer)
        p.s, p.magic, p.buf = socket.create_connection(('127.0.0.1', self.node.p2p), 10), MAGIC, b''
        p.send('version', struct.pack('<iQq', 70016, self.services, int(time.time())) + b'\0' * 52 + struct.pack('<Q', 7) + b'\0' + struct.pack('<i', 0) + b'\x01')
        return p.handshake()

    def run(self):
        try:
            p = self.connect(); p.s.settimeout(0.5)
            p.send('headers', batch(0)); last = time.time()
            while not self.stop:
                if self.mode == 'repush' and not self.asked and time.time() - last > self.every:
                    p.send('headers', batch(0)); last = time.time()
                try:
                    c, pay = p.recv()
                except (TimeoutError, socket.timeout):
                    continue
                if c == 'ping':
                    p.send('pong', pay)
                elif c == 'getheaders' and self.mode != 'silent':
                    self.asked = True
                    n, i = rvarint(pay, 4)
                    at = max((index[x] for x in (pay[i + 32 * j:i + 32 * j + 32] for j in range(n)) if x in index), default=0)
                    # 이미 보낸 묶음은 다시 보내지 않는다(먼저 밀어 넣은 뒤 «처음부터» 요청이 오면 같은 묶음이 두 번 가서
                    # 노드가 «이어지지 않는 헤더» 로 끊는다 — 원래 Core 동작). 끝까지 보낸 뒤(재다운로드 단계)는 다시 처음부터.
                    if at < N and at not in self.answered:
                        self.answered.add(at)
                        if self.delay: time.sleep(self.delay)
                        p.send('headers', batch(at))
                        if at + 400 >= N: self.answered = {-1}
        except Exception as e:
            self.err = f'{type(e).__name__}: {e}'


def check(name):
    def deco(f):
        t0 = time.time()
        try:
            d = f() or {}; ok = True
        except Exception as e:
            ok, d = False, {'error': f'{type(e).__name__}: {e}'}
        results.append({'name': name, 'ok': ok, 'sec': round(time.time() - t0, 1), **d})
        print('PASS' if ok else 'FAIL', f'{time.time() - t0:6.1f}s', name, '|', json.dumps(d, ensure_ascii=False)[:400], flush=True)
    return deco


slot = [1]


def fresh():
    slot[0] += 1
    return Node(slot[0], f'-minimumchainwork={WORK}', f'-mocktime={END}', '-maxconnections=40').start()


def analyse(F, tag):
    # «Synchronizing blockheaders» 줄은 헤더 수가 RPC 에 보인 직후 잠금 밖에서 찍힌다 — 바로 읽으면 아직 없을 수 있다.
    read = lambda: (F.dir / 'labreg/debug.log').read_text(errors='replace').splitlines()
    until(lambda: any('Synchronizing blockheaders, height:' in l for l in read()), 20, '본 동기화 로그 줄')
    log = read()
    ev = []
    for l in log:
        if 'Synchronizing blockheaders, height:' in l:
            break  # 체인을 받아들인 순간까지만 센다. 그 뒤 자리가 비면 남은 상대가 제 사전 동기화를 잇는 것은 허락된 동작.
        m = re.search(r'more getheaders \(from \w+\) to peer=(\d+)', l)
        if m: ev.append(('batch', int(m.group(1))))
        elif 'Low-work headers sync: peer=' in l and 'takes over' in l: ev.append(('take', l.split('Low-work headers sync: ', 1)[1]))
    batches = [p for k, p in ev if k == 'batch']
    switches = sum(1 for a, b in zip(batches, batches[1:]) if a != b)
    takes = [x for k, x in ev if k == 'take']
    keep = [l for l in log if re.search(r'synchronizing blockheaders|Synchronizing blockheaders|Low-work headers sync|Initial headers sync (started|aborted|transition)', l)]
    with open(EXC, 'a') as f:
        f.write(f'===== {tag}\n' + '\n'.join(keep[:60]) + ('\n…\n' + '\n'.join(keep[-20:]) if len(keep) > 80 else '') + '\n')
    return {'batches': len(batches), 'peers_with_batches': len(set(batches)), 'switches': switches, 'takeovers': len(takes),
            'takeover_lines': takes[:4],
            'presync_log_lines': sum('Pre-synchronizing blockheaders' in l for l in log),
            'sync_log_lines': sum('Synchronizing blockheaders, height:' in l for l in log),
            'deferred': sum('deferred: another peer' in l for l in log), 'dropped': sum('dropped: another peer' in l for l in log)}


def wait_headers(F, sec):
    t0 = time.time()
    until(lambda: F('getblockchaininfo')['headers'] >= N, sec, '헤더 전부 받기')
    return round(time.time() - t0, 1)


EXC.write_text('')


@check('A 동시 6개 — 끝까지 받고, 처리 상대가 바뀐 횟수 ≤ 허락된 넘겨받기')
def _():
    F = fresh(); fakes = [Fake(F) for _ in range(6)]
    for x in fakes: x.start()
    took = wait_headers(F, 600)
    for x in fakes: x.stop = True
    a = analyse(F, 'A'); F.stop()
    assert a['switches'] <= a['takeovers'], a
    assert a['presync_log_lines'] > 0 and a['sync_log_lines'] > 0, a
    return {'seconds': took, **a}


@check('B 멈춘 상대 — 첫 묶음 뒤 침묵하는 상대가 자리를 잡아도 10초 뒤 다른 상대가 넘겨받는다')
def _():
    F = fresh(); s = Fake(F, 'silent', services=0); s.start()
    until(lambda: any(p.get('presynced_headers', -1) >= 0 for p in F('getpeerinfo')), 30, '침묵 상대가 자리를 잡음')
    r = Fake(F, 'repush', services=0, every=3); r.start()
    took = wait_headers(F, 300)
    s.stop = r.stop = True
    a = analyse(F, 'B'); F.stop()
    assert took >= 8 and a['takeovers'] >= 1 and any('stalled' in x for x in a['takeover_lines']), (took, a)
    assert a['switches'] <= a['takeovers'], a
    return {'seconds': took, **a}


@check('C 고른 상대 우선 — 고르지 않은 느린 상대가 자리를 잡아도 우리가 고른 동기화 상대가 넘겨받고, 그 뒤 느린 상대는 끼어들지 못한다')
def _():
    F = fresh(); slow = Fake(F, 'slow', services=0, delay=8); slow.start()
    until(lambda: any(p.get('presynced_headers', -1) >= 0 for p in F('getpeerinfo')), 30, '느린 상대가 자리를 잡음')
    F('addnode', f'127.0.0.1:{S.p2p}', 'onetry')
    took = wait_headers(F, 300)
    slow.stop = True
    a = analyse(F, 'C')
    assert any('not our chosen sync peer' in x for x in a['takeover_lines']), (took, a)
    assert a['switches'] <= a['takeovers'], a
    until(lambda: F('getbestblockhash') == S('getbestblockhash'), 600, 'F 가 블록까지 따라옴')
    blocks = F('getblockcount'); F.stop()
    return {'seconds': took, 'blocks_synced': blocks, **a}


S.stop()
ok = all(r['ok'] for r in results)
OUT.write_text(json.dumps({'ok': ok, 'N': N, 'when': int(time.time()), 'results': results}, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok else 'FAIL', f'{sum(r["ok"] for r in results)}/{len(results)}')
sys.exit(0 if ok else 1)
