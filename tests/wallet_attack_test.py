#!/usr/bin/env python3
"""독립 검토가 찾아낸 지갑 문제를 그대로 다시 시도한다.  tests/run.sh wallet_attack_test.py"""
import itertools
import random, sqlite3, threading
import labnode
from labnode import *
import pq   # 원본 시험 도구의 경로를 더한다
from test_framework.psbt import PSBT
from test_framework.segwit_addr import CHARSET, convertbits

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, f'(줄 {e.__traceback__.tb_next and e.__traceback__.tb_next.tb_lineno})', flush=True)
    return deco


def refused(f, *words):
    try:
        f()
    except RpcError as e:
        assert all(w in str(e) for w in words), e
        return
    raise AssertionError('거부되지 않음')


A = Node(0, '-mocktime=1797331403', '-keypool=5').start()
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
A('createwallet', 'w'); W = A.wallet('w'); WA = W('getnewaddress'); mine(A, 130, WA)
seed_bytes = lambda text: bytes(convertbits([CHARSET.index(c) for c in text.split('1', 1)[1]][:-6], 5, 8, False))
files = lambda n: A.dir / 'labreg/wallets' / n
trusted = lambda w: w('getbalances')['mine']['trusted']


def new(name, *a):
    A('createwallet', name, *a); return A.wallet(name)


def pay(addr, amount):
    t = W('sendtoaddress', addr, amount); mine(A, 1, WA)
    return {'txid': t, 'vout': next(o['n'] for o in A('getrawtransaction', t, 1)['vout'] if o['scriptPubKey'].get('address') == addr)}


def escrow(*keys):
    d = A('getdescriptorinfo', 'qescrow(%s,5000)' % ','.join(keys))['descriptor']
    return A('utxoupdatepsbt', A('createpsbt', [pay(A('deriveaddresses', d)[0], 1)], {WA: 0.9997}), [d])


buy, sel, arb = (new(n) for n in ('buy', 'sel', 'arb'))


@test('씨앗으로 되살린 뒤에도 멀리 있는 보관 열쇠로 서명하고, 같은 열쇠를 다시 주지 않음')
def _():
    old = [arb('getnewpqkey') for _ in range(300)]; unpaid = [arb('getnewaddress') for _ in range(4)]
    one = sel('walletprocesspsbt', escrow(buy('getnewpqkey'), sel('getnewpqkey'), old[-1], buy('getnewpqkey')))['psbt']
    e = arb('exportpqseed'); assert e['next'] == [4, 0, 300], e['next']
    r = new('r1', False, True); r('importpqseed', e['seed']); t = time.time()
    assert r('walletprocesspsbt', one)['complete']; first = time.time() - t
    assert not {r('getnewpqkey') for _ in range(20)} & set(old)
    r = new('r2', False, True); r('importpqseed', e['seed'], e['timestamp'], e['next'])
    assert r('getnewaddress') not in unpaid and r('getnewpqkey') not in old and all(r('getaddressinfo', a)['ismine'] for a in unpaid)
    assert r('walletprocesspsbt', one)['complete']
    r = new('r3', False, True)
    for bad in ([1, 2], [1, 2, -1], [1, 2, 10 ** 9]): refused(lambda: r('importpqseed', e['seed'], 0, bad), 'next')
    r('importpqseed', e['seed'], 0, [0, 0, 1000]); assert r('exportpqseed')['next'] == [0, 0, 2000]
    return f'처음 찾기 {first:.1f}초'


@test('남이 넣은 쓰레기는 서명을 막지 못함')
def _():
    p = escrow(*(w('getnewpqkey') for w in (buy, sel, arb, buy))); one = arb('walletprocesspsbt', p)['psbt']
    assert sel('walletprocesspsbt', one)['complete']
    leaf, sig = b'\xfc\x04qgtm\x00', b'\xfc\x04qgtm\x01'
    is_ = lambda k, pre: isinstance(k, bytes) and k.startswith(pre)
    flip = lambda b: b[:-1] + bytes([b[-1] ^ 1])
    def edit(text, f):
        x = PSBT.from_base64(text); f(x.i[0].map); return x.to_base64()
    def put(k, v): return lambda m: m.update({k: v})
    def wrong_control_first(m):
        items = list(m.items()); m.clear(); m.update({flip(k): v for k, v in items if is_(k, leaf)}); m.update(dict(items))
    def wrong_script(m): m.update({k: flip(v) for k, v in m.items() if is_(k, leaf)})
    def broken_sigs(m): m.update({k: flip(v) for k, v in m.items() if is_(k, sig)})
    def odd_sigs(m): m.update({k: v + b'\1' for k, v in m.items() if is_(k, sig)})
    def final(m): m[b'\x08'] = b'\x01\x01\x00'
    for f in (put(sig + b'\x11' * 64, b'\0'), put(b'\x14' + b'\x11' * 32 + b'\x22' * 32, b'\0' * 65), wrong_control_first):
        assert sel('walletprocesspsbt', edit(one, f))['complete']
    mine_ = sel('walletprocesspsbt', p)['psbt']
    for f in (wrong_control_first, wrong_script, broken_sigs, odd_sigs, final):
        evil = edit(mine_, f)
        for order in ([evil, mine_, one], [mine_, one, evil], [evil, one, mine_], [mine_, evil, one]):
            assert A('finalizepsbt', A('combinepsbt', order))['complete'], f.__name__
    assert not A('finalizepsbt', A('combinepsbt', [edit(mine_, broken_sigs), one]))['complete']
    # 쓰는 출력이나 서명 방식을 거짓으로 적은 파일이 맨 앞에 와도 남의 서명이 버려지지 않는다
    real = A('decodepsbt', p)['inputs'][0]['witness_utxo']; script = bytes.fromhex(real['scriptPubKey']['hex']); sat = round(real['amount'] * 10**8)
    def utxo(s, a): return put(1, struct.pack('<q', a) + bytes([len(s)]) + s)
    lies = [utxo(bytes.fromhex(W('getaddressinfo', WA)['scriptPubKey']), sat), utxo(script, sat + 5), put(3, struct.pack('<I', 1)), put(3, struct.pack('<I', 2)), put(3, struct.pack('<I', 0x83))]
    for f in lies:
        for order in ([edit(p, f), one, mine_], [one, edit(p, f), mine_], [one, mine_, edit(p, f)], [edit(one, f), mine_], [edit(mine_, f), one]):
            r = A('finalizepsbt', A('combinepsbt', order)); assert r['complete'] and A('testmempoolaccept', [r['hex']])[0]['allowed']
    # 우리 노드가 모르는 출력이면 어느 말이 맞는지 고르지 않고 거절한다
    ghost = PSBT.from_base64(p); ghost.g.map[0] = ghost.g.map[0].replace(bytes.fromhex(A('decodepsbt', p)['tx']['vin'][0]['txid'])[::-1], b'\x77' * 32); ghost = ghost.to_base64()
    refused(lambda: A('combinepsbt', [ghost, edit(ghost, lies[1])]), 'disagree'); A('combinepsbt', [ghost, ghost])
    # 모두가 ALL 로 서명했다면 그대로 쓴다
    every = [w('walletprocesspsbt', p, True, 'ALL')['psbt'] for w in (arb, sel)]; assert A('finalizepsbt', A('combinepsbt', every))['complete']
    # 한 사람만 다른 방식으로 서명해도, 순서가 어떻든, 나머지 둘의 서명은 쓸 수 있다
    p = escrow(*(w('getnewpqkey') for w in (buy, sel, arb, buy))); allow = lambda l: A('testmempoolaccept', [A('finalizepsbt', A('combinepsbt', l))['hex']])[0]['allowed']
    for way, rest in (('ALL', 'DEFAULT'), ('NONE|ANYONECANPAY', 'DEFAULT'), ('DEFAULT', 'ALL'), ('SINGLE', 'ALL')):
        x = buy('walletprocesspsbt', p, True, way)['psbt']; y, z = (w('walletprocesspsbt', p, True, rest)['psbt'] for w in (sel, arb))
        for order in itertools.permutations((x, y, z)): assert allow(order), (way, rest)
        if rest == 'DEFAULT':
            for pair in ([x, y], [y, x]): assert allow([arb('walletprocesspsbt', A('combinepsbt', pair))['psbt']]), way


@test('지갑 파일의 한 비트만 바뀌어도 열리지 않음')
def _():
    n = 0
    for lock in (False, True):
        name = f'rot{lock}'; w = new(name)
        if lock: w('encryptwallet', 'pw')
        A('unloadwallet', name)
        db = sqlite3.connect(files(name) / 'wallet.dat'); rows = [(bytes(k), bytes(v)) for k, v in db.execute('select key, value from main')]
        for kind in ('pqkey', 'pqmeta', 'pqcseed' if lock else 'pqseed'):
            got = [(k, v) for k, v in rows if k[1:1 + len(kind)] == kind.encode()]; assert got, kind
            for k, v in random.sample(got, min(2, len(got))):
                for at in random.sample(range(len(v)), 6):
                    bad = v[:at] + bytes([v[at] ^ 1 << random.randrange(8)]) + v[at + 1:]
                    db.execute('update main set value=? where key=?', (bad, k)); db.commit()
                    refused(lambda: A('loadwallet', name)); n += 1
                db.execute('update main set value=? where key=?', (v, k)); db.commit()
        db.close(); A('loadwallet', name); A('unloadwallet', name)
    return f'{n}가지'


@test('검사값까지 맞춘 잘못된 주소라도 내주기 전에 걸림')
def _():
    from test_framework.key import TaggedHash
    name = 'forged'; w = new(name); A('unloadwallet', name)
    db = sqlite3.connect(files(name) / 'wallet.dat')
    k, v = next((bytes(k), bytes(v)) for k, v in db.execute('select key, value from main') if bytes(k)[1:6] == b'pqkey' and bytes(k)[-8:] == bytes(8))
    meta = next(bytes(v) for k, v in db.execute('select key, value from main') if bytes(k)[1:7] == b'pqmeta')
    body = bytearray(v[:-32]); body[60] ^= 1; slh = meta[12:45]; assert slh[0] == 32
    db.execute('update main set value=? where key=?', (bytes(body) + TaggedHash('qgtm/wallet/record/key', k[6:] + bytes(body) + slh), k)); db.commit(); db.close()
    A('loadwallet', name); refused(lambda: w('getnewaddress'), 'do not belong to the seed'); w('getrawchangeaddress')


@test('밀리초나 미래 시각은 거부, 실패한 가져오기는 흔적이 없음')
def _():
    s = new('src'); e = s('exportpqseed'); pay(s('getnewaddress'), 1); r = new('late', False, True)
    for ts in (e['timestamp'] * 1000, 4102444800): refused(lambda: r('importpqseed', e['seed'], ts), 'future')
    assert r('importpqseed', e['seed'], e['timestamp'])['complete'] and trusted(r) == 1


@test('암호 걸기가 중간에 죽어도 파일에 씨앗이 남지 않음')
def _():
    name = 'half'; w = new(name); seed = seed_bytes(w('exportpqseed')['seed']); left = lambda n, s: sum(p.read_bytes().count(s) for p in files(n).iterdir() if p.is_file())
    assert left(name, seed); w('encryptwallet', 'pw'); assert not left(name, seed); w('getnewaddress'); assert not left(name, seed)
    A('unloadwallet', name)                              # 암호화는 저장됐고 파일 정리는 아직인 상태를 만든다
    db = sqlite3.connect(files(name) / 'wallet.dat'); db.execute('pragma secure_delete=off'); mark = b'plain-seed-left-behind'
    db.execute('insert into main values (?, ?)', (b'\x01x', mark * 400)); db.commit(); db.execute('delete from main where key=?', (b'\x01x',))
    db.execute('insert into main values (?, ?)', (b'\x07rewrite', b'\x01')); db.commit(); db.close(); assert left(name, mark)
    A('loadwallet', name); assert not left(name, mark) and not left(name, b'\x07rewrite')
    hit = {True: 0, False: 0}                            # 실제로 아무 때나 죽인다
    for i in range(14):
        name = f'kill{i}'; w = new(name); seed = seed_bytes(w('exportpqseed')['seed'])
        def go():
            try: w('encryptwallet', 'pw')
            except Exception: pass
        th = threading.Thread(target=go); th.start(); delay = random.uniform(0.0, 0.5); time.sleep(delay); A.stop(kill=True); th.join()
        A.start(f'-mocktime={labnode.T0 + 120 * 2000}'); A('loadwallet', name) if name not in A('listwallets') else None
        enc = 'unlocked_until' in A.wallet(name)('getwalletinfo'); hit[enc] += 1
        assert enc != bool(left(name, seed)), (enc, i, delay)
        if enc: A.wallet(name)('walletpassphrase', 'pw', 60)
        assert seed_bytes(A.wallet(name)('exportpqseed')['seed']) == seed; A('unloadwallet', name)
    return f'죽은 뒤 암호화됨 {hit[True]}, 안 됨 {hit[False]}'


@test('저장 공간이 가득 차도 노드가 죽지 않고, 저장 안 된 주소를 내주지 않음')
def _():
    if 'w' not in A('listwallets'): A('loadwallet', 'w')
    B = Node(1, '-mocktime=1797331403', '-keypool=50', '-walletdir=/small').start(); small = pathlib.Path('/small'); count = []
    B('createwallet', 'empty', False, True)
    for rnd, cmd in enumerate(('getnewaddress', 'getnewpqkey')):
        n = f'w{rnd}'; B('createwallet', n); w = B.wallet(n); got = []
        with open(small / 'fill', 'wb', buffering=0) as f:
            for size in (4096, 1):
                try:
                    while True: f.write(b'x' * size)
                except OSError: pass
        for _ in range(60):
            try: got.append(w(cmd))
            except RpcError: break
        if rnd == 0:
            refused(lambda: B.wallet('empty')('importpqseed', W('exportpqseed')['seed']), 'Nothing was imported')
            assert B.wallet('empty')('getwalletinfo')['keypoolsize'] == 0; refused(lambda: B.wallet('empty')('getnewaddress'))
        refused(lambda: w('keypoolrefill', 400)); assert B.proc.poll() is None, '노드가 죽음'
        (small / 'fill').unlink(); again = [w(cmd) for _ in range(5)]; assert not set(again) & set(got); got += again
        B.stop(kill=True); B.start(); B('loadwallet', n) if n not in B('listwallets') else None
        assert not {w(cmd) for _ in range(60)} & set(got), '같은 것을 두 번 내줌'
        if rnd == 0:
            assert all(w('getaddressinfo', a)['ismine'] for a in got)
            if 'empty' not in B('listwallets'): B('loadwallet', 'empty')
            B.wallet('empty')('importpqseed', W('exportpqseed')['seed']); assert B.wallet('empty')('getaddressinfo', WA)['ismine']; B('unloadwallet', 'empty'); shutil.rmtree(small / 'empty')
        count.append(len(got)); B('unloadwallet', n); shutil.rmtree(small / n)
    B.stop(); return f'내준 수 {count}'


@test('암호화 도중 저장 공간이 떨어져도 노드가 죽지 않고, 다시 하면 된다')
def _():
    B = Node(1, '-mocktime=1797331403', '-keypool=5', '-walletdir=/small').start(); small = pathlib.Path('/small'); out = []
    for free in (0, 4096, 8192, 12288, 16384, 24576, 40960, 81920, 200000):
        n = f'e{free}'; B('createwallet', n); w = B.wallet(n); seed = w('exportpqseed')['seed']
        with open(small / 'fill', 'wb', buffering=0) as f:
            try:
                while True: f.write(b'x' * 4096)
            except OSError: pass
            f.truncate(max(0, f.tell() - free))
        try: w('encryptwallet', 'pw'); ok = True
        except RpcError: ok = False
        assert B.proc.poll() is None, f'노드가 죽음 {free}'; out.append(ok); (small / 'fill').unlink()
        if not ok:
            assert 'unlocked_until' not in w('getwalletinfo') and w('exportpqseed')['seed'] == seed; w('getnewaddress')
            B('unloadwallet', n); B('loadwallet', n); assert 'unlocked_until' not in w('getwalletinfo') and w('exportpqseed')['seed'] == seed
            w('encryptwallet', 'pw')
        for _ in range(2):
            refused(lambda: w('exportpqseed')); w('walletpassphrase', 'pw', 60); assert w('exportpqseed')['seed'] == seed; w('getnewaddress'); w('walletlock'); B('unloadwallet', n); B('loadwallet', n)
        B('unloadwallet', n); shutil.rmtree(small / n)
    assert True in out and False in out, out; B.stop(); return f'성공 여부 {out}'


@test('내보낸 씨앗과 번호는 언제나 다시 들어온다')
def _():
    if 'w' not in A('listwallets'): A('loadwallet', 'w')
    e = W('exportpqseed'); A('createwallet', 'far', False, True); far = A.wallet('far'); top = 10_000_000
    refused(lambda: far('importpqseed', e['seed'], e['timestamp'], [0, 0, top + 1])); far('importpqseed', e['seed'], e['timestamp'], [0, 0, top - 1002])
    far('getnewpqkey'); far('getnewpqkey'); refused(lambda: far('getnewpqkey'), 'No escrow keys'); x = far('exportpqseed'); assert x['next'][2] == top, x['next']
    A('createwallet', 'far2', False, True); far2 = A.wallet('far2'); far2('importpqseed', x['seed'], x['timestamp'], x['next']); assert far2('exportpqseed')['next'][2] == top; refused(lambda: far2('getnewpqkey'), 'No escrow keys')


@test('한 사람이 비상 열쇠까지 써서 서명 수를 늘려도 나머지 둘의 서명은 쓸 수 있음')
def _():
    global A
    names = ('w', 'buy', 'sel', 'arb')
    for n in names: A('loadwallet', n) if n not in A('listwallets') else None      # 앞 시험이 노드를 껐다 켰다
    height = A('getblockcount') + 30
    d = A('getdescriptorinfo', 'qescrow(%s,%d)' % (','.join(w('getnewpqkey') for w in (buy, sel, arb, buy)), height))['descriptor']; coin = pay(A('deriveaddresses', d)[0], 1)
    psbts = [A('utxoupdatepsbt', A('createpsbt', [coin], {WA: 0.9997}), [d]), A('utxoupdatepsbt', A('createpsbt', [{**coin, 'sequence': 0xfffffffd}], {WA: 0.9997}, height), [d])]
    day = [[buy('walletprocesspsbt', p, True, 'ALL', True, False)['psbt'], sel('walletprocesspsbt', p)['psbt'], arb('walletprocesspsbt', p)['psbt']] for p in psbts]
    def again(*opt):
        t = A('getblockheader', A('getbestblockhash'))['time'] + 1; A.stop(); A.start(f'-mocktime={t}', '-keypool=5', *opt)
        for n in names: A('loadwallet', n) if n not in A('listwallets') else None
    again('-pqemergency'); night = [buy('walletprocesspsbt', p, True, 'ALL', True, False)['psbt'] for p in psbts]; again()
    b, s, _ = day[0]
    for x in (b, A('combinepsbt', [b, night[0]])):                     # 높이 잠금이 없는 거래는 환불 열쇠로 쓸 수 없으므로 환불 서명은 세지 않는다
        for pair in ([x, s], [s, x]): assert arb('walletprocesspsbt', A('combinepsbt', pair))['complete']
    mine(A, height + 1 - A('getblockcount'), WA)
    for p, (b, s, a), more in zip(psbts, day, night):
        evil = A('combinepsbt', [b, more])
        for order in itertools.permutations((evil, s, a)):
            r = A('finalizepsbt', A('combinepsbt', order)); assert r['complete'] and A('testmempoolaccept', [r['hex']])[0]['allowed']


A.stop()
print('실패', failed); sys.exit(bool(failed))
