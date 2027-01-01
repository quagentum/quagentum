"""시험 공용: 노드 실행, 블록 만들기, 연결, P2P 상대 흉내. 불러와도 아무것도 실행하지 않는다."""
import argparse, hashlib, json, os, pathlib, shutil, signal, socket, struct, subprocess, sys, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / d) for d in ('tools', 'miner')]
import agent_miner
from agent_miner import build
import emission_ref
from rpc import Rpc, RpcError
from worklib import Work

BIN, DATA = ROOT / os.environ.get('LAB_BUILD', 'build-q') / 'bin', pathlib.Path(os.environ.get('LAB_DATA', '/data'))
MAGIC = bytes([0xdc, 0xa3, 0xc1, 0xe9])
dsha = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()
COIN = 10 ** 8


def until(f, sec=60, what=''):
    end = time.time() + sec
    while time.time() < end:
        try:
            if f():
                return
        except (OSError, RpcError, json.JSONDecodeError):
            pass
        time.sleep(0.05)
    raise AssertionError('시간 초과: ' + what)


class Node:
    def __init__(self, i, *extra, chain='labreg', bin=None, prefix=()):
        # bin/prefix: 다른 빌드(예: ARM build-arm/bin)를 실행기(예: qemu-aarch64)로 띄울 때만 쓴다.
        self.chain, self.i, self.dir, self.p2p, self.port = chain, i, DATA / f'n{i}', 31000 + i, 32000 + i
        self.bin, self.prefix = pathlib.Path(bin) if bin else BIN, tuple(prefix)
        self.extra = extra
        self.dir.mkdir(parents=True, exist_ok=True)
        self.rpc = Rpc('127.0.0.1', self.port, self.dir / chain / '.cookie')

    def start(self, *more):
        self.proc = subprocess.Popen([*self.prefix, self.bin / 'bitcoind', f'-chain={self.chain}', f'-datadir={self.dir}', f'-bind=127.0.0.1:{self.p2p}', f'-rpcport={self.port}',
                                      '-listenonion=0', '-natpmp=0', '-dnsseed=0', '-fixedseeds=0', '-rxcaches=1', '-rxthreads=2', '-dbcache=8', '-par=1', '-fallbackfee=0.0001',
                                      '-txindex=1', '-debug=net', '-debug=validation', '-printtoconsole=0', '-maxmempool=20', *self.extra, *more])
        until(lambda: self.rpc('getblockcount') >= 0, 60, f'노드 {self.i} 시작')
        return self

    def stop(self, kill=False):
        self.proc.send_signal(signal.SIGKILL if kill else signal.SIGTERM)
        self.proc.wait(60)

    def __call__(self, *a, **k):
        return self.rpc(*a, **k)

    def wallet(self, name):
        r = Rpc('127.0.0.1', self.port, self.dir / self.chain / '.cookie')
        r.path = '/wallet/' + name
        return r


class Emission:
    """노드와 별개로 헤더의 난이도만 읽어 블록마다 받을 수 있는 보상과 누적 발행을 계산한다(tools/emission_ref.py).
    블록 해시로 기억하므로 되돌림이 있어도 가지마다 맞다."""
    def __init__(self, n, rule=emission_ref.LABREG):
        self.n, self.known, self.rule = n, {}, rule     # known: 해시 → (보상, 누적)

    def at(self, hash_):
        todo = []
        while hash_ not in self.known:
            h = self.n('getblockheader', hash_)
            if h['height'] == 0:
                self.known[hash_] = (0, 0)
                break
            todo.append((hash_, int(h['bits'], 16), h['previousblockhash'])); hash_ = h['previousblockhash']
        for x, bits, prev in reversed(todo):
            s = emission_ref.subsidy(emission_ref.work(bits), self.known[prev][1], self.rule)
            self.known[x] = (s, self.known[prev][1] + s)
        return self.known[todo[0][0] if todo else hash_]

    def height(self, h):
        return self.at(self.n('getblockhash', h))

    def next(self, t):
        """블록 틀 t 로 만들 블록의 보상."""
        return emission_ref.subsidy(emission_ref.work(int(t['bits'], 16)), self.at(t['previousblockhash'])[1], emission_ref.LABREG)


share = lambda reward: reward * 500 // 10000      # 제안자·커뮤니티 몫 5%, 내림


T0 = int(time.time())


def settime(nodes, t):
    for n in nodes:
        n('setmocktime', t)


def mine(n, count, addr, others=()):
    """블록마다 시각을 120초씩 올려 실제 일정과 같은 조건을 만든다."""
    for _ in range(count):
        settime([n, *others], max(T0 + 120 * (n('getblockcount') + 1), n('getblockheader', n('getbestblockhash'))['time'] + 1))
        n('generatetoaddress', 1, addr, 1000000)
        # 실제로는 다음 블록까지 120초가 있다. 기다리지 않으면 시각만 20분 넘게 뛰어 노드들이 무응답으로 보고 끊는다.
        if others:
            same(n, *others)


def relayed(txid, to, nodes):
    base = T0 + 120 * A('getblockcount')
    step = iter(range(1, 10 ** 6))
    until(lambda: settime(nodes, base + min(next(step), 110)) or txid in to('getrawmempool'), 60, '거래 전파')


def same(*nodes, sec=90):
    until(lambda: len({n('getbestblockhash') for n in nodes}) == 1, sec, '같은 블록으로 모이기')


def link(a, b, on=True):
    if on:
        a('addnode', f'127.0.0.1:{b.p2p}', 'onetry')
        until(lambda: all(any(p['version'] > 0 for p in x('getpeerinfo')) for x in (a, b)), 30, '연결')
    else:
        for x in (a, b):
            for p in x('getpeerinfo'):
                try:
                    x('disconnectnode', '', p['id'])
                except RpcError:
                    pass
        until(lambda: a('getconnectioncount') == 0, 30, '연결 끊기')


def solve(head, finish, target, key, bad=False):
    w = Work(key)
    try:
        if not bad:
            return finish(w.grind(head + b'\0' * 4, target))
        n = 0
        while int.from_bytes(w.hash(head + struct.pack('<I', n)), 'little') <= target:
            n += 1
        return finish(n)
    finally:
        w.close()


class Peer:
    """최소 P2P 상대. 일부러 잘못된 데이터를 보낸다."""
    def __init__(self, n, magic=MAGIC):
        self.s, self.magic, self.buf = socket.create_connection(('127.0.0.1', n.p2p), 10), magic, b''
        self.send('version', struct.pack('<iQq', 70016, 9, int(time.time())) + b'\0' * 52 + struct.pack('<Q', 7) + b'\0' + struct.pack('<i', 0) + b'\x01')

    def send(self, cmd, p=b''):
        self.s.sendall(self.magic + cmd.encode().ljust(12, b'\0') + struct.pack('<I', len(p)) + dsha(p)[:4] + p)

    def recv(self):
        while True:
            if len(self.buf) >= 24:
                ln = struct.unpack('<I', self.buf[16:20])[0]
                if len(self.buf) >= 24 + ln:
                    cmd, pay = self.buf[4:16].rstrip(b'\0').decode(), self.buf[24:24 + ln]
                    self.buf = self.buf[24 + ln:]
                    return cmd, pay
            d = self.s.recv(65536)
            if not d:
                raise ConnectionError('상대가 끊음')
            self.buf += d

    def handshake(self):
        while self.recv()[0] != 'version':
            pass
        self.send('verack')
        while self.recv()[0] != 'verack':
            pass
        return self

    def dropped(self, sec=30):
        self.s.settimeout(sec)
        try:
            while True:
                c, p = self.recv()
                if c == 'ping':
                    self.send('pong', p)
        except ConnectionError:
            return True
        except TimeoutError:
            return False
