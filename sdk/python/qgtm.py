"""Quagentum(QGTM) 개발자 SDK — 파이썬. 표준 라이브러리만 쓴다.

같은 서버의 노드에 쿠키 인증으로 붙어 주소 만들기·주소 검사·송금·입금 확인을 한다.
금액은 언제나 정수 사토시(1 QGTM = 100,000,000)다. 소수(float)를 받지도 돌려주지도 않는다.

    from qgtm import Qgtm
    q = Qgtm(port=29332, cookie='/data/lab/.cookie', wallet='main')
    addr = q.new_address()
    q.is_valid_address(addr)                  # True
    txid = q.send(addr, 150_000_000)          # 1.5 QGTM
    q.confirmations(txid)                     # 0 … 블록마다 1씩
    for d in q.deposits(min_conf=6): ...      # 확인된 입금만
"""
import base64, http.client, json, pathlib
from decimal import Decimal

SAT = 100_000_000


class QgtmError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def to_coin(sat):
    """정수 사토시 → 노드에 보낼 금액 문자열(소수 8자리). 음수·소수·불(bool)은 거부한다."""
    if isinstance(sat, bool) or not isinstance(sat, int) or sat <= 0:
        raise ValueError('금액은 양의 정수 사토시여야 한다')
    return f'{sat // SAT}.{sat % SAT:08d}'


def to_sat(coin):
    d = Decimal(str(coin)) * SAT
    if d != d.to_integral_value():
        raise ValueError(f'사토시보다 작은 금액: {coin}')
    return int(d)


class Qgtm:
    def __init__(self, port, cookie, wallet='', host='127.0.0.1', timeout=60):
        # 인증값이 암호화 없이 나가므로 같은 서버의 노드에만 붙는다
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('노드 주소는 같은 서버(127.0.0.1)만 쓸 수 있다')
        self.host, self.port, self.cookie, self.timeout = host, port, cookie, timeout
        self.path = f'/wallet/{wallet}' if wallet else '/'

    def rpc(self, method, *params, wallet=True):
        auth = base64.b64encode(pathlib.Path(self.cookie).read_bytes().strip()).decode()
        c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            c.request('POST', self.path if wallet else '/', json.dumps({'id': 1, 'method': method, 'params': params}),
                      {'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json'})
            res = c.getresponse(); body = res.read()
        finally:
            c.close()
        try:
            r = json.loads(body, parse_float=Decimal)
        except ValueError:
            raise QgtmError(f'노드 응답을 읽을 수 없음: HTTP {res.status}') from None
        if r.get('error'):
            raise QgtmError(r['error'].get('message', ''), r['error'].get('code'))
        if r.get('id') != 1 or 'result' not in r:
            raise QgtmError('요청과 맞지 않는 응답')
        return r['result']

    # ── 주소 ──
    def new_address(self, label=''):
        return self.rpc('getnewaddress', label)

    def is_valid_address(self, addr):
        """이 노드의 체인 주소인지. 다른 체인(시험망↔본망) 주소는 False."""
        if not isinstance(addr, str) or not addr or len(addr) > 200:
            return False
        return bool(self.rpc('validateaddress', addr, wallet=False).get('isvalid'))

    # ── 송금 ──
    def send(self, addr, amount_sat, fee_rate_sat_vb=None, comment=''):
        """주소로 amount_sat 를 보낸다 → txid. 주소가 틀리면 보내기 전에 거부한다."""
        if not self.is_valid_address(addr):
            raise ValueError('이 체인의 주소가 아니다')
        args = [addr, to_coin(amount_sat), comment, '', False, True]
        if fee_rate_sat_vb is not None:
            if not (isinstance(fee_rate_sat_vb, int) and 1 <= fee_rate_sat_vb <= 1000):
                raise ValueError('수수료율은 1~1000 sat/vB 정수')
            args += [None, 'unset', None, fee_rate_sat_vb]
        return self.rpc('sendtoaddress', *args)

    def fee_estimate(self, blocks=6):
        """blocks 안에 들어가는 수수료율(sat/vB). 노드가 아직 모르면 None — 짐작해서 채우지 않는다."""
        r = self.rpc('estimatesmartfee', blocks, wallet=False)
        return None if 'feerate' not in r else int((r['feerate'] * SAT / 1000).to_integral_value('ROUND_CEILING'))

    # ── 입금 확인 ──
    def confirmations(self, txid):
        """우리 지갑 거래의 확인 수. 되돌림으로 빠진 거래는 음수가 될 수 있다(그건 «입금 없음» 이다).
        지갑이 아직 모르는 거래는 None — 받는 지갑은 대기열 거래를 조금 늦게 안다. 0(«보였지만 블록 전») 과 다르다."""
        try:
            return int(self.rpc('gettransaction', txid)['confirmations'])
        except QgtmError as e:
            if e.code == -5:
                return None
            raise

    def deposits(self, min_conf=1, since_block=None):
        """받은 입금 목록 [{txid, vout, address, amount_sat, confirmations}] (min_conf 이상만).
        since_block 을 주면 그 블록 뒤 것만 — 거래소는 마지막으로 본 블록을 저장해 두고 넘긴다.
        되돌림을 놓치지 않도록 min_conf 깊이만큼 되돌아가 다시 읽는다(Bitcoin Core listsinceblock 의 target_confirmations)."""
        args = [since_block or '', max(1, min_conf), False, True]
        r = self.rpc('listsinceblock', *args)
        out = []
        for t in r['transactions']:
            if t['category'] != 'receive' or t['confirmations'] < min_conf:
                continue
            out.append({'txid': t['txid'], 'vout': t['vout'], 'address': t['address'],
                        'amount_sat': to_sat(t['amount']), 'confirmations': int(t['confirmations'])})
        return out, r['lastblock']

    def balance_sat(self, min_conf=1):
        return to_sat(self.rpc('getbalances')['mine']['trusted']) if min_conf <= 1 else to_sat(self.rpc('getbalance', '*', min_conf))
