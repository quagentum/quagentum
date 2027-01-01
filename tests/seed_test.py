#!/usr/bin/env python3
"""피어 탐색 — DNS 시드, 고정 시드(-labfixedseed), 수동 추가(-addnode). 세 경로를 각각 «그것만» 켜고 시험한다.

컨테이너 자기 네트워크 공간 안(--network none)에서 lo 에 공인 모양 주소(11.x)를 붙인다. 노드는 사설·루프백 주소를
주소록에 넣지 않으므로 이렇게 해야 실제 탐색 경로를 탄다. 호스트 네트워크는 건드리지 않는다.
DNS 시드 이름은 컨테이너의 /etc/hosts(--add-host)로 푼다. 노드는 실제로 getaddrinfo 로 x9.<시드> 를 묻는다.
실행: tests/netlab.sh seed_test.py   (주소를 붙인 뒤 곧바로 uid 10777 로 내려간다)
"""
import fcntl, os, socket, struct, subprocess, sys, time

ADDRS = {'s1': '11.10.0.1', 's2': '11.20.0.1', 'dead': '11.30.0.1', 'n': '11.40.0.1'}


def add_addr(alias, ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fcntl.ioctl(s, 0x8916, struct.pack('16s', alias.encode()) + struct.pack('HH4s8x', socket.AF_INET, 0, socket.inet_aton(ip)))  # SIOCSIFADDR


if os.getuid() == 0:
    for k, (name, ip) in enumerate(ADDRS.items(), 1):
        add_addr(f'lo:{k}', ip)
    os.setgroups([]); os.setgid(10777); os.setuid(10777)
assert os.getuid() == 10777

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from labnode import BIN, DATA, until  # noqa: E402
from rpc import Rpc, RpcError  # noqa: E402

PORT = 29446          # labreg 기본 포트 — DNS 시드가 돌려준 주소에는 기본 포트가 붙는다
failed = 0


def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1
            print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco


class N:
    k = 0

    def __init__(self, ip, *args):
        N.k += 1
        self.ip, self.dir, self.port = ip, DATA / f'seed{N.k}', 33000 + N.k
        self.dir.mkdir(parents=True)
        self.args = [str(BIN / 'bitcoind'), '-chain=labreg', f'-datadir={self.dir}', f'-bind={ip}:{PORT}', f'-rpcport={self.port}',
                     '-listenonion=0', '-natpmp=0', '-discover=0', '-rxcaches=1', '-rxthreads=1', '-dbcache=8', '-par=1', '-debug=net',
                     '-printtoconsole=0', *args]
        self.proc = subprocess.Popen(self.args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.rpc = Rpc('127.0.0.1', self.port, self.dir / 'labreg' / '.cookie')
        until(lambda: self.rpc('getblockcount') >= 0, 60, f'{ip} 시작')

    def __call__(self, *a):
        return self.rpc(*a)

    def log(self):
        return (self.dir / 'labreg' / 'debug.log').read_text(errors='replace')

    def peers(self):
        return sorted(p['addr'].rsplit(':', 1)[0] for p in self('getpeerinfo'))

    def stop(self):
        self.proc.terminate(); self.proc.wait(60)


def fails_to_start(*args):
    d = DATA / f'bad{time.time_ns()}'; d.mkdir()
    p = subprocess.run([str(BIN / 'bitcoind'), '-chain=labreg', f'-datadir={d}', '-printtoconsole=0', *args], capture_output=True, text=True, timeout=60)
    return p.returncode != 0, (p.stderr or p.stdout).strip().splitlines()[-1:]


# 기존 망: s1 ↔ s2, 블록 5개
# 공개 노드처럼 자기 주소를 알린다(-externalip). 그래야 s1 의 주소록에 s2 가 들어가 -seednode 가 나눠 줄 주소가 생긴다
# s1 은 포트 12개로 듣는다 — -seednode 시험에서 시드(s2)의 주소록을 5칸 이상 채우기 위해서다(아래 설명)
EXTRA_PORTS = [PORT + i for i in range(1, 12)]
# s1 은 듣기만 한다(-connect=0). s2 의 자기 알림을 받은 s1 이 스스로 s2 에 붙으면 그 연결의 getaddr 가 s2 의 답 캐시를
# «5칸 채우기 전» 으로 먼저 만들어, 아래 -seednode 시험이 빈 답을 받는다(실측: 시간 초과 1회). 시드 노드 역할에 나가는 연결은 필요 없다.
S1 = N(ADDRS['s1'], '-dnsseed=0', '-fixedseeds=0', '-connect=0', '-listen=1', f'-externalip={ADDRS["s1"]}', *[f'-bind={ADDRS["s1"]}:{p}' for p in EXTRA_PORTS])
S2 = N(ADDRS['s2'], '-dnsseed=0', '-fixedseeds=0', f'-externalip={ADDRS["s2"]}', f'-addnode={ADDRS["s1"]}:{PORT}')
until(lambda: S1('getconnectioncount') >= 1, 60, 's1↔s2')
S1('createwallet', 'w')
wallet = Rpc('127.0.0.1', S1.port, S1.dir / 'labreg' / '.cookie')
wallet.path = '/wallet/w'
S1('generatetoaddress', 5, wallet('getnewaddress'), 1_000_000)
until(lambda: S2('getblockcount') == 5, 60, 's2 동기화')
TIP = S1('getbestblockhash')


def joins(node, what, sec=90):
    until(lambda: node('getbestblockhash') == TIP, sec, what)
    out = [p for p in node('getpeerinfo') if not p['inbound']]
    assert out, '나가는 연결 없음'
    return out


@test('수동 추가만(-seednode): 시드에서 주소를 얻어 간 뒤(addr-fetch) 받은 주소로 붙는다')
def _():
    # getaddr 답은 주소록의 23%(MAX_PCT_ADDR_TO_SEND)뿐이고 약 하루 캐시된다. 주소 1개짜리 시드는 0개를 준다(실측:
    # 받은 것은 시드 자기 알림 1개뿐). 그래서 s2 의 주소록을 s1 의 살아 있는 포트들로 채운다 → 5칸이면 23% = 1개 이상, 무엇이 뽑혀도 붙는다.
    # 같은 IP 의 주소는 주소록의 같은 칸 묶음(64칸)에 들어가고 칸 위치는 노드마다 무작위 열쇠로 정해진다 — 겹치면 addpeeraddress 가
    # success=False 다(실측: 5개만 넣었을 때 3회 중 1회 5칸이 안 참). 그래서 살아 있는 포트 12개를 모두 넣고 5칸 이상을 요구한다.
    # (고정 주소록 -test=addrman 은 regtest 전용이라 labreg 에서 못 쓴다.)
    # s2 에게 getaddr 를 보낸 노드가 아직 없어야 답이 새로 만들어지므로 이 시험이 맨 앞이다.
    added = [p for p in [PORT] + EXTRA_PORTS if S2('addpeeraddress', ADDRS['s1'], p).get('success')]
    until(lambda: sum(a['address'] == ADDRS['s1'] for a in S2('getnodeaddresses', 0)) >= 5, 60, f's2 주소록에 s1 5칸 이상(새로 들어간 포트 {added})')
    n = N(ADDRS['n'], '-dnsseed=0', '-fixedseeds=0', f'-seednode={ADDRS["s2"]}:{PORT}')
    try:
        try:
            out = joins(n, 'seednode 로 동기화', 120)
        except AssertionError:
            (DATA.parent / 'opt/quagentum/results/seed-debug.log').write_text(n.log()[-20000:] + '\n=== S2\n' + S2.log()[-20000:])
            raise
        assert any(p['addr'].startswith(ADDRS['s1'] + ':') for p in out), [p['addr'] for p in out]   # 시드가 준 주소로 붙었다
        assert 'addr-fetch' in n.log(), 'addr-fetch 연결 기록 없음'
        return [f"{p['addr']}({p['connection_type']})" for p in out]
    finally:
        n.stop()


@test('대조: 아무 경로도 없으면 90초 동안 연결 0 (다른 길로 새지 않는다)')
def _():
    n = N(ADDRS['n'], '-dnsseed=0', '-fixedseeds=0')
    try:
        time.sleep(90)
        assert n('getconnectioncount') == 0 and n('getblockcount') == 0, n.peers()
        return '연결 0 · 높이 0'
    finally:
        n.stop()


@test('DNS 시드만: x9.seed.lab.test 를 물어 주소를 얻고 붙어 동기화')
def _():
    n = N(ADDRS['n'], '-labdnsseed=seed.lab.test', '-fixedseeds=0')
    try:
        out = joins(n, 'DNS 시드로 동기화')
        log = n.log()
        assert 'Loading addresses from DNS seed seed.lab.test' in log, 'DNS 시드 조회 기록 없음'
        assert 'addresses found from DNS seeds' in log
        assert {p['addr'].rsplit(':', 1)[0] for p in out} <= {ADDRS['s1'], ADDRS['s2']}
        return f"나가는 연결 {[p['addr'] for p in out]}"
    finally:
        n.stop()


@test('DNS 시드 중 하나가 죽은 주소를 줘도(시드 다중화) 산 주소로 붙는다')
def _():
    n = N(ADDRS['n'], '-labdnsseed=dead.lab.test', '-labdnsseed=seed.lab.test', '-fixedseeds=0')
    try:
        joins(n, '죽은 시드 섞여도 동기화', 150)
        log = n.log()
        assert 'Loading addresses from DNS seed dead.lab.test' in log and 'Loading addresses from DNS seed seed.lab.test' in log
        return '두 시드 모두 조회'
    finally:
        n.stop()


@test('고정 시드만(-labfixedseed, -dnsseed=0): 주소록이 비면 고정 시드를 넣고 붙어 동기화')
def _():
    n = N(ADDRS['n'], '-dnsseed=0', f'-labfixedseed={ADDRS["s2"]}:{PORT}')
    try:
        out = joins(n, '고정 시드로 동기화')
        assert 'Adding fixed seeds' in n.log(), '고정 시드 추가 기록 없음'
        assert out[0]['addr'] == f'{ADDRS["s2"]}:{PORT}', out[0]['addr']
        return out[0]['addr']
    finally:
        n.stop()


@test('-fixedseeds=0 이면 -labfixedseed 가 있어도 쓰지 않는다')
def _():
    n = N(ADDRS['n'], '-dnsseed=0', '-fixedseeds=0', f'-labfixedseed={ADDRS["s2"]}:{PORT}')
    try:
        time.sleep(20)
        assert n('getconnectioncount') == 0 and 'Adding fixed seeds' not in n.log()
    finally:
        n.stop()


@test('수동 추가만(-addnode, 시드 모두 끔): 붙어 동기화')
def _():
    n = N(ADDRS['n'], '-dnsseed=0', '-fixedseeds=0', f'-addnode={ADDRS["s1"]}:{PORT}')
    try:
        out = joins(n, 'addnode 로 동기화')
        assert any(p['connection_type'] == 'manual' for p in out), [p['connection_type'] for p in out]
        return 'manual 연결'
    finally:
        n.stop()


@test('잘못된 값은 시작 거부: 이름 고정 시드·포트 없는 고정 시드·포트 붙은 DNS 시드')
def _():
    out = []
    for a in ('-labfixedseed=seed.lab.test:29446', f'-labfixedseed={ADDRS["s1"]}', '-labdnsseed=seed.lab.test:53', '-labdnsseed='):
        bad, msg = fails_to_start(a)
        assert bad, a
        out.append(a.split('=')[0])
    return f'{len(out)}건 거부'


for x in (S2, S1):
    x.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
