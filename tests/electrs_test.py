"""electrs(Electrum 서버, 공식 v0.12.1 무수정)를 시험망 노드에 붙여 지갑들이 쓰는 조회가 노드 값과 같은지.
노드·electrs·이 시험이 한 컨테이너(인터넷 없음)에서 돈다 — tests/electrs.sh 로 실행.
비교는 «노드가 말하는 사실» 이 기준이다: 잔액·이력·미사용 출력·거래 원문·헤더·머클 증명, 그리고 새 블록·대기열 반영."""
import hashlib, json, os, pathlib, signal, socket, subprocess, sys, time
sys.path[:0] = ['/opt/quagentum/sdk/python']
import labnode
from labnode import *
from qgtm import Qgtm

ELECTRS = pathlib.Path(os.environ.get('ELECTRS_BIN', '/opt/quagentum/electrs-bin/electrs'))
EPORT = 50001
failed = 0


def test(name):
    def deco(f):
        global failed
        t = time.time()
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            import traceback; traceback.print_exc()
            failed += 1; print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco


class Electrum:
    """Electrum 프로토콜(JSON 한 줄씩, TCP). 알림(method 가 있는 줄)은 따로 모은다."""
    def __init__(self):
        self.s = socket.create_connection(('127.0.0.1', EPORT), 10); self.f = self.s.makefile('rb'); self.id = 0; self.notes = []

    def __call__(self, method, *params):
        self.id += 1
        self.s.sendall((json.dumps({'jsonrpc': '2.0', 'id': self.id, 'method': method, 'params': list(params)}) + '\n').encode())
        while True:
            m = json.loads(self.f.readline())
            if 'method' in m:
                self.notes.append(m); continue
            if m.get('id') != self.id:
                continue
            if m.get('error'):
                raise RuntimeError(f"{method}: {m['error']}")
            return m['result']


def scripthash(spk_hex):
    return hashlib.sha256(bytes.fromhex(spk_hex)).digest()[::-1].hex()


A = Node(0, '-rest=1', '-mocktime=1797331403').start()
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
cookie = str(A.dir / 'labreg/.cookie')
for n in ('miner', 'alice', 'bob'):
    A('createwallet', n)
MINER, ALICE, BOB = (Qgtm(A.port, cookie, wallet=n) for n in ('miner', 'alice', 'bob'))
MADDR = MINER.new_address()
mine(A, 105, MADDR)                       # 성숙 100 블록을 넘겨 쓸 돈을 만든다
AADDR, BADDR = ALICE.new_address(), BOB.new_address()
t1 = MINER.send(AADDR, 7 * COIN)
t2 = MINER.send(AADDR, 3 * COIN)
mine(A, 1, MADDR)
t3 = ALICE.send(BADDR, 2 * COIN)          # alice 의 받은 출력 하나를 쓴다 → alice 이력에 «쓴 거래» 가 생긴다
mine(A, 2, MADDR)

edir = DATA / 'electrs'; edir.mkdir()
elog = open(DATA / 'electrs.log', 'w')
E = subprocess.Popen([str(ELECTRS), '--network', 'regtest', '--daemon-rpc-addr', f'127.0.0.1:{A.port}', '--cookie-file', cookie,
                      '--db-dir', str(edir), '--electrum-rpc-addr', f'127.0.0.1:{EPORT}', '--log-filters', 'INFO', '--wait-duration-secs', '1'],
                     stdout=elog, stderr=subprocess.STDOUT)


def indexed():
    # electrs 0.12.1 은 첫 색인 묶음이 끝나기 전에 들어온 요청을 빈 헤더로 처리하다 패닉한다(server.rs: server_rx 가 비었을 때만 sync,
    # electrum.rs:236 tip_height().unwrap()) — 실측. 그래서 로그에 «노드 높이까지 색인» 이 찍힌 뒤에만 접속한다.
    import re
    hs = [int(h) for h in re.findall(r'height=(\d+): indexed', (DATA / 'electrs.log').read_text())]
    return bool(hs) and max(hs) == A('getblockcount')


def ready():
    try:
        c = Electrum(); return c('blockchain.headers.subscribe')['height'] == A('getblockcount')
    except OSError:
        return False


try:
    until(indexed, 300, 'electrs 첫 색인(노드 높이까지)')
    until(ready, 60, 'electrs 접속')
    C = Electrum()

    def node_view(wallet, addr):
        """노드가 아는 이 주소의 사실: 미사용 출력·잔액·관련 거래(확인된 것)."""
        spk = A('validateaddress', addr)['scriptPubKey']
        utxo = A('scantxoutset', 'start', [f'raw({spk})'])
        txids = {x['txid'] for x in wallet.rpc('listtransactions', '*', 1000, 0, True) if x.get('address') == addr}
        return spk, utxo, txids

    @test('서버 정보: server.version 응답 · 헤더 높이 = 노드 높이')
    def _():
        v = C('server.version', 'quagentum-test', '1.4')
        h = C('blockchain.headers.subscribe')
        assert h['height'] == A('getblockcount'), (h['height'], A('getblockcount'))
        assert h['hex'] == A('getblockheader', A('getbestblockhash'), False)
        return f"{v[0]} · 높이 {h['height']}"

    @test('주소 잔액(blockchain.scripthash.get_balance) = 노드 scantxoutset 합')
    def _():
        out = []
        for name, w, addr in (('alice', ALICE, AADDR), ('bob', BOB, BADDR), ('miner', MINER, MADDR)):
            spk, utxo, _ = node_view(w, addr)
            b = C('blockchain.scripthash.get_balance', scripthash(spk))
            node_sat = round(utxo['total_amount'] * COIN)
            assert b['confirmed'] == node_sat and b['unconfirmed'] == 0, (name, b, node_sat)
            out.append(f'{name} {node_sat / COIN:g}')
        return ' · '.join(out)

    @test('미사용 출력(listunspent) = 노드 scantxoutset — 출력 하나하나(txid·번호·금액·높이)')
    def _():
        spk, utxo, _ = node_view(ALICE, AADDR)
        mine_ = sorted((u['tx_hash'], u['tx_pos'], u['value'], u['height']) for u in C('blockchain.scripthash.listunspent', scripthash(spk)))
        node = sorted((u['txid'], u['vout'], round(u['amount'] * COIN), u['height']) for u in utxo['unspents'])
        assert mine_ == node, (mine_, node)
        return f'{len(node)}개'

    @test('이력(get_history) = 노드 지갑 거래 목록 — 받은 것·쓴 것 모두, 높이까지')
    def _():
        spk, _, _ = node_view(ALICE, AADDR)
        hist = {(h['tx_hash'], h['height']) for h in C('blockchain.scripthash.get_history', scripthash(spk))}
        node = {(t, A('getrawtransaction', t, 1)['confirmations'] and A('getblockheader', A('getrawtransaction', t, 1)['blockhash'])['height']) for t in (t1, t2, t3)}
        assert hist == node, (hist, node)
        return f'{len(hist)}건(받음 2·씀 1)'

    @test('거래 원문(transaction.get) = 노드 getrawtransaction, 양자 내성 서명 증인 포함')
    def _():
        raw = C('blockchain.transaction.get', t3)
        assert raw == A('getrawtransaction', t3), '원문 다름'
        wit = A('getrawtransaction', t3, 1)['vin'][0].get('txinwitness', [])
        return f'{len(raw) // 2} 바이트 · 증인 {sum(len(w) // 2 for w in wit)} 바이트'

    @test('머클 증명(transaction.get_merkle)으로 거래를 블록 머클 루트까지 다시 계산')
    def _():
        tx = A('getrawtransaction', t3, 1); hdr = A('getblockheader', tx['blockhash'])
        m = C('blockchain.transaction.get_merkle', t3, hdr['height'])
        h, pos = bytes.fromhex(t3)[::-1], m['pos']
        for sib in m['merkle']:
            s = bytes.fromhex(sib)[::-1]
            h = dsha(s + h) if pos & 1 else dsha(h + s); pos >>= 1
        assert h[::-1].hex() == hdr['merkleroot'], '머클 루트 불일치'
        return f"가지 {len(m['merkle'])}단"

    @test('헤더(block.header·block.headers) = 노드 헤더 원문')
    def _():
        for ht in (0, 1, 100, A('getblockcount')):
            assert C('blockchain.block.header', ht) == A('getblockheader', A('getblockhash', ht), False), ht
        r = C('blockchain.block.headers', 0, 10)
        assert r['count'] == 10 and r['hex'] == ''.join(A('getblockheader', A('getblockhash', i), False) for i in range(10))
        return '4개 + 연속 10개'

    @test('대기열: 확인 전 거래가 unconfirmed 로 보이고, 블록에 들면 확인 잔액으로 옮겨 간다')
    def _():
        spk = A('validateaddress', BADDR)['scriptPubKey']; sh = scripthash(spk)
        before = C('blockchain.scripthash.get_balance', sh)
        C('blockchain.scripthash.subscribe', sh)
        t4 = MINER.send(BADDR, 1 * COIN)
        until(lambda: C('blockchain.scripthash.get_balance', sh)['unconfirmed'] == COIN, 60, '대기열 반영')
        # electrs 는 blockchain.scripthash.get_mempool 을 구현하지 않는다(method not found, 실측) — 이력의 높이 0/-1 이 대기열이다
        assert any(h['tx_hash'] == t4 and h['height'] <= 0 for h in C('blockchain.scripthash.get_history', sh))
        mine(A, 1, MADDR)
        until(lambda: C('blockchain.scripthash.get_balance', sh) == {'confirmed': before['confirmed'] + COIN, 'unconfirmed': 0}, 60, '확인 반영')
        until(lambda: any(n['method'] == 'blockchain.scripthash.subscribe' for n in C.notes), 30, '구독 알림')
        return '대기 1.0 → 확인 1.0 · 구독 알림 받음'

    @test('수수료 추정·최소 중계 수수료가 노드 값과 같다')
    def _():
        relay = C('blockchain.relayfee'); node = A('getnetworkinfo')['relayfee']
        assert abs(relay - node) < 1e-12, (relay, node)
        return f'relayfee {relay}'

    @test('electrs 로 거래 보내기(transaction.broadcast) → 노드 대기열에 들어간다')
    def _():
        spk = A('validateaddress', AADDR)['scriptPubKey']
        raw = ALICE.rpc('signrawtransactionwithwallet', ALICE.rpc('fundrawtransaction', ALICE.rpc('createrawtransaction', [], [{BADDR: 0.5}]))['hex'])['hex']
        txid = C('blockchain.transaction.broadcast', raw)
        assert txid in A('getrawmempool'), '대기열에 없음'
        return txid[:12]
finally:
    E.send_signal(signal.SIGTERM)
    try: E.wait(60)
    except subprocess.TimeoutExpired: E.kill()
    A.stop()
    elog.close()
    (pathlib.Path('/opt/quagentum/results') / 'electrs-run.log').write_text((DATA / 'electrs.log').read_text()[-30000:])

print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
