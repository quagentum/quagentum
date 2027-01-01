#!/usr/bin/env python3
"""오프라인 서명 시험 — 열쇠는 망에 한 번도 붙지 않은 노드의 지갑에만 있고, 망에 붙은 노드는 감시 전용 지갑으로
거래를 만들고(PSBT) 보낸다. 2-of-3 은 qescrow(구매자·판매자·중재자 + 기한 환불) 형태로 wallet_test 가 이미 시험한다.
실행: tests/run.sh offline_sign_test.py"""
import labnode
from labnode import *

failed = 0
def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco

ON = Node(0).start('-mocktime=1797331403')
OFF = Node(1).start('-mocktime=1797331403', '-connect=0', '-networkactive=0')   # 망에 한 번도 안 붙는 서명 노드
labnode.A = ON; labnode.T0 = ON('getblockheader', ON('getblockhash', 0))['time']
ON('createwallet', 'hot'); HOT = ON.wallet('hot')
OFF('createwallet', 'cold'); COLD = OFF.wallet('cold')
mine(ON, 110, HOT('getnewaddress'))
S = {}

@test('서명 노드는 정말 망 밖(연결 0, 망 꺼짐)')
def _():
    i = OFF('getnetworkinfo'); assert OFF('getconnectioncount') == 0 and not i['networkactive'], i

@test('차가운 지갑의 공개 설명(descriptor)만 들고 온라인 쪽에 감시 전용 지갑을 만든다 — 비밀키는 안 옮김')
def _():
    addr = COLD('getnewaddress'); info = COLD('getaddressinfo', addr)
    desc = info['desc']; assert desc.startswith('qmr(') and 'prv' not in desc, desc
    ON('createwallet', 'watch', True, True)      # 비밀키 없음, 빈 지갑
    W = ON.wallet('watch')
    r = W('importdescriptors', [{'desc': desc, 'timestamp': 'now', 'label': 'cold'}]); assert r[0]['success'], r
    assert W('getwalletinfo')['private_keys_enabled'] is False      # 이 지갑에는 비밀키가 들어갈 수 없다
    a = W('getaddressinfo', addr); assert a['ismine'] and a['solvable'], a   # 설명 지갑은 감시 전용도 ismine 으로 보인다
    S.update(addr=addr, desc=desc, W=W)
    return desc[:40] + '…'

@test('입금은 감시 전용 지갑이 본다')
def _():
    txid = HOT('sendtoaddress', S['addr'], 5); mine(ON, 1, HOT('getnewaddress'))
    W = S['W']; assert W('getbalances')['mine']['trusted'] == 5, W('getbalances')
    S['in'] = txid

@test('감시 전용 지갑은 거래를 만들 수는 있어도 서명은 못 한다')
def _():
    W = S['W']; to = HOT('getnewaddress')
    f = W('walletcreatefundedpsbt', [], {to: 2}, 0, {'changeAddress': S['addr']})
    p = W('walletprocesspsbt', f['psbt']); assert not p['complete']
    S['psbt'] = f['psbt']; S['to'] = to

@test('차가운 지갑이 망 없이 서명 → 완성, 온라인 쪽이 마무리해 보냄 → 블록에 들어감')
def _():
    signed = COLD('walletprocesspsbt', S['psbt']); assert signed['complete'], '서명 미완성'
    fin = ON('finalizepsbt', signed['psbt']); assert fin['complete']
    txid = ON('sendrawtransaction', fin['hex']); mine(ON, 1, HOT('getnewaddress'))
    assert HOT('gettransaction', txid)['confirmations'] == 1
    assert OFF('getconnectioncount') == 0          # 서명하는 동안에도 연결 0
    return f'{ON("getrawtransaction", txid, 1)["vsize"]} vB'

@test('서명된 PSBT 를 바꾸면(받는 금액 변경) 노드가 거부')
def _():
    W = S['W']
    f = W('walletcreatefundedpsbt', [], {S['to']: 1}, 0, {'changeAddress': S['addr']})
    signed = COLD('walletprocesspsbt', f['psbt'])['psbt']
    d = ON('decodepsbt', signed)
    tx = d['tx']; outs = {o['scriptPubKey']['address']: o['value'] for o in tx['vout']}
    # 같은 입력으로 받는 쪽 금액을 키운 거래를 새로 만들고, 서명만 옮겨 붙인다
    bigger = {S['to']: round(outs[S['to']] + 0.5, 8), S['addr']: round(outs[S['addr']] - 0.5, 8)}
    raw = ON('createpsbt', [{'txid': i['txid'], 'vout': i['vout']} for i in tx['vin']], bigger)
    joined = None
    try:
        joined = ON('combinepsbt', [raw, signed])
    except Exception:
        pass                                        # 다른 거래라 합치기부터 거부 = 통과
    if joined:
        fin = ON('finalizepsbt', joined)
        assert not fin['complete'], '바뀐 거래가 완성됨'

for n in (ON, OFF):
    n.stop()
print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
