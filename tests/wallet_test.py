#!/usr/bin/env python3
"""양자 내성 지갑을 실노드 3개로 확인한다.  LAB_SRC=node LAB_BUILD=build-q tests/run.sh wallet_test.py"""
import base64, sqlite3
import labnode
from labnode import *
from pq import ask, branch, leaf_hash
from test_framework.key import TaggedHash, compute_xonly_pubkey
from test_framework.script import CScript, OP_CHECKMLSIG, OP_CHECKSIGVERIFY, OP_CHECKSLHSIG, OP_DROP
from test_framework.segwit_addr import CHARSET, convertbits, encode_segwit_address

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, f'(줄 {e.__traceback__.tb_next and e.__traceback__.tb_next.tb_lineno})', flush=True)
        return f
    return deco


def refused(f, *words):
    try:
        f()
    except RpcError as e:
        assert all(w in str(e) for w in words), e
        return str(e)
    raise AssertionError('거부되지 않음')


OPT = ('-mocktime=1797331403', '-keypool=20')
A, B, C = (Node(i, *OPT).start() for i in range(3))
labnode.A = A; labnode.T0 = T0 = A('getblockheader', A('getblockhash', 0))['time']
link(A, B); link(C, B)
for n in (A, B, C):
    n('createwallet', 'w')
WA = A('getnewaddress')
sat = lambda x: round(x * COIN)
total = lambda n: sat(n('getbalances')['mine']['trusted'])


def restart(n, *opt):
    t = n('getblockheader', n('getbestblockhash'))['time'] + 1   # 옛 시각으로 켜면 «미래 블록» 으로 보고 거부한다
    n.stop(); n.start(f'-mocktime={t}', *opt)


def confirm(n=1):
    mine(A, n, WA, (B, C)); same(A, B, C)


def everywhere(txid):
    relayed(txid, A, (A, B, C)); relayed(txid, B, (A, B, C)); relayed(txid, C, (A, B, C))


def witness(n, txid, i=0):
    return [bytes.fromhex(x) for x in n('getrawtransaction', txid, 1)['vin'][i]['txinwitness']]


seed_bytes = lambda text: bytes(convertbits([CHARSET.index(c) for c in text.split('1', 1)[1]][:-6], 5, 8, False))


# 노드 코드와 따로, 문서의 유도 방법대로 다시 계산한다.
step = lambda label, secret: TaggedHash('qgtm/wallet/' + label, secret)
slh_seed = lambda node: step('slh-dsa-128s/0', node) + step('slh-dsa-128s/1', node)[:16]
def derive(seed, chain, index):
    node = step('node', seed + struct.pack('>II', chain, index))
    ec, ml = compute_xonly_pubkey(step('schnorr', node))[0], ask('key', 'ml', step('ml-dsa-44', node))
    slh = ask('key', 'slh', slh_seed(node if chain == 2 else step('shared', seed)))
    if chain == 2:
        return (ec + ml + slh).hex()
    day, night = CScript([ec, OP_CHECKSIGVERIFY, ml, OP_CHECKMLSIG]), CScript([step('nonce', node), OP_DROP, slh, OP_CHECKSLHSIG])
    return encode_segwit_address('qlabrt', 2, branch(leaf_hash(day), leaf_hash(night)))


@test('체인을 고르지 않으면 시작하지 않음')
def _():
    d = DATA / 'none'; d.mkdir()
    for more in ([], ['-chain=regtest']):
        r = subprocess.run([BIN / 'bitcoind', f'-datadir={d}', '-listen=0', '-connect=0', *more], capture_output=True, text=True, timeout=30)
        assert r.returncode and 'No post-quantum chain selected' in r.stderr, r.stderr[-300:]


@test('주소는 양자 내성 한 종류뿐')
def _():
    assert WA.startswith('qlabrt1z'), WA
    for kind in ('legacy', 'p2sh-segwit', 'bech32'):
        refused(lambda: A('getnewaddress', '', kind))
    for v in (0, 1, 3):
        other = encode_segwit_address('qlabrt', v, b'\1' * 32)
        r = A('validateaddress', other); assert not r['isvalid'] and 'post-quantum' in r['error'], r
        refused(lambda: A('sendtoaddress', other, 1), 'Invalid', 'address')
    i = A('getaddressinfo', WA); assert i['ismine'] and i['solvable'] and i['desc'].startswith('qmr('), i
    assert A('deriveaddresses', i['desc']) == [WA] and A('getaddressinfo', A('getrawchangeaddress'))['ismine']


@test('주소를 노드와 따로 계산해도 같음')
def _():
    seed = seed_bytes(A('exportpqseed')['seed']); assert len(seed) == 32
    n = [A('getnewaddress') for _ in range(3)]
    assert [WA, *n] == [derive(seed, 0, i) for i in range(4)], '받는 주소'
    assert A('getrawchangeaddress') == derive(seed, 1, 1), '거스름돈 주소'
    assert [A('getnewpqkey') for _ in range(2)] == [derive(seed, 2, i) for i in range(2)], '거래 보관 열쇠'


@test('채굴 보상 받고 보내기, 거스름돈, 수수료')
def _():
    confirm(130)
    before = total(A); assert before > 100 * COIN
    to = B('getnewaddress'); txid = A('sendtoaddress', to, 25)
    everywhere(txid)
    tx = A('getrawtransaction', txid, 1)
    assert all(o['scriptPubKey']['hex'].startswith('5220') for o in tx['vout']) and len(tx['vin']) >= 3
    w = witness(A, txid); assert [len(x) for x in w[:2]] == [2420, 64] and len(w) == 4, [len(x) for x in w]
    e = A('getmempoolentry', txid); rate = sat(e['fees']['base']) / e['vsize']
    assert 9.9 <= rate <= 10.2, f'수수료율 {rate}'   # -fallbackfee=0.0001 = 10 sat/vB
    confirm()
    assert total(B) == 25 * COIN and B('gettransaction', txid)['confirmations'] == 1
    assert len({o['scriptPubKey']['hex'] for o in tx['vout']}) == 2
    return f'입력 {len(tx["vin"])}개 {e["vsize"]} vB, {rate:.2f} sat/vB'


@test('거래소가 쓰는 표준 명령')
def _():
    x, y = B('getnewaddress', '고객1'), B('getnewaddress', '고객2')
    tip = A('getbestblockhash')
    txid = A('sendmany', '', {x: 1.5, y: 2.25}); everywhere(txid); confirm()
    got = {t['address']: t['amount'] for t in B('listsinceblock', tip)['transactions']}
    assert got == {x: 1.5, y: 2.25}, got
    assert B('getreceivedbyaddress', x) == 1.5 and B('getaddressesbylabel', '고객2') == {y: {'purpose': 'receive'}}
    assert {t['txid'] for t in B('listtransactions', '*', 5)} >= {txid}
    u = B('listunspent', 1, 9999, [x])[0]; assert u['spendable'] and u['solvable'] and u['safe'] and u['desc'].startswith('qmr(')
    raw = B('createrawtransaction', [{'txid': txid, 'vout': u['vout']}], {A('getnewaddress'): 1.4999})
    s = B('signrawtransactionwithwallet', raw); assert s['complete'], s.get('errors')
    assert B('testmempoolaccept', [s['hex']])[0]['allowed']
    wi = B('getwalletinfo'); assert wi['descriptors'] and wi['keypoolsize'] == 20, wi
    refused(lambda: B('signmessage', x, 'hi'))
    refused(lambda: B('createwalletdescriptor', 'bech32m'))
    ld = B('listdescriptors'); assert ld['descriptors'] == [] and 'exportpqseed' in ld['warnings'][0], ld; assert B('gethdkeys') == []


@test('수수료 올려 다시 보내기')
def _():
    txid = A('sendtoaddress', B('getnewaddress'), 3)
    r = A('bumpfee', txid, {'fee_rate': 30}); assert not r['errors'] and r['fee'] > r['origfee'], r
    e = A('getmempoolentry', r['txid']); rate = sat(e['fees']['base']) / e['vsize']; assert 29.8 <= rate <= 30.5, rate
    assert txid not in A('getrawmempool')
    everywhere(r['txid']); confirm(); assert A('gettransaction', r['txid'])['confirmations'] == 1


@test('암호 걸기: 잠기면 못 쓰고, 씨앗은 그대로')
def _():
    seed, bal = B('exportpqseed')['seed'], total(B)
    B('encryptwallet', 'secret words'); files = [p for p in (B.dir / 'labreg/wallets/w').iterdir()]
    assert total(B) == bal
    refused(lambda: B('sendtoaddress', WA, 1), 'passphrase')
    refused(lambda: B('exportpqseed'), 'passphrase'); refused(lambda: B('getnewpqkey'), 'passphrase')
    refused(lambda: B('walletpassphrase', 'wrong', 10), 'incorrect')
    f = B('walletcreatefundedpsbt', [], {WA: 1}); p = B('decodepsbt', f['psbt'])   # 잠긴 채로 준비와 크기 계산은 된다
    assert p['inputs'][0].get('p2mr_leaves') and 'pq_signatures' not in p['inputs'][0], p['inputs'][0].keys()
    for _ in range(20): B('getnewaddress')
    refused(lambda: B('getnewaddress'), 'keypoolrefill')
    B('walletpassphrase', 'secret words', 1000); assert B('exportpqseed')['seed'] == seed
    B('getnewaddress'); s = B('walletprocesspsbt', f['psbt']); assert s['complete']
    everywhere(B('sendrawtransaction', s['hex'])); confirm()
    B('walletpassphrasechange', 'secret words', 'other words'); B('walletlock')
    refused(lambda: B('walletpassphrase', 'secret words', 10)); B('walletpassphrase', 'other words', 10 ** 7)
    raw = b''.join(p.read_bytes() for p in files if p.is_file())
    assert seed_bytes(seed) not in raw, '암호화 뒤에도 파일에 씨앗이 남음'


@test('껐다 켜도 그대로, 백업 파일로 복구')
def _():
    bal, addr = total(B), B('getnewaddress')
    B('backupwallet', str(B.dir / 'copy.dat')); restart(B); link(A, B); link(C, B); same(A, B, C)
    if 'w' not in B('listwallets'): B('loadwallet', 'w')
    assert total(B) == bal and B('getaddressinfo', addr)['ismine'] and B('getnewaddress') != addr
    B('unloadwallet', 'w'); B('restorewallet', 'again', str(B.dir / 'copy.dat'))
    assert total(B) == bal and B('getaddressinfo', addr)['ismine']
    B('unloadwallet', 'again'); B('loadwallet', 'w'); B('walletpassphrase', 'other words', 10 ** 7)


@test('씨앗만으로 다른 노드에서 복구해 전부 쓰기')
def _():
    e = B('exportpqseed'); far = [B('getnewaddress') for _ in range(45)][-1]   # 주소를 미리 만드는 개수(20)보다 멀리
    everywhere(A('sendtoaddress', far, 2)); confirm()
    C('createwallet', 'r', False, True); r = C.wallet('r')
    refused(lambda: r('importpqseed', e['seed'][:-1] + ('q' if e['seed'][-1] != 'q' else 'p')), 'Not a valid seed')
    refused(lambda: C.wallet('w')('importpqseed', e['seed']), 'already has keys')
    n = 0
    assert r('importpqseed', e['seed'])['complete']
    # 사이에 아무것도 받지 않은 주소가 20개 넘게 이어지면 비트코인 지갑처럼 더 만들어 다시 찾는다.
    while sat(r('getbalances')['mine']['trusted']) != total(B) and n < 5:
        n += 1; r('keypoolrefill', 20 * (n + 1) + 40); r('rescanblockchain')
    assert sat(r('getbalances')['mine']['trusted']) == total(B), (r('getbalances'), B('getbalances'))
    got = r('sendall', [WA]); assert got['complete']; everywhere(got['txid']); confirm()
    assert total(B) == 0 and r('getbalances')['mine']['trusted'] == 0
    C('unloadwallet', 'r')
    return f'추가 탐색 {n}번'


@test('비상 열쇠로 쓰기 (ML-DSA 없이)')
def _():
    everywhere(A('sendtoaddress', B('getnewaddress'), 7)); confirm()
    restart(B, '-pqemergency'); link(A, B); link(C, B)
    if 'w' not in B('listwallets'): B('loadwallet', 'w')
    B('walletpassphrase', 'other words', 10 ** 7)
    txid = B('sendtoaddress', WA, 2); w = witness(B, txid); assert [len(x) for x in w] == [7856, 68, 33], [len(x) for x in w]
    e = B('getmempoolentry', txid); rate = sat(e['fees']['base']) / e['vsize']; assert 9.9 <= rate <= 10.2, rate
    everywhere(txid); confirm(); assert A('gettransaction', txid)['confirmations'] == 1
    restart(B); link(A, B); link(C, B); same(A, B, C)
    if 'w' not in B('listwallets'): B('loadwallet', 'w')
    B('walletpassphrase', 'other words', 10 ** 7)
    return f'{e["vsize"]} vB'


def escrow(height):
    keys = [n('getnewpqkey') for n in (A, B, C, A)]   # 구매자 판매자 중재자 환불
    desc = A('getdescriptorinfo', 'qescrow(%s,%d)' % (','.join(keys), height))['descriptor']
    addr = A('deriveaddresses', desc)[0]
    txid = A('sendtoaddress', addr, 1); everywhere(txid); confirm()
    vout = next(o['n'] for o in A('getrawtransaction', txid, 1)['vout'] if o['scriptPubKey'].get('address') == addr)
    return desc, addr, {'txid': txid, 'vout': vout}


def payout(n, desc, coin, to, fee, **k):
    raw = n('createpsbt', [coin], {to: round(1 - fee, 8)}, k.get('lock', 0))
    return n('utxoupdatepsbt', raw, [desc])


@test('셋 중 둘이 서명하는 거래 보관')
def _():
    sizes = []
    for pair in ((A, B), (A, C), (B, C)):
        desc, addr, coin = escrow(5000)
        assert not any(n('getaddressinfo', addr)['ismine'] for n in (A, B, C))
        p = payout(A, desc, coin, B('getnewaddress'), 0.0003)
        one = pair[0]('walletprocesspsbt', p); assert not one['complete']
        assert not A('finalizepsbt', one['psbt'])['complete']
        two = pair[1]('walletprocesspsbt', one['psbt']); assert two['complete'], pair
        # 따로 서명해 합쳐도 같다
        both = A('combinepsbt', [pair[0]('walletprocesspsbt', p)['psbt'], pair[1]('walletprocesspsbt', p, True, 'DEFAULT', True, False)['psbt']])
        assert A('finalizepsbt', both)['complete']
        txid = A('sendrawtransaction', two['hex']); sizes.append(A('getmempoolentry', txid)['vsize']); everywhere(txid); confirm()
    return f'{sizes} vB'


@test('거래 보관: 기한 전에는 환불 불가, 지나면 구매자 혼자')
def _():
    h = A('getblockcount') + 6; desc, addr, coin = escrow(h)
    early = payout(A, desc, coin, WA, 0.0003); assert not A('walletprocesspsbt', early)['complete']
    late = payout(A, desc, coin, WA, 0.0003, lock=h); assert not B('walletprocesspsbt', late)['complete']
    s = A('walletprocesspsbt', late); assert s['complete'], '환불 서명'
    assert A('testmempoolaccept', [s['hex']])[0]['reject-reason'] == 'non-final'
    confirm(h - A('getblockcount')); txid = A('sendrawtransaction', s['hex']); everywhere(txid); confirm()
    return f'{len(s["hex"]) // 2} 바이트'


@test('거래 보관: 잘못된 서명이 섞여도 완성 가능, 잠금 해제 조건을 속이면 거부')
def _():
    desc, addr, coin = escrow(5000); p = payout(A, desc, coin, WA, 0.0003)
    one = B('walletprocesspsbt', p)['psbt']
    raw = base64.b64decode(one); sigs = [bytes.fromhex(x['sig']) for x in A('decodepsbt', one)['inputs'][0]['pq_signatures'] if len(x['sig']) == 2 * 2420]
    assert len(sigs) == 2 and all(raw.count(x) == 1 for x in sigs)            # 구매자와, 중재자와 함께 쓸 잎 하나씩
    for x in sigs: raw = raw.replace(x, x[:-1] + bytes([x[-1] ^ 1]))
    bad = base64.b64encode(raw).decode()
    assert not A('walletprocesspsbt', bad)['complete']                        # 판매자 서명이 깨졌다
    assert A('walletprocesspsbt', C('walletprocesspsbt', bad)['psbt'])['complete']   # 중재자와 함께 완성
    keys = desc[8:].split('#')[0][:-1].split(',')
    for text in (f'qescrow({keys[0]},{keys[0]},{keys[2]},{keys[3]},10)', f'qescrow({",".join(keys[:4])},0)', f'qescrow({",".join(keys[:4])},010)', f'qescrow({",".join(keys[:3])},10)',
                 f'qescrow({keys[0][:-2]},{",".join(keys[1:4])},10)', f'wsh(qmr({keys[0]},{"00" * 32}))', f'qmr({keys[0]},00)', f'qmr({keys[0]},{"00" * 32}'):
        refused(lambda: A('getdescriptorinfo', text))
    everywhere(A('sendrawtransaction', A('walletprocesspsbt', one)['hex'])); confirm()


@test('거래 보관을 비상 열쇠로 풀기')
def _():
    desc, addr, coin = escrow(5000); p = payout(A, desc, coin, WA, 0.0006)
    sizes = []
    for n in (A, B):
        restart(n, '-pqemergency')
        if 'w' not in n('listwallets'): n('loadwallet', 'w')
    B('walletpassphrase', 'other words', 10 ** 7); link(A, B); link(C, B); same(A, B, C)
    t = time.time(); one = A('walletprocesspsbt', p); assert not one['complete']; took = time.time() - t
    two = B('walletprocesspsbt', one['psbt']); assert two['complete']
    txid = A('sendrawtransaction', two['hex']); w = witness(A, txid); assert [len(x) for x in w] == [7856, 7856, 68, 97], [len(x) for x in w]
    e = A('getmempoolentry', txid)['vsize']; everywhere(txid); confirm()
    for n in (A, B):
        restart(n)
        if 'w' not in n('listwallets'): n('loadwallet', 'w')
    B('walletpassphrase', 'other words', 10 ** 7); link(A, B); link(C, B); same(A, B, C)
    return f'{e} vB, 서명 {took:.1f}초'


@test('씨앗으로 복구한 지갑도 거래 보관에 서명')
def _():
    desc, addr, coin = escrow(5000); p = payout(A, desc, coin, WA, 0.0003)
    e = A('exportpqseed'); C('createwallet', 'r2', False, True); r = C.wallet('r2'); r('importpqseed', e['seed'])
    one = r('walletprocesspsbt', p)['psbt']; s = C.wallet('w')('walletprocesspsbt', one); assert s['complete']
    everywhere(C('sendrawtransaction', s['hex'])); confirm(); C('unloadwallet', 'r2')


@test('보기 전용 지갑: 거래 보관 주소 지켜보기')
def _():
    desc, addr, coin = escrow(5000)
    C('createwallet', 'watch', True); w = C.wallet('watch')
    r = w('importdescriptors', [{'desc': desc, 'timestamp': 0}]); assert r[0]['success'], r
    assert w('getbalances')['mine']['trusted'] == 1 and w('getaddressinfo', addr)['solvable']
    old = w('getdescriptorinfo', 'wpkh(02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5)')['descriptor']
    r = w('importdescriptors', [{'desc': old, 'timestamp': 'now'}]); assert not r[0]['success'] and 'post-quantum' in r[0]['error']['message'], r
    f = w('walletcreatefundedpsbt', [], {WA: 1}, 0, {'subtractFeeFromOutputs': [0]})   # 보기 전용으로 만든 것을 열쇠 주인들이 서명
    s = B('walletprocesspsbt', A('walletprocesspsbt', f['psbt'])['psbt']); assert s['complete']
    vs = A('decoderawtransaction', s['hex'])['vsize']; rate = sat(f['fee']) / vs; assert 9.9 <= rate <= 10.5, rate
    C('unloadwallet', 'watch')


@test('손상된 지갑 파일은 열리지 않음')
def _():
    d = C.dir / 'labreg/wallets'; C('createwallet', 'x'); C('unloadwallet', 'x')
    db = sqlite3.connect(d / 'x/wallet.dat'); rows = db.execute('select key, value from main').fetchall()
    keys = [k for k, _ in rows if bytes(k)[1:6] == b'pqkey']; assert len(keys) == 40, len(keys)
    seed = next(k for k, _ in rows if bytes(k)[1:7] == b'pqseed')
    for sql, arg in (('delete from main where key=?', (keys[3],)), ('delete from main where key=?', (seed,)), ('update main set value=? where key=?', (b'\x20' + b'\7' * 32, seed))):
        db.execute('begin'); old = db.execute('select value from main where key=?', (arg[-1],)).fetchone()[0]
        db.execute(sql, arg); db.commit()
        refused(lambda: C('loadwallet', 'x'))
        db.execute('insert or replace into main values (?, ?)', (arg[-1], old)); db.commit()
    C('loadwallet', 'x'); C('unloadwallet', 'x')


for n in (A, B, C):
    n.stop()
print('실패', failed); sys.exit(bool(failed))
