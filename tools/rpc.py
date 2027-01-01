"""노드 JSON-RPC 클라이언트(쿠키 인증, 표준 라이브러리만)."""
import base64, http.client, json, pathlib


class RpcError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code  # 노드가 준 오류 번호. 통신 문제면 None


class Rpc:
    def __init__(self, host, port, cookie, parse_float=float):
        # 인증값이 암호화 없이 나가므로 같은 서버 안의 노드에만 붙는다.
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('노드 주소는 같은 서버(127.0.0.1)만 쓸 수 있습니다')
        self.parse_float = parse_float
        self.host, self.port, self.cookie, self.path = host, port, cookie, '/'

    def __call__(self, method, *params, timeout=60):
        auth = base64.b64encode(pathlib.Path(self.cookie).read_bytes().strip()).decode()
        c = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            c.request('POST', self.path, json.dumps({'id': 1, 'method': method, 'params': params}),
                      {'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json'})
            res = c.getresponse()
            body = res.read()
        finally:
            c.close()
        try:
            r = json.loads(body, parse_float=self.parse_float)
        except ValueError:
            raise RpcError(f'노드 응답 오류: HTTP {res.status}') from None
        if r.get('id') != 1:
            raise RpcError('요청과 맞지 않는 응답')
        if r.get('error'):
            raise RpcError(r['error'].get('message', str(r['error'])), r['error'].get('code'))
        return r['result']
