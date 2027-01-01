#!/usr/bin/env python3
"""노드·지갑·채굴기·탐색기 통합 시험. 인터넷이 없는 컨테이너 하나에서 노드 3개를 띄운다.
실행: tests/run.sh   결과: 화면 + results/itest.json"""
import labnode
from labnode import *

results = []


def dump(name):
    for n in (A, B, C):
        try:
            print(f'  n{n.i}', n('getblockcount'), n('getblockchaininfo')['headers'], [(x['id'], x['version'], x['synced_blocks'], x['inflight']) for x in n('getpeerinfo')], 'mock', n('getmempoolinfo')['size'])
        except Exception as e:
            print(f'  n{n.i}', e)
        log = (n.dir / 'labreg/debug.log').read_text(errors='replace').splitlines()
        (ROOT / f'results/fail-{len(results)}-n{n.i}.log').write_text('\n'.join(log[-1500:]))


def test(name):
    def deco(f):
        t = time.time()
        try:
            detail = f() or ''
            ok = True
        except Exception as e:
            ok, detail = False, f'{type(e).__name__}: {e}'
            dump(name)
        results.append({'name': name, 'ok': ok, 'sec': round(time.time() - t, 1), 'detail': detail})
        print('PASS' if ok else 'FAIL', f'{time.time() - t:6.1f}s', name, '|', detail, flush=True)
        return f
    return deco


shutil.rmtree(DATA / 'n5', ignore_errors=True); shutil.rmtree(DATA / 'n0', ignore_errors=True); shutil.rmtree(DATA / 'n1', ignore_errors=True); shutil.rmtree(DATA / 'n2', ignore_errors=True)
# 처음부터 시험용 시각으로 켠다. 나중에 과거로 돌리면 이미 잡힌 타이머가 그만큼 멈춘다.
A, B, C = (Node(i).start('-mocktime=1797331403') for i in range(3))
T0 = A('getblockheader', A('getblockhash', 0))['time']
for n in (A, B, C):
    n('createwallet', 'w')
link(A, B); link(C, B)
WA = A('getnewaddress')
labnode.A, labnode.T0 = A, T0  # 공용 함수(mine·relayed)가 쓰는 기준
E = Emission(A)


@test('같은 첫 블록, 비트코인과 다른 식별값')
def _():
    assert A('getblockhash', 0) == B('getblockhash', 0) == '8bb8abfd2136901a53ad7aeddccf01db13b1023c229b726f5bcb8799923d4e66'
    assert WA.startswith('qlabrt1')
    for btc in ('bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq', '1BoatSLRHtKNngkdXEeobR76b53LETtpyT', 'bcrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kygt080'):
        assert not A('validateaddress', btc)['isvalid'], btc
    for magic in (b'\xf9\xbe\xb4\xd9', b'\xfa\xbf\xb5\xda'):
        assert Peer(A, magic).dropped(15), '비트코인 magic 으로 붙은 상대가 끊기지 않음'
    return WA


@test('범위를 벗어난 자원 설정은 시작을 거부')
def _():
    d = DATA / 'bad'; d.mkdir()
    for opt in ('-rxcaches=0', '-rxcaches=99', '-rxthreads=0', '-rxthreads=999'):
        r = subprocess.run([BIN / 'bitcoind', '-chain=labreg', f'-datadir={d}', opt], capture_output=True, text=True, timeout=30)
        assert r.returncode != 0 and opt.split('=')[0] + ' must be' in r.stderr, (opt, r.returncode, r.stderr[-200:])


@test('비트코인 노드와는 연결되지 않음')
def _():
    d = DATA / 'btc'; d.mkdir()
    p = subprocess.Popen([BIN / 'bitcoind', '-chain=regtest', '-allowupstreamchains', f'-datadir={d}', '-bind=127.0.0.1:31050', '-rpcport=32050', '-listenonion=0', '-dbcache=8', '-disablewallet', '-printtoconsole=0'])
    r = Rpc('127.0.0.1', 32050, d / 'regtest/.cookie')
    try:
        until(lambda: r('getblockcount') == 0, 60, '비트코인 노드 시작')
        last = max(x['id'] for x in A('getpeerinfo'))
        r('addnode', f'127.0.0.1:{A.p2p}', 'onetry'); A('addnode', '127.0.0.1:31050', 'onetry')
        ours = lambda: [x for x in A('getpeerinfo') if x['addr'].endswith(':31050') or x['id'] > last]
        tried = False
        end = time.time() + 90
        while time.time() < end:
            seen, theirs = ours(), r('getpeerinfo')
            tried = tried or bool(seen and theirs)
            assert not [x for x in seen + theirs if x['version']], '인사 절차가 성립함'
            if tried and not seen and not theirs:
                return f'{time.time() - end + 90:.0f}초 뒤 양쪽 모두 끊김'
            time.sleep(0.5)
        raise AssertionError(f'시도 {tried}, 남은 연결 {len(ours())}/{len(r("getpeerinfo"))}')
    finally:
        p.terminate(); p.wait(60)


@test('채굴한 110블록이 세 노드에 전파')
def _():
    mine(A, 110, WA, (B, C)); same(A, B, C)
    assert A('getblockchaininfo')['blocks'] == 110


@test('보상이 기준 계산과 같고 그중 5%가 제안자 주소로')
def _():
    cb = A('getblock', A('getbestblockhash'), 2)['tx'][0]
    v = [(o['scriptPubKey']['hex'], round(o['value'] * COIN)) for o in cb['vout']]
    due = '5220' + (ROOT / 'e2e/founding_roots.txt').read_text().split()[(A('getblockcount') - 1) // 50]   # 50블록마다 새 주소
    reward = E.at(A('getbestblockhash'))[0]
    assert (due, share(reward)) in v and sum(x[1] for x in v) == reward, (v, reward)


def template(n):
    t = n('getblocktemplate', {'rules': ['segwit']})
    return t, bytes.fromhex(t['rx_key'])


def submit(n, change=None, **kw):
    t, key = template(n)
    if change:
        change(t)
    return n('submitblock', solve(*build(t, bytes.fromhex(A('validateaddress', WA)['scriptPubKey']), b'testtest'), key, **kw))


@test('제안자 몫이 없거나 부족한 블록은 거부')
def _():
    def drop(t): t['coinbasevalue'] += t.pop('coinbase_required_outputs')[0]['value']
    def short(t): t['coinbase_required_outputs'][0]['value'] -= 1; t['coinbasevalue'] += 1
    def greedy(t): t['coinbasevalue'] += 1
    r = [submit(A, f) for f in (drop, short, greedy)]
    assert r == ['bad-cb-founding', 'bad-cb-founding', 'bad-cb-amount'], r
    return ', '.join(r)


@test('가짜 작업증명·틀린 난이도·미래 시각은 거부')
def _():
    def bits(t): t['bits'] = '207ffffe'
    def future(t): t['curtime'] = A('getblocktemplate', {'rules': ['segwit']})['curtime'] + 700
    r = [submit(A, bad=True), submit(A, bits), submit(A, future)]
    assert r == ['high-hash', 'bad-diffbits', 'time-too-new'], r
    return ', '.join(r)


@test('정상 블록은 외부 채굴 코드로 만들어도 통과')
def _():
    h = A('getblockcount'); r = submit(A)
    assert r is None and A('getblockcount') == h + 1, r
    same(A, B, C)


@test('가짜 작업증명 헤더를 보낸 상대는 끊김')
def _():
    t, key = template(A)
    head, _, target = build(t, b'\x51', b'x')
    w = Work(key); n = 0
    while int.from_bytes(w.hash(head + struct.pack('<I', n)), 'little') <= target:
        n += 1
    w.close()
    p = Peer(A).handshake()
    p.send('headers', b'\x01' + head + struct.pack('<I', n) + b'\0')
    assert p.dropped(), '끊기지 않음'
    assert A('getblockcount') == A('getblockchaininfo')['headers']


@test('재다운로드 단계에서 바꿔 보낸 가짜 헤더도 거부')
def _():
    """사전 검사 때는 진짜 헤더 800개를, 다시 받을 때는 마지막 하나만 가짜로 바꿔 보낸다."""
    gen, w = A('getblockhash', 0), None
    key = bytes.fromhex(gen)[::-1]
    w, chain, prev = Work(key, threads=2), [], key
    for h in range(1, 801):
        head = struct.pack('<i', 4) + prev + b'\0' * 32 + struct.pack('<II', T0 + 120 * h, 0x207fffff)
        n = w.grind(head + b'\0' * 4, 0x7fffff << 232)
        chain.append(head + struct.pack('<I', n)); prev = dsha(chain[-1])
    head, n = chain[-1][:76], 0
    while int.from_bytes(w.hash(head + struct.pack('<I', n)), 'little') <= 0x7fffff << 232:
        n += 1
    fake = head + struct.pack('<I', n); w.close()
    v = Node(5); v.start(f'-mocktime={T0 + 120 * 801}', '-minimumchainwork=0x642')  # 첫 블록 포함 801개의 작업량
    try:
        log = lambda: (v.dir / 'labreg/debug.log').read_text(errors='replace')
        p = Peer(v).handshake(); p.s.settimeout(90)
        send = lambda hs: p.send('headers', b'\xfd' + struct.pack('<H', len(hs)) + b''.join(x + b'\0' for x in hs))
        send(chain[:400]); again = False
        mid, dropped = dsha(chain[399]), False
        try:
            while True:
                c, d = p.recv()
                if c == 'ping':
                    p.send('pong', d)
                if c != 'getheaders':
                    continue
                first = d[5:37]
                if first == mid:
                    send(chain[400:799] + [fake] if again else chain[400:])
                elif first == key and not again and 'Initial headers sync transition' in log():
                    again = True; send(chain[:400])
        except ConnectionError:
            dropped = True
        text = log()
        assert again and dropped and 'releasing all at height=800' in text and 'RandomX proof of work failed' in text, (again, dropped, text[-600:])
        assert v('getblockchaininfo')['headers'] == 799
    finally:
        v.stop()


@test('송금과 수수료, 확인')
def _():
    txid = A('sendtoaddress', B('getnewaddress'), 12.5)
    relayed(txid, B, (A, B, C))
    mine(A, 1, WA, (B, C)); same(A, B, C)
    assert B('getbalance') == 12.5, B('getbalance')
    return txid


@test('지갑 백업을 다른 노드에서 복구')
def _():
    B('backupwallet', '/data/backup.dat')
    C('restorewallet', 'restored', '/data/backup.dat')
    got = C.wallet('restored')('getbalance')
    C('unloadwallet', 'restored')
    assert got == B('getbalance') == 12.5, got


@test('망 분리 → 이중지불 시도 → 작업량 많은 쪽으로 합류')
def _():
    link(B, A, False); link(B, C)
    u = next(x for x in A('listunspent', 100) if x['amount'] >= 9)
    def tx(addr):
        raw = A('createrawtransaction', [{'txid': u['txid'], 'vout': u['vout']}], {addr: round(u['amount'] - 0.001, 8)})
        return A('signrawtransactionwithwallet', raw)['hex']
    honest, double = tx(C('getnewaddress')), tx(B('getnewaddress'))
    a = A('sendrawtransaction', honest); mine(A, 2, WA)
    b = B('sendrawtransaction', double); mine(B, 4, B('getnewaddress'), (C,)); same(B, C)
    assert A('getbestblockhash') != B('getbestblockhash')
    assert A('gettransaction', a)['confirmations'] == 2
    old = A('getbestblockhash')
    settime([A], B('getblockheader', B('getbestblockhash'))['time'])
    link(A, B); same(A, B, C)
    assert A('getblockheader', old)['confirmations'] == -1
    assert A('gettransaction', a)['confirmations'] < 0 and B('getrawtransaction', b, 1)['confirmations'] == 4
    return f'되돌려진 거래 {a[:12]}'


@test('강제 종료(kill -9) 뒤 복구')
def _():
    B.stop(kill=True)
    mine(A, 3, WA)
    B.start(f"-mocktime={A('getblockheader', A('getbestblockhash'))['time'] + 1}"); B('loadwallet', 'w') if 'w' not in B('listwallets') else None
    settime([B], A('getblockheader', A('getbestblockhash'))['time'] + 1)
    link(A, B); link(C, B); settime([C], A('getblockheader', A('getbestblockhash'))['time'] + 1); same(A, B, C)
    assert B('verifychain', 4, 0)


@test('제안자 몫의 끝: 299까지 있고 300부터 없음, 보상은 끊기지 않음')
def _():
    mine(A, 298 - A('getblockcount'), WA, (B, C))
    t, _k = template(A); assert t['height'] == 299 and t['coinbase_required_outputs'][0]['value'] == share(E.next(t))
    def drop(t): t['coinbasevalue'] += t.pop('coinbase_required_outputs')[0]['value']
    settime([A], T0 + 120 * 299)
    assert submit(A, drop) == 'bad-cb-founding'
    mine(A, 1, WA, (B, C))
    t, _k = template(A); assert t['height'] == 300 and 'coinbase_required_outputs' not in t and t['coinbasevalue'] == E.next(t), t['coinbasevalue']
    settime([A, B, C], T0 + 120 * 300)
    assert submit(A) is None
    same(A, B, C)


@test('채굴기: 연결이 끊기면 멈추고, 이어지면 다시 채굴')
def _():
    def height(): return A('getblockcount')
    def tick(): settime([A, B, C], max(T0 + 120 * (height() + 1), int(A('getblockheader', A('getbestblockhash'))['time']) + 1))
    tick(); log = open('/data/miner.log', 'w')
    m = subprocess.Popen([sys.executable, ROOT / 'miner/agent_miner.py', '--address', WA, '--rpcport', str(A.port), '--cookie', str(A.dir / 'labreg/.cookie'), '--cpu', '50', '--interval', '0.5', '--maxload', '100', '--mindisk', '1', '--minmem', '50'], stdout=log, stderr=log)
    try:
        h = height(); until(lambda: tick() or height() >= h + 3, 120, '채굴 시작')
        for x in (A, B):
            x('setnetworkactive', False)
        time.sleep(4); h = height(); t = time.time()
        while time.time() - t < 20:
            tick(); time.sleep(0.5)
        assert height() == h, f'끊긴 뒤에도 {height() - h}블록 채굴'
        for x in (A, B):
            x('setnetworkactive', True)
        link(A, B); link(C, B)
        until(lambda: tick() or height() >= h + 2, 120, '다시 채굴')
        cpu = sum(int(x) for x in open(f'/proc/{m.pid}/stat').read().rsplit(')', 1)[1].split()[11:13]) / os.sysconf('SC_CLK_TCK')
    finally:
        m.terminate(); m.wait(30); log.close()
    same(A, B, C)
    text = open('/data/miner.log').read()
    assert '정지: 연결된 노드가 없음' in text and m.returncode == 0, text[-400:]
    return f'CPU 누적 {cpu:.1f}s'


@test('채굴기: 인사를 마치지 않은 상대는 연결로 세지 않음')
def _():
    import types
    link(A, B, False)
    s = socket.create_connection(('127.0.0.1', A.p2p), 10)
    try:
        until(lambda: A('getconnectioncount') == 1, 15, '빈 연결')
        x = agent_miner.Miner(types.SimpleNamespace(rpchost='127.0.0.1', rpcport=A.port, cookie=A.dir / 'labreg/.cookie', minpeers=1, minmem=0, mindisk=0, memory='light', interval=0.5, maxload=100, maxtemp=85, datadir=None))
        assert x.blocked() == '연결된 노드가 없음', x.blocked()
    finally:
        s.close()
    until(lambda: A('getconnectioncount') == 0, 30, '빈 연결 정리')
    link(A, B); link(C, B); same(A, B, C)
    assert x.blocked() is None, x.blocked()


@test('채굴기 CPU 상한 50%')
def _():
    sys.path.insert(0, str(ROOT / 'miner'))
    import types
    x = types.SimpleNamespace(a=types.SimpleNamespace(threads=1, cpu=50))
    w = Work(b'\1' * 32); c0, t0 = time.process_time(), time.time()
    while time.time() - t0 < 10:
        s, u = time.time(), time.process_time(); w.grind(b'\0' * 80, 0, 0, 5); agent_miner.Miner.wait_cpu(x, time.process_time() - u, time.time() - s)
    use = (time.process_time() - c0) / (time.time() - t0) * 100; w.close()
    assert 40 <= use <= 55, use
    return f'{use:.0f}%'


@test('탐색기 잔액이 지갑·노드와 일치, 되돌림 반영')
def _():
    ex = subprocess.Popen([sys.executable, ROOT / 'explorer/explorer.py', '--rpcport', str(A.port), '--cookie', str(A.dir / 'labreg/.cookie'), '--db', '/data/ex.db', '--port', '29380'])
    get = lambda p: urllib.request.urlopen('http://127.0.0.1:29380' + p, timeout=20).read().decode()
    try:
        until(lambda: json.loads(get('/api/status'))['index_height'] == A('getblockcount'), 60, '색인')
        supply = A('gettxoutsetinfo')['total_amount']
        assert f'{supply:,.8f}' in get('/'), supply
        b = json.loads(get('/api/board')); assert b['ready'] and b['created_sat'] == round(supply * COIN) <= b['issued_sat'] and b['project_sat'] > 0, b
        assert '만들어진 코인' in get('/board')
        assert f'{A("scantxoutset", "start", [f"addr({WA})"])["total_amount"]:,.8f}' in get('/address/' + WA)
        tip = A('getbestblockhash'); A('invalidateblock', tip)
        until(lambda: json.loads(get('/api/status'))['index_height'] == A('getblockcount'), 60, '되돌림 색인')
        assert f'{A("gettxoutsetinfo")["total_amount"]:,.8f}' in get('/')
        A('reconsiderblock', tip); same(A, B, C)
        for bad in ('/block/zz', '/tx/' + '0' * 64, '/address/<script>', '/search?q=%3Cscript%3E'):
            try:
                get(bad); raise AssertionError(bad)
            except urllib.error.HTTPError as e:
                assert e.code == 404 and '<script>' not in e.read().decode(), bad
        return f'발행량 {supply}'
    finally:
        ex.terminate(); ex.wait(10)


@test('탐색기: 색인이 뒤처지면 알리고, 따라잡으면 사라짐')
def _():
    sys.path[:0] = [str(ROOT / 'explorer')]
    import explorer
    rpc = Rpc('127.0.0.1', A.port, A.dir / 'labreg/.cookie')
    idx = explorer.Index(rpc, '/data/lag.db'); idx.sync(); app = explorer.App(rpc, idx); d = idx.open()
    try:
        assert app.notice(d) is None
        with d:
            d.execute('DELETE FROM block WHERE height=(SELECT max(height) FROM block)')
        assert all(x in app.route('/')[1] for x in ('따라잡는 중', '<dd>확인 중</dd>')) and '<dd>확인 중</dd>' in app.route('/address/' + WA)[1]
        idx.error = 'X: 시험'
        assert '갱신하지 못해' in app.route('/')[1]
    finally:
        d.close()


@test('채굴기: 컨테이너 메모리 상한을 넘을 만큼은 잡지 않음')
def _():
    f = pathlib.Path('/data/cg'); f.mkdir(exist_ok=True)
    (f / 'memory.max').write_text(str(330 << 20)); (f / 'memory.current').write_text(str(200 << 20)); (f / 'memory.stat').write_text(f'anon 1\ninactive_file {50 << 20}\n')
    assert agent_miner.cgroup_room(f) == 180
    (f / 'memory.max').write_text('max\n'); assert agent_miner.cgroup_room(f) > 1 << 20
    m = agent_miner.Miner(argparse.Namespace(rpchost='127.0.0.1', rpcport=A.port, cookie=A.dir / 'labreg/.cookie', minpeers=1, minmem=0, mindisk=1, memory='light', interval=0.5, maxload=100, maxtemp=85, datadir=None))
    real = agent_miner.cgroup_room
    try:
        agent_miner.cgroup_room = lambda: 180
        assert '컨테이너 메모리 상한' in m.blocked()
        agent_miner.cgroup_room = lambda: 5000
        assert m.blocked() is None
    finally:
        agent_miner.cgroup_room = real


@test('발행량이 계산식과 일치')
def _():
    h = A('getblockcount'); want = E.height(h)[1]
    got = round(A('gettxoutsetinfo')['total_amount'] * COIN)
    assert got == want, (got, want)
    return f'높이 {h}: {got / COIN}'


for n in (A, B, C):
    n.stop()
out = ROOT / 'results'
(out / 'itest.json').write_text(json.dumps({'time': time.strftime('%F %T'), 'results': results}, ensure_ascii=False, indent=1))
bad = [r for r in results if not r['ok']]
print(f'{len(results) - len(bad)}/{len(results)} 통과')
sys.exit(bool(bad))
