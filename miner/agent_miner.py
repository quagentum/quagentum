#!/usr/bin/env python3
"""사람 개입 없이 도는 채굴기. 표준 라이브러리만 쓴다.

멈추는 조건(스스로 풀리면 다시 시작한다):
  - 노드에 연결된 상대가 없거나, 초기 동기화 중이거나, 헤더보다 블록이 2개 넘게 뒤처짐
  - 호스트 여유 메모리·디스크 부족, 온도 초과, 배터리로 작동 중, 다른 일이 CPU 를 많이 쓰는 중
시작하지 않는 조건: 채굴을 금지하는 클라우드 서버이거나 종류를 알 수 없는 가상 서버(guard.py)
CPU 상한은 --cpu 로 정한다(예: 50 = 코어 절반). 채굴한 만큼 쉬는 방식이라 실제 사용률이 상한을 넘지 않는다.
"""
import argparse, hashlib, http.client, json, os, pathlib, random, re, shutil, signal, struct, sys, threading, time

# Windows 의 묶음 파이썬(embeddable)은 스크립트 폴더를 경로에 넣지 않는다 — 둘 다 직접 넣는다
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(pathlib.Path(__file__).resolve().parent.parent / 'tools')]
import guard
from rpc import Rpc, RpcError
from worklib import Work

# 기록이 파일·파이프로 갈 때 Windows 파이썬은 지역 인코딩(영문판 cp1252)을 써 한글 기록에서 죽는다 — 늘 UTF-8 로
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
dsha = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()
log = lambda *a: print(time.strftime('%H:%M:%S'), *a, flush=True)


def varint(n):
    return bytes([n]) if n < 0xfd else b'\xfd' + struct.pack('<H', n) if n < 0x10000 else b'\xfe' + struct.pack('<I', n)


def script_num(n):
    """BIP34 높이 표기: 1~16 은 OP_1~OP_16, 그 위는 최소 길이 정수."""
    if 1 <= n <= 16:
        return bytes([0x50 + n])
    b = n.to_bytes((n.bit_length() + 8) // 8, 'little')
    return bytes([len(b)]) + b


def miner_name(s):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._-]{0,23}', s):
        raise argparse.ArgumentTypeError('이름은 영문·숫자로 시작하고 영문·숫자·공백·._- 만 24자까지')
    return b'/' + s.encode() + b'/'


def merkle(hashes):
    while len(hashes) > 1:
        if len(hashes) % 2:
            hashes.append(hashes[-1])
        hashes = [dsha(hashes[i] + hashes[i + 1]) for i in range(0, len(hashes), 2)]
    return hashes[0]


def build(t, script, extra):
    """블록 템플릿 → (논스 앞 76바이트, 논스를 받아 전체 블록을 만드는 함수, 목표값)"""
    outs = [(t['coinbasevalue'], script)]
    outs += [(o['value'], bytes.fromhex(o['script'])) for o in t.get('coinbase_required_outputs', [])]
    if 'default_witness_commitment' in t:
        outs.append((0, bytes.fromhex(t['default_witness_commitment'])))
    sig = script_num(t['height']) + bytes([len(extra)]) + extra
    vin = b'\x01' + b'\0' * 32 + b'\xff' * 4 + varint(len(sig)) + sig + b'\xff' * 4
    vout = varint(len(outs)) + b''.join(struct.pack('<q', v) + varint(len(s)) + s for v, s in outs)
    base = struct.pack('<i', 2) + vin + vout + b'\0' * 4
    full = struct.pack('<i', 2) + b'\0\x01' + vin + vout + b'\x01\x20' + b'\0' * 32 + b'\0' * 4
    root = merkle([dsha(base)] + [bytes.fromhex(x['txid'])[::-1] for x in t['transactions']])
    head = struct.pack('<i', t['version']) + bytes.fromhex(t['previousblockhash'])[::-1] + root + struct.pack('<I', t['curtime']) + bytes.fromhex(t['bits'])[::-1]
    body = varint(1 + len(t['transactions'])) + full + b''.join(bytes.fromhex(x['data']) for x in t['transactions'])
    return head, lambda n: (head + struct.pack('<I', n) + body).hex(), int(t['target'], 16)


def follow_parent(m):
    """지갑 프로그램이 강제로 죽으면 채굴기만 남아, 주인이 멈춰도 계속 캔다. 커널이 닫아 주는 파이프로 그것을 안다.
    Windows 에는 SIGTERM 이 없어(보내면 즉시 강제 종료) 지갑이 «그만» 을 이 파이프를 닫는 것으로 알린다 — 같은 길로 끝낸다."""
    while os.read(0, 1024):
        pass
    m.stop()
    time.sleep(20)
    os._exit(4)


def cgroup_room(root='/sys/fs/cgroup'):
    """컨테이너 메모리 상한까지 남은 MB. 상한이 없으면 아주 큰 값. 바로 비울 수 있는 파일 캐시는 쓴 것으로 치지 않는다."""
    try:
        top = (pathlib.Path(root) / 'memory.max').read_text().strip()
        if top == 'max':
            return 1 << 30
        used = int((pathlib.Path(root) / 'memory.current').read_text())
        cache = next((int(l.split()[1]) for l in (pathlib.Path(root) / 'memory.stat').read_text().splitlines() if l.startswith('inactive_file ')), 0)
        return max(0, int(top) - used + cache) >> 20
    except FileNotFoundError:
        return 1 << 30


class Miner:
    def __init__(self, a):
        self.a, self.rpc = a, Rpc(a.rpchost, a.rpcport, a.cookie)
        self.work = self.key = None
        self.running = True
        self.found = self.stale = 0
        self.reason = self.address = self.script = None
        self.paid = None                    # (높이, 주소, 스크립트) 마지막으로 캔 블록의 보상 주소
        self.hps = 20.0
        self.load, self.other, self.hot, self.fast = guard.OtherLoad(), 0.0, False, False

    def stop(self):
        self.running = False
        if self.work:
            self.work.stop()

    def peers(self):
        """인사 절차를 마친 상대만 센다. 다른 망의 노드는 60초까지 연결된 것처럼 보인다."""
        return sum(p['version'] > 0 for p in self.rpc('getpeerinfo'))

    def blocked(self):
        """채굴하면 안 되는 이유. 없으면 None."""
        i = self.rpc('getblockchaininfo')
        if i['blocks'] == 0 and i['time'] > time.time():  # 첫 블록에 적힌 시각 = 예고한 시작 시각
            return '시작 시각을 기다리는 중: ' + time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(i['time']))
        if self.peers() < self.a.minpeers:
            return '연결된 노드가 없음'
        if i['initialblockdownload']:
            return '초기 동기화 중'
        if i['headers'] - i['blocks'] > 2:
            return f"블록 {i['headers'] - i['blocks']}개 뒤처짐"
        t = guard.temperature()
        self.hot = t is not None and t >= self.a.maxtemp - (10 if self.hot else 0)  # 한 번 멈추면 10도 식은 뒤 다시 시작한다
        if self.hot:
            return f'온도 {t:.0f}도'
        battery = guard.on_battery()
        if battery is None:
            return '전원 상태를 알 수 없음'      # 확인하지 못하면 채굴하지 않는다
        if battery:
            return '배터리로 작동 중'
        other = self.load.sample()
        self.other = self.other if other is None else other
        if self.other * 100 > self.a.maxload:
            return f'다른 일이 CPU 를 쓰는 중({self.other:.0%})'
        mem = min(guard.available_mb(), cgroup_room())
        if not self.work:
            self.fast = guard.pick_fast(self.a.memory, mem, self.a.minmem)
        mem = guard.available_mb()
        need = 0 if self.work else guard.FAST_MB if self.fast else guard.LIGHT_MB  # 아직 안 잡은 RandomX 메모리(MB)
        if mem < self.a.minmem + need:
            return f'여유 메모리 {mem}MB'
        if cgroup_room() < need:
            return f'컨테이너 메모리 상한까지 {cgroup_room()}MB 남음({need}MB 필요)'
        if shutil.disk_usage(self.a.datadir or os.path.abspath(os.sep)).free < self.a.mindisk << 30:
            return '디스크 부족'
        if self.paid and self.read_address() == self.paid[1] and self.still_paid():
            return '새 보상 주소를 기다리는 중'

    def read_address(self):
        return self.a.address or pathlib.Path(self.a.address_file).read_text().strip()

    def still_paid(self):
        """마지막으로 캔 블록이 아직 우리 체인에 있는가. 되돌려졌으면 지갑도 주소를 바꾸지 않으므로 같은 주소로 계속 캔다."""
        height, _, script = self.paid
        if height > self.rpc('getblockcount'):
            return False
        block = self.rpc('getblock', self.rpc('getblockhash', height), 2)
        return any(o['scriptPubKey']['hex'] == script for o in block['tx'][0]['vout'])

    def won(self, height):
        """보상 주소는 한 번만 쓴다. 지갑이 파일을 바꾸기 전에 다음 블록을 같은 주소로 캐지 않는다. --address 는 사용자가 고정한 것이라 그대로 쓴다."""
        self.paid = None if self.a.address else (height, self.address, self.script)

    def report(self):
        """지금 상태를 파일에 남긴다. 채굴 중이라는 사실을 숨기지 않기 위한 것으로, 지갑 프로그램과 MCP 가 읽는다."""
        if not getattr(self.a, 'status', None):
            return
        tmp = f'{self.a.status}.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'pid': os.getpid(), 'time': int(time.time()), 'mining': self.reason is None, 'reason': self.reason, 'found': self.found, 'stale': self.stale,
                       'memory': 'fast' if self.fast else 'light', 'cpu_seconds': round(time.process_time(), 2), 'hashes_per_second': round(self.hps, 1)}, f, ensure_ascii=False)
        os.replace(tmp, self.a.status)

    def template(self):
        """새 블록 재료. 받을 주소도 매번 다시 읽는다. 지갑 프로그램이 보상을 받을 때마다 파일의 주소를 바꾼다."""
        address = self.read_address()
        if address != self.address:
            self.script, self.address = self.rpc('validateaddress', address)['scriptPubKey'], address
        return self.rpc('getblocktemplate', {'rules': ['segwit']})

    def wait(self, sec):
        end = time.time() + sec
        while self.running and time.time() < end:
            time.sleep(0.2)

    def step(self):
        why = self.blocked()
        if why != self.reason:
            log('정지:' if why else '채굴 시작', why or '')
            self.reason = why
        self.report()
        if why:
            return self.wait(5)
        t = self.template()
        if t['rx_key'] != self.key:
            if self.work:
                self.work.close()
                self.work = None
            log('키 준비, 높이', t['height'])
            self.work = Work(bytes.fromhex(t['rx_key']), full=self.fast, threads=self.a.threads)
            self.key = t['rx_key']
        head, finish, target = build(t, bytes.fromhex(self.script), os.urandom(8) + getattr(self.a, 'name', b''))
        start, end = 0, time.time() + self.a.refresh
        while self.running and time.time() < end and start < 2 ** 32:  # 논스를 다 쓰면 새 템플릿을 받는다
            n, t0 = min(max(1, int(self.hps / 2)), 2 ** 32 - start), time.time()
            c0 = time.process_time()
            got = self.work.grind(head + b'\0' * 4, target, start, n)
            took = max(time.time() - t0, 1e-3)
            if got is not None:
                res = self.rpc('submitblock', finish(got))
                if res is None:
                    self.found += 1
                    self.won(t['height'])
                    log(f"블록 {t['height']} 채굴, 누적 {self.found}")
                else:
                    self.stale += 1
                    log(f"블록 {t['height']} 거절: {res}")
                return
            start += n
            self.hps = 0.7 * self.hps + 0.3 * n / took
            self.wait_cpu(time.process_time() - c0, took)
            if self.rpc('getbestblockhash') != t['previousblockhash']:
                return
            if self.peers() < self.a.minpeers:
                return

    def attempt(self):
        """시험망 저부하 방식: 간격마다 정해진 횟수만 풀어 보고 메모리를 돌려준다."""
        why = self.blocked()
        if why != self.reason:
            log('정지:' if why else '채굴 시작(저부하)', why or '')
            self.reason = why
        self.report()
        if why:
            return self.wait(5)
        t = self.template()
        head, finish, target = build(t, bytes.fromhex(self.script), os.urandom(8) + getattr(self.a, 'name', b''))
        self.work = Work(bytes.fromhex(t['rx_key']), full=False, threads=1)
        try:
            got = self.work.grind(head + b'\0' * 4, target, 0, self.a.tries)
        finally:
            self.work.close()
            self.work = None
        if got is not None:
            res = self.rpc('submitblock', finish(got))
            self.found, self.stale = self.found + (res is None), self.stale + (res is not None)
            if res is None:
                self.won(t['height'])
            log(f"블록 {t['height']} " + ('채굴' if res is None else f'거절: {res}') + f', 누적 {self.found}')
        self.report()
        self.wait(random.uniform(0.5, 1.5) * self.a.interval)  # 여러 채굴기가 같은 순간에 몰리지 않게 흩는다

    def wait_cpu(self, used, took):
        """쓴 CPU 시간 기준으로 쉰다. 걸린 시간으로 재면 컨테이너 제한에 막힌 시간까지 또 쉬게 된다."""
        idle = used * 100 / self.a.cpu - took
        if idle > 0:
            time.sleep(idle)

    def run(self):
        while self.running:
            try:
                ok, why = guard.allowed(self.rpc('getblockchaininfo')['chain'], self.a.interval, permitted=self.a.provider_permits)
                if ok and self.a.interval and self.rpc('getblockchaininfo')['chain'] != 'labreg':
                    ok, why = False, '--interval 은 시험망(labreg) 전용입니다'
                if not ok:
                    self.reason = why
                    self.report()
                    log('채굴하지 않음:', why)
                    return 3
                break
            except (OSError, RpcError, json.JSONDecodeError) as e:
                log('노드 대기:', e)
                self.wait(3)
        while self.running:
            try:
                self.attempt() if self.a.interval else self.step()
            except (OSError, http.client.HTTPException, RpcError, json.JSONDecodeError) as e:
                if str(e) != self.reason:
                    log('노드 오류, 다시 시도:', e)
                self.reason = str(e)
                self.report()
                self.wait(5)
        self.reason = '종료함'
        self.report()
        log(f'종료. 채굴 {self.found}, 거절 {self.stale}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    to = p.add_mutually_exclusive_group(required=True)
    to.add_argument('--address')
    to.add_argument('--address-file', help='받을 주소를 적은 파일. 블록을 만들 때마다 다시 읽는다')
    p.add_argument('--name', type=miner_name, default=b'', help='현황판에 보일 이름(선택). 블록에 영구히 남고 누구나 본다')
    p.add_argument('--rpchost', default='127.0.0.1')
    p.add_argument('--rpcport', type=int, default=29332)
    p.add_argument('--cookie', required=True)
    p.add_argument('--threads', type=int, default=1)
    p.add_argument('--cpu', type=float, default=50, help='코어 1개를 100 으로 본 상한')
    p.add_argument('--memory', choices=('auto', 'light', 'fast'), default='auto', help='fast 는 메모리 2.3GB 를 쓴다. auto 는 넉넉할 때만 fast')
    p.add_argument('--interval', type=float, default=0, help='시험망(labreg) 전용: 이 간격(초)마다 --tries 번만 풀어 본다')
    p.add_argument('--tries', type=int, default=64)
    p.add_argument('--maxtemp', type=float, default=85, help='이 온도(℃) 이상이면 멈춤')
    p.add_argument('--maxload', type=float, default=60, help='다른 프로그램의 CPU 사용이 이 비율(%%)을 넘으면 멈춤')
    p.add_argument('--provider-permits', action='store_true', help='서버 제공자가 채굴을 허락했음을 주인이 확인했을 때만')
    p.add_argument('--status', help='현재 상태를 적을 파일')
    p.add_argument('--with-parent', action='store_true', help='표준입력이 닫히면(나를 띄운 프로그램이 죽으면) 같이 끝난다')
    p.add_argument('--refresh', type=float, default=30, help='템플릿을 새로 받는 간격(초)')
    p.add_argument('--minpeers', type=int, default=1)
    p.add_argument('--minmem', type=int, default=300, help='이보다 여유 메모리가 적으면 멈춤(MB)')
    p.add_argument('--mindisk', type=int, default=8, help='이보다 여유 디스크가 적으면 멈춤(GB)')
    p.add_argument('--datadir', help='여유 디스크를 잴 폴더(노드 자료가 있는 곳). 없으면 시스템 루트')
    a = p.parse_args()
    if a.threads < 1 or not 0 < a.cpu <= 100 * a.threads:
        p.error('--threads 는 1 이상, --cpu 는 0 초과 100×threads 이하')
    if a.interval < 0 or a.tries < 1:
        p.error('--interval 은 0 이상, --tries 는 1 이상')
    if a.refresh <= 0 or a.minpeers < 1:
        p.error('--refresh 는 0 초과, --minpeers 는 1 이상')
    m = Miner(a)
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: m.stop())
    if a.with_parent:
        threading.Thread(target=follow_parent, args=(m,), daemon=True).start()
    sys.exit(m.run())
