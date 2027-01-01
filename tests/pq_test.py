#!/usr/bin/env python3
"""양자 내성 규칙을 실노드 3개로 확인한다.  LAB_SRC=node LAB_BUILD=build-q tests/run.sh pq_test.py"""
import copy, re
import labnode
from labnode import *
from pq import Address, ask
from founding import founding
from slow_slh import SlowSlh
from test_framework.messages import COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut
from test_framework.script import CScript, OP_0, OP_1, OP_2, OP_2DROP, OP_2DUP, OP_CHECKLOCKTIMEVERIFY, OP_CHECKMLSIG, OP_CHECKMLSIGVERIFY, OP_CHECKSEQUENCEVERIFY, OP_CHECKSLHSIG, OP_CHECKSLHSIGVERIFY, OP_CHECKSIG, OP_CHECKSIGVERIFY, OP_DROP, OP_DUP, OP_IF, OP_ELSE, OP_ENDIF, OP_HASH256, OP_NOT, OP_RETURN, OP_SWAP, OP_TRUE, CScriptOp
from test_framework.segwit_addr import encode_segwit_address
from test_framework.key import compute_xonly_pubkey, sign_schnorr

failed = 0; ONLY = os.environ.get('PQ_ONLY', '').split()   # 시험을 골라 돌릴 때만. 앞 시험이 만든 블록이 필요하므로 '120블록' 은 항상 함께 고른다
def test(name):
    def deco(f):
        global failed
        if ONLY and not any(w in name for w in ONLY):
            return f
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco

A, B, C = (Node(i).start('-mocktime=1797331403', '-disablewallet') for i in range(3))
labnode.A = A; labnode.T0 = T0 = A('getblockheader', A('getblockhash', 0))['time']
link(A, B); link(C, B)
E = Emission(A)
me = Address(b'miner'); ME = me.address()
key = lambda n: hashlib.sha256(n.encode()).digest()
FEE = 20000
WEIGHTS = [int(re.search(p, (ROOT / os.environ['LAB_SRC'] / f).read_text())[1]) for f, p in (   # Schnorr, ML-DSA, SLH-DSA 검사 무게
    ('src/script/script.h', r'PER_SCHNORR_PQ_CHAIN\{(\d+)\}'), ('src/script/pqsig.cpp', r'"ML-DSA-44".*, (\d+)\}'), ('src/script/pqsig.cpp', r'"SLH-DSA-SHA2-128s".*, (\d+)\}'))]


def coin(a, n=[0]):
    """a 에게 준 채굴 보상 중 쓸 수 있는 것 하나."""
    n[0] += 1
    cb = A('getblock', A('getblockhash', n[0]), 2)['tx'][0]
    i = next(i for i, o in enumerate(cb['vout']) if o['scriptPubKey']['hex'] == me.script.hex())
    return COutPoint(int(cb['txid'], 16), i), CTxOut(round(cb['vout'][i]['value'] * COIN), me.script)


def spend(prev, out, to, lock=0, seq=0xfffffffd, value=None):
    tx = CTransaction(); tx.version = 2; tx.nLockTime = lock
    tx.vin = [CTxIn(prev, nSequence=seq)]
    tx.vout = [CTxOut(out.nValue - FEE if value is None else value, to)]
    tx.wit.vtxinwit = [CTxInWitness()]
    return tx


def put(tx, stack, i=0):
    tx = copy.deepcopy(tx); tx.wit.vtxinwit[i].scriptWitness.stack = stack
    return tx


def verdict(tx):
    """(메모리풀 판정, 블록에 직접 넣었을 때 판정). 채굴자가 규칙을 어겨도 블록째 거부되는지 본다."""
    pool = A('testmempoolaccept', [tx.serialize().hex()])[0]
    return None if pool['allowed'] else pool['reject-reason'], block([tx])


def prepared(txs, coinbase=None, change=None):
    """노드의 블록 생성 기능을 거치지 않고 직접 만든 블록."""
    t = A('getblocktemplate', {'rules': ['segwit']})
    t['transactions'] = [{'txid': tx.txid_hex, 'data': tx.serialize().hex()} for tx in txs]
    t['coinbasevalue'] = E.next(t) - sum(o['value'] for o in t.get('coinbase_required_outputs', []))
    t['default_witness_commitment'] = '6a24aa21a9ed' + dsha(agent_miner.merkle([b'\0' * 32] + [bytes.fromhex(tx.wtxid_hex)[::-1] for tx in txs]) + b'\0' * 32).hex()
    if change:
        change(t)
    return solve(*build(t, bytes(coinbase or me.script), os.urandom(8)), bytes.fromhex(t['rx_key']))


def block(txs, coinbase=None, change=None, keep=False):
    """블록 판정. 통과할 블록은 제안 모드로만 확인해 다른 노드에 퍼지지 않게 하고, 거부될 블록은 실제로 제출한다."""
    blk = prepared(txs, coinbase, change)
    if not keep:
        r = A('getblocktemplate', {'mode': 'proposal', 'data': blk, 'rules': ['segwit']})
        if r is None:
            return None
    return A('submitblock', blk)


class Alone:
    """A 를 떼어 놓고 블록을 넣었다 뺀다. 끝나면 다시 잇는다."""
    def __enter__(self): link(A, B, False)
    def __exit__(self, *e): link(A, B); link(C, B); same(A, B, C, sec=180)   # 끊을 때 B 는 C 와도 끊긴다


def confirm(tx):
    assert block([tx], keep=True) is None
    same(A, B, C)


@test('새 식별값과 주소')
def _():
    assert A('getblockhash', 0) == '8bb8abfd2136901a53ad7aeddccf01db13b1023c229b726f5bcb8799923d4e66'
    v = A('validateaddress', ME)
    assert ME.startswith('qlabrt1z') and v['isvalid'] and v['scriptPubKey'] == me.script.hex(), v
    for old in (0xd8, 0xda):
        assert Peer(A, bytes([old, 0xa3, 0xc1, 0xe9])).dropped(15), f'옛 규칙({old:x}) 상대가 끊기지 않음'
    return ME


@test('120블록 채굴, 5% 주소가 50블록마다 바뀜')
def _():
    mine(A, 120, ME, (B, C))
    for h, i in ((1, 0), (50, 0), (51, 1), (100, 1), (101, 2)):
        outs = {o['scriptPubKey']['hex']: round(o['value'] * COIN) for o in A('getblock', A('getblockhash', h), 2)['tx'][0]['vout']}
        assert outs.get(founding(i).script.hex()) == share(E.height(h)[0]), (h, outs)
        assert not any(founding(j).script.hex() in outs for j in range(6) if j != i), h


@test('5%를 지난 구간·다음 구간 주소로 내면 거부')
def _():
    cur = (A('getblockcount')) // 50
    def to(j):
        def f(t): t['coinbase_required_outputs'][0]['script'] = founding(j).script.hex()
        return f
    r = [block([], change=to(cur - 1)), block([], change=to(cur + 1)), block([], change=to(cur))]
    assert r == ['bad-cb-founding', 'bad-cb-founding', None], r


@test('평소 경로(ML-DSA+Schnorr)와 비상 경로(SLH-DSA)로 송금')
def _():
    size = []
    for leaf in ('everyday', 'emergency'):
        p, o = coin(me); to = Address(key(leaf))
        tx = spend(p, o, to.script); tx = put(tx, me.sign(tx, [o], leaf))
        txid = A('sendrawtransaction', tx.serialize().hex()); relayed(txid, C, (A, B, C))
        mine(A, 1, ME, (B, C)); assert C('getrawtransaction', txid, 1)['confirmations'] == 1
        size.append(tx.get_vsize())
    return f'크기 {size} vB'


@test('양자 내성이 아닌 출력은 메모리풀과 블록에서 모두 거부')
def _():
    x = compute_xonly_pubkey(key('x'))[0]
    bad = {'P2WPKH': b'\x00\x14' + b'\1' * 20, 'P2WSH': b'\x00\x20' + b'\1' * 32, 'P2TR': b'\x51\x20' + x, 'P2PKH': b'\x76\xa9\x14' + b'\1' * 20 + b'\x88\xac', 'P2SH': b'\xa9\x14' + b'\1' * 20 + b'\x87',
           'P2PK': b'\x21\x02' + x + b'\xac', 'OP_TRUE': b'\x51', '빈 스크립트': b'', 'P2A': b'\x51\x02\x4e\x73', 'v3': b'\x53\x20' + b'\1' * 32, 'v2 31바이트': b'\x52\x1f' + b'\1' * 31}
    for n, s in bad.items():
        p, o = coin(me); tx = spend(p, o, CScript(s)); tx = put(tx, me.sign(tx, [o]))
        assert verdict(tx) == ('bad-txns-output-not-pq',) * 2, (n, verdict(tx))
        assert block([], coinbase=s or b'\x51') == 'bad-txns-output-not-pq', n
    old, h = encode_segwit_address('qlabrt', 0, b'\1' * 20), A('getblockcount')   # 채굴 명령은 옛 주소를 받지 않는다(이유는 validateaddress 가 말한다)
    for cmd in (('generatetoaddress', 1, old), ('generateblock', old, [])):
        try:
            A(*cmd); raise AssertionError(f'{cmd[0]}: 옛 주소로 채굴됨')
        except RpcError as e:
            assert 'Invalid address' in str(e), e
    assert 'post-quantum' in A('validateaddress', old)['error'] and A('getblockcount') == h
    p, o = coin(me); tx = spend(p, o, CScript([OP_RETURN, b'x']), value=1); tx = put(tx, me.sign(tx, [o]))
    assert verdict(tx)[1] == 'bad-txns-output-not-pq', '값이 있는 OP_RETURN'
    tx = spend(p, o, me.script); tx.vout.append(CTxOut(0, CScript([OP_RETURN, b'memo']))); tx = put(tx, me.sign(tx, [o]))
    assert verdict(tx) == (None, None), verdict(tx)
    return f'{len(bad)}종'


NEED = 'Spend needs a P2MR output and a valid post-quantum signature'
def script_fail(r, why=''):
    assert r[0] and r[1] and r[1].startswith('block-script-verify-flag-failed') and why in r[1] and why in r[0], r


@test('양자 내성 서명이 없는 지출은 블록에서도 거부')
def _():
    ec = key('ec'); x = compute_xonly_pubkey(ec)[0]; ml = ask('key', 'ml', key('m'))
    leaves = {'Schnorr 단독': [OP_2DROP, x, OP_CHECKSIG], '조건 없음': [OP_TRUE], '미배정 명령': [CScriptOp(0xd6)], '빈 ML-DSA': [ml, OP_CHECKMLSIG, OP_NOT],
              '건너뛴 ML-DSA': [OP_0, OP_IF, ml, OP_CHECKMLSIG, OP_ELSE, OP_1, OP_ENDIF]}
    for n, s in leaves.items():
        a = Address(b'', {'leaf': CScript(s)}); p, o = coin(me)
        tx = spend(p, o, a.script); confirm(put(tx, me.sign(tx, [o])))
        o2 = tx.vout[0]; t2 = spend(COutPoint(int(tx.txid_hex, 16), 0), o2, me.script)
        sigs = {'Schnorr 단독': lambda: [sign_schnorr(ec, a.sighash(t2, [o2], 'leaf', 0)), b'\1' * 400, b'\1' * 400], '빈 ML-DSA': lambda: [b'']}.get(n, lambda: [])()
        v = verdict(put(t2, a.witness('leaf', sigs)))
        if n == '미배정 명령':   # 메모리풀은 '나중에 쓸 명령'이라 먼저 거부한다. 블록에서는 서명이 없어 거부돼야 한다
            assert 'OP_SUCCESSx' in v[0]; v = v[1], v[1]
        script_fail(v, NEED)
    return ', '.join(leaves)


@test('변조·다른 열쇠·잘림·종류 바꿔치기·한쪽만 있는 서명 거부')
def _():
    p, o = coin(me); tx = spend(p, o, me.script); ml, ec = me.sigs(tx, [o]); slh, = me.sigs(tx, [o], 'emergency')
    other = Address(b'other'); flip = lambda s, i: s[:i] + bytes([s[i] ^ 1]) + s[i + 1:]
    h = lambda scheme, leaf='everyday': me.sighash(tx, [o], leaf, scheme)
    sign = lambda kind, seed, m: ask('sign', kind, seed, os.urandom(32), m)
    cases = {'ML 1비트': ('everyday', [flip(ml, 1000), ec]), 'ML 끝 1비트': ('everyday', [flip(ml, 2419), ec]), 'EC 1비트': ('everyday', [ml, flip(ec, 5)]), 'SLH 1비트': ('emergency', [flip(slh, 4000)]),
             '다른 ML 열쇠': ('everyday', [sign('ml', other.ml, h(1)), ec]), '다른 SLH 열쇠': ('emergency', [sign('slh', other.slh, h(2, 'emergency'))]),
             'ML 잘림': ('everyday', [ml[:-1], ec]), 'SLH 잘림': ('emergency', [slh[:-1]]), 'ML 늘림': ('everyday', [ml + b'\1\1', ec]),
             'Schnorr 용 해시': ('everyday', [sign('ml', me.ml, h(0)), ec]), 'SLH 용 해시': ('everyday', [sign('ml', me.ml, h(2)), ec]),
             'ML 없음': ('everyday', [b'', ec]), 'EC 없음': ('everyday', [ml, b'']), '자리 바꿈': ('everyday', [ec, ml]), '비상에 ML': ('emergency', [ml])}
    for n, (leaf, sigs) in cases.items():
        try:
            script_fail(verdict(put(tx, me.witness(leaf, sigs))))
        except AssertionError as e:
            raise AssertionError(f'{n}: {e}')
    w = me.witness('everyday', [ml, ec]); w[-1] = flip(w[-1], 7)
    script_fail(verdict(put(tx, w)), 'Witness program')
    changed = copy.deepcopy(tx); changed.vout[0].nValue -= 1  # 서명 뒤에 금액을 바꿈
    script_fail(verdict(put(changed, me.witness('everyday', [ml, ec]))))
    assert verdict(put(tx, me.witness('everyday', [ml, ec]))) == (None, None)
    return f'{len(cases) + 2}종 거부, 원본은 통과'


def lock_up(leaf):
    a = Address(b'', {'leaf': CScript(leaf)}); p, o = coin(me)
    tx = spend(p, o, a.script); confirm(put(tx, me.sign(tx, [o])))
    return a, COutPoint(int(tx.txid_hex, 16), 0), tx.vout[0]


@test('시간잠금: 이르면 거부, 지나면 통과')
def _():
    s = key('lock'); pk = ask('key', 'ml', s)
    sig = lambda a, t, o: [ask('sign', 'ml', s, os.urandom(32), a.sighash(t, [o], 'leaf', 1))]
    h = A('getblockcount') + 2   # 잠그는 거래가 한 블록을 쓴다
    a, p, o = lock_up([h, OP_CHECKLOCKTIMEVERIFY, OP_DROP, pk, OP_CHECKMLSIG])
    early = spend(p, o, me.script, lock=h - 1); script_fail(verdict(put(early, a.witness('leaf', sig(a, early, o)))), 'Locktime')
    ok = spend(p, o, me.script, lock=h); ok = put(ok, a.witness('leaf', sig(a, ok, o)))
    assert verdict(ok)[1] == 'bad-txns-nonfinal'
    mine(A, 1, ME, (B, C)); assert verdict(ok) == (None, None), verdict(ok)
    a, p, o = lock_up([5, OP_CHECKSEQUENCEVERIFY, OP_DROP, pk, OP_CHECKMLSIG])
    mine(A, 3, ME, (B, C))   # 4블록 잠금은 풀리고 5블록 잠금은 아직인 높이
    early = spend(p, o, me.script, seq=4); script_fail(verdict(put(early, a.witness('leaf', sig(a, early, o)))), 'Locktime')
    ok = spend(p, o, me.script, seq=5); ok = put(ok, a.witness('leaf', sig(a, ok, o)))
    assert verdict(ok)[1] == 'bad-txns-nonfinal', verdict(ok)
    mine(A, 1, ME, (B, C)); assert verdict(ok) == (None, None), verdict(ok)


@test('큰 원소 복제 금지, 크기 상한')
def _():
    s = key('big'); pk = ask('key', 'ml', s)
    a, p, o = lock_up([OP_DROP, pk, OP_CHECKMLSIG]); tx = spend(p, o, me.script)
    sig = ask('sign', 'ml', s, os.urandom(32), a.sighash(tx, [o], 'leaf', 1))
    assert verdict(put(tx, a.witness('leaf', [sig, b'\1' * 8000]))) == (None, None)
    script_fail(verdict(put(tx, a.witness('leaf', [sig, b'\1' * 8001]))), 'Push value size')
    a, p, o = lock_up([OP_DUP, OP_DROP, pk, OP_CHECKMLSIG]); tx = spend(p, o, me.script)
    script_fail(verdict(put(tx, a.witness('leaf', [ask('sign', 'ml', s, os.urandom(32), a.sighash(tx, [o], 'leaf', 1))]))), 'duplicated')


@test('12블록 되돌림: 송금이 되돌아가고 다시 확정')
def _():
    link(B, A, False); link(B, C)
    p, o = coin(me); tx = spend(p, o, Address(b'r1').script); tx = put(tx, me.sign(tx, [o]))
    txid = A('sendrawtransaction', tx.serialize().hex()); mine(A, 12, ME); old = A('getbestblockhash')
    mine(B, 14, Address(b'fork').address(), (C,)); same(B, C)
    settime([A], B('getblockheader', B('getbestblockhash'))['time']); link(A, B); same(A, B, C)
    assert A('getblockheader', old)['confirmations'] == -1 and txid in A('getrawmempool')
    mine(A, 1, ME, (B, C)); assert C('getrawtransaction', txid, 1)['confirmations'] == 1


def many(leaf, n):
    """같은 잎 주소로 나가는 출력 n개를 만들고, 그것을 모두 쓰는 거래를 돌려준다. sign(입력마다 증인을 만드는 함수)로 완성."""
    a = Address(b'', {'leaf': CScript(leaf)}); p, o = coin(me); each = (o.nValue - FEE) // n
    tx = spend(p, o, a.script); tx.vout = [CTxOut(each, a.script) for _ in range(n)]; tx.vout[0].nValue += o.nValue - FEE - each * n
    confirm(put(tx, me.sign(tx, [o]))); h = int(tx.txid_hex, 16)
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(h, i), nSequence=0xfffffffd) for i in range(n)]
    t.vout = [CTxOut(o.nValue - 2 * FEE, me.script)]; t.wit.vtxinwit = [CTxInWitness() for _ in range(n)]
    def fill(stack):
        for i in range(n):
            t.wit.vtxinwit[i].scriptWitness.stack = a.witness('leaf', stack(i, lambda scheme: a.sighash(t, tx.vout, 'leaf', scheme, 0, i)))
        return t
    return fill


@test('블록 무게 상한: 정확히 400만은 통과, 1 넘으면 거부')
def _():
    s = key('fat'); pk = ask('key', 'ml', s); n, each = 3, 167   # 명령 201개 상한 때문에 입력 셋으로 나눈다
    fill = many([OP_DROP] * each + [pk, OP_CHECKMLSIG], n)
    sig = lambda h: ask('sign', 'ml', s, os.urandom(32), h(1))
    def fat(extra):   # 원소 길이를 늘려 무게를 정확히 맞춘다. 253 바이트가 넘으면 길이 표시가 3 바이트
        sizes = [8000] * (n * each - 4) + [300] * 4
        for k in range(-4, 0):
            add = min(extra, 7700); sizes[k] += add; extra -= add
        assert extra == 0
        return fill(lambda i, h: [sig(h)] + [b'\1' * z for z in sizes[i * each:(i + 1) * each]])
    with Alone():
        r = block([fat(0)], keep=True); assert r is None, r
        h = A('getbestblockhash'); w = A('getblock', h)['weight']; A('invalidateblock', h)
    room = 4_000_000 - w; assert 0 < room <= 30800, room
    assert block([fat(room + 1)]) == 'bad-blk-weight'
    assert block([fat(room)], keep=True) is None; same(A, B, C)
    w = A('getblock', A('getbestblockhash'))['weight']; assert w == 4_000_000, w
    return f'무게 {w}'


@test('최악 블록 검증 시간(실노드, 검증 스레드 1개, 목표 1초)')
def _():
    s = key('slow'); pk, slh = ask('key', 'ml', s), s + s[:16]; ec = key('slow-ec'); x = compute_xonly_pubkey(ec)[0]; big = b'\1' * 520
    ml = lambda h: ask('sign', 'ml', s, os.urandom(32), h(1))
    cases = {   # 이름: (잎, 입력 수, 증인)
        'ML-DSA': ([pk, OP_CHECKMLSIGVERIFY] * 195 + [pk, OP_CHECKMLSIG], 5, lambda i, h: [ml(h)] * 196),
        'SLH-DSA': ([ask('key', 'slh', slh), OP_CHECKSLHSIGVERIFY] * 165 + [OP_1], 3, lambda i, h: [ask('sign', 'slh', slh, os.urandom(32), h(2))] * 165),
        'Schnorr': ([x] + [OP_2DUP, OP_CHECKSIGVERIFY] * ((3900 - WEIGHTS[1]) // WEIGHTS[0]) + [OP_2DROP, pk, OP_CHECKMLSIG], 950, lambda i, h: [ml(h), sign_schnorr(ec, h(0))]),
        '해시': ([OP_DUP, OP_HASH256, OP_DROP] * 66 + [OP_DROP, pk, OP_CHECKMLSIG], 840, lambda i, h: [ml(h), big]),
    }
    # 한 입력에 허용되는 것을 다 섞은 경우. 무게가 허용하는 만큼 Schnorr, 남는 명령은 전부 해시(명령 2.5개에 해시 1번)
    def mix(pq, pk_op, n_ec):
        hashes = (201 - 2 * n_ec - 4) // 5
        return [OP_2DUP, OP_HASH256, OP_SWAP, OP_HASH256, OP_2DROP] * hashes + [OP_2DROP, x] + [OP_2DUP, OP_CHECKSIGVERIFY] * n_ec + [OP_2DROP, pq, pk_op]
    W_EC, W_ML, W_SLH = WEIGHTS; hard = SlowSlh(slh); slow = lambda h: hard.sign(h(2), 1024)[0]   # 2^24번 고르면 블록 전체가 약 6% 더 느려진다
    assert hard.pk == ask('key', 'slh', slh)
    cases['ML 섞음'] = (mix(pk, OP_CHECKMLSIG, (4950 - W_ML) // W_EC), 750, lambda i, h: [ml(h), sign_schnorr(ec, h(0)), big, big])
    cases['SLH 섞음'] = (mix(hard.pk, OP_CHECKSLHSIG, (9150 - W_SLH) // W_EC), 415, lambda i, h: [slow(h), sign_schnorr(ec, h(0)), big, big])
    cases['느린 SLH'] = ([hard.pk, OP_CHECKSLHSIG], 480, lambda i, h: [slow(h)])
    def cpu():      # 노드가 쓴 CPU 시간. 경과 시간은 서버의 다른 일에 흔들린다
        f = open(f'/proc/{A.proc.pid}/stat').read().rsplit(')', 1)[1].split(); return (int(f[11]) + int(f[12])) / os.sysconf('SC_CLK_TCK')
    out, worst = [], 0
    txs = {name: lambda leaf=leaf, n=n, stack=stack: many(leaf, n)(stack) for name, (leaf, n, stack) in cases.items()}
    def outputs():     # 아주 작은 출력으로 채움: 출력마다 같은 거래가 있었는지 장부를 찾는다
        p, o = coin(me); tx = spend(p, o, CScript([OP_RETURN]), value=0); tx.vout = tx.vout * 98000
        return put(tx, me.sign(tx, [o]))
    txs['작은 출력 9.8만 개'] = outputs
    for name, make in txs.items():
        tx = make(); mark = A('getblockcount'); runs, wall = [], 9
        with Alone():
            for _ in range(3):      # 블록 검증 결과는 서명 캐시에 저장되지 않으므로 매번 실제로 검증한다
                blk = prepared([tx]); c0, t1 = cpu(), time.time(); r = A('submitblock', blk); wall = min(wall, time.time() - t1); runs.append(cpu() - c0)
                assert r is None, (name, r); h = A('getbestblockhash'); w = A('getblock', h)['weight']; A('invalidateblock', h)
        assert A('getblockcount') == mark and w > 3_300_000, (name, w)
        best = min(runs); assert runs[0] < best * 1.5 + 0.1, (name, '뒤 회차만 빠르면 캐시를 탄 것', runs)
        worst = max(worst, best * 4e6 / w); out.append(f'{name} {w / 1e6:.2f}M {best:.2f}s({wall:.2f})')
    out.append(f'꽉 찬 블록 환산 최악 {worst:.2f}s')
    assert worst <= 1.0, out
    return ', '.join(out)


@test('300블록을 넘김: 5% 몫이 299에서 끝나고 주소는 구간마다 바뀜')
def _():
    mine(A, 302 - A('getblockcount'), ME, (B, C))
    roots = {founding(j).script.hex(): j for j in range(48)}
    for h in range(1, 303):
        outs = A('getblock', A('getblockhash', h), 2)['tx'][0]['vout']
        paid = [(roots[o['scriptPubKey']['hex']], round(o['value'] * COIN)) for o in outs if o['scriptPubKey']['hex'] in roots]
        assert paid == ([((h - 1) // 50, share(E.height(h)[0]))] if h < 300 else []), (h, paid)
    assert 'coinbase_required_outputs' not in A('getblocktemplate', {'rules': ['segwit']})
    return '1~302 블록 전수 확인'


@test('총량이 독립 계산과 일치')
def _():
    h = A('getblockcount'); s = A('gettxoutsetinfo')

    want = E.height(h)[1]
    assert s['height'] == h and round(s['total_amount'] * COIN) <= want
    lost = want - round(s['total_amount'] * COIN)  # 직접 만든 블록은 수수료를 받지 않으므로 그만큼 사라진다
    assert lost % FEE == 0 and lost <= FEE * 40, lost
    assert B('verifychain', 4, 0)
    return f'높이 {h}, 받지 않은 수수료 {lost}'


for n in (A, B, C):
    n.stop()
print('실패', failed); sys.exit(1 if failed else 0)
