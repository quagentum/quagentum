#!/usr/bin/env python3
"""가벼운 블록 탐색기. 노드 RPC 와 SQLite 주소 색인만 쓴다(읽기 전용, 표준 라이브러리만).

체인이 되돌려지면 색인도 같은 지점까지 되돌린 뒤 다시 따라간다.
"""
import argparse, base64, hashlib, html, json, pathlib, re, sqlite3, sys, threading, time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent.parent / 'tools')]
from rpc import Rpc, RpcError

COIN = 10 ** 8
SCHEMA = 2
WINDOW = 720  # 집중도와 평균 간격을 보는 최근 블록 수(약 하루)
E = lambda x: html.escape(str(x), quote=True)
units = lambda v: int((Decimal(str(v)) * COIN).to_integral_value())   # float 를 그대로 곱하면 사토시가 잘려 모자란다 — 문자열을 거쳐 Decimal 로
amt = lambda n: f'{n // COIN:,}.{n % COIN:08d}' if n >= 0 else '-' + amt(-n)
when = lambda t: time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t)) + ' UTC'


def miner_name(coinbase):
    """채굴자가 스스로 적은 이름(«/이름/», 맨 끝). 증명이 아니라 주장이다. 없으면 None."""
    m = re.search(rb'/([A-Za-z0-9][A-Za-z0-9 ._-]{0,23})/\Z', bytes.fromhex(coinbase))
    return m and m[1].decode()


class Index:
    def __init__(self, rpc, path, founding=()):
        self.rpc, self.path, self.lock, self.error, self.founding = rpc, path, threading.Lock(), None, set(founding)
        d = self.open()
        # 칸이 다른 옛 색인을 이어 쓰면 숫자가 틀린다. 지우는 일은 운영자가 정한다(자동으로 지우지 않는다)
        if d.execute("SELECT count(*) c FROM sqlite_master WHERE name='block'").fetchone()['c'] and d.execute('PRAGMA user_version').fetchone()[0] != SCHEMA:
            d.close()
            raise SystemExit(f'옛 형식의 색인입니다: {path}. 이 파일과 -wal, -shm 을 옮기거나 지운 뒤 다시 켜면 처음부터 다시 만듭니다')
        d.execute(f'PRAGMA user_version={SCHEMA}')
        d.executescript('''PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS block(height INTEGER PRIMARY KEY, hash TEXT UNIQUE, time INT, txs INT, size INT, issued INT, made INT, project INT, miner TEXT);
        CREATE TABLE IF NOT EXISTS coin(txid TEXT, n INT, addr TEXT, value INT, height INT, spent_txid TEXT, spent_height INT, PRIMARY KEY(txid, n));
        CREATE INDEX IF NOT EXISTS coin_addr ON coin(addr);
        CREATE INDEX IF NOT EXISTS coin_height ON coin(height);
        CREATE INDEX IF NOT EXISTS coin_spent ON coin(spent_height);''')
        d.close()

    def open(self):
        d = sqlite3.connect(self.path, timeout=30)
        d.row_factory = sqlite3.Row
        return d

    def sync(self):
        d = self.open()
        try:
            tip = self.rpc('getblockcount')
            row = d.execute('SELECT max(height) h FROM block').fetchone()
            h = -1 if row['h'] is None else row['h']
            while h >= 0 and (h > tip or self.rpc('getblockhash', h) != d.execute('SELECT hash FROM block WHERE height=?', (h,)).fetchone()['hash']):
                with d:
                    d.execute('DELETE FROM coin WHERE height=?', (h,))
                    d.execute('UPDATE coin SET spent_txid=NULL, spent_height=NULL WHERE spent_height=?', (h,))
                    d.execute('DELETE FROM block WHERE height=?', (h,))
                h -= 1
            while h < tip:
                h += 1
                b = self.rpc('getblock', self.rpc('getblockhash', h), 2)
                with d:
                    for t in b['tx']:
                        for i in t['vin']:
                            if 'txid' in i:
                                d.execute('UPDATE coin SET spent_txid=?, spent_height=? WHERE txid=? AND n=?', (t['txid'], h, i['txid'], i['vout']))
                        for o in t['vout']:
                            if o['value']:
                                s = o['scriptPubKey']
                                d.execute('INSERT INTO coin VALUES(?,?,?,?,?,NULL,NULL)', (t['txid'], o['n'], s.get('address', s['hex']), units(o['value']), h))
                    # issued = 여기까지 허용된 발행 합계(노드가 계산), made = 이 블록이 실제로 만든 코인(보상 출력 − 수수료)
                    pay = b['tx'][0]['vout']
                    made = sum(units(o['value']) for o in pay) - sum(units(t['fee']) for t in b['tx'][1:])
                    project = sum(units(o['value']) for o in pay if o['scriptPubKey']['hex'] in self.founding)
                    d.execute('INSERT INTO block VALUES(?,?,?,?,?,?,?,?,?)', (h, b['hash'], b['time'], len(b['tx']), b['size'], units(b.get('chainissued', 0)), made, project, miner_name(b['tx'][0]['vin'][0]['coinbase'])))
        finally:
            d.close()

    def run(self):
        while True:
            try:
                self.sync()
                self.error = None
            except Exception as e:  # 노드가 꺼져도 화면은 떠 있고, 이유를 보여준다
                self.error = f'{type(e).__name__}: {e}'
                print('index:', self.error, flush=True)
            time.sleep(3)


CSS = '''*{box-sizing:border-box}:root{color-scheme:light dark;--bg:#f7f8f6;--fg:#17211b;--dim:#4d5a52;--line:#ccd4ce;--card:#fff;--link:#0a5f43}
@media(prefers-color-scheme:dark){:root{--bg:#101512;--fg:#e8eeea;--dim:#a9b6ae;--line:#344039;--card:#18201b;--link:#7fd9b3}}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,"Noto Sans KR",sans-serif}main,header{max-width:1000px;margin:auto;padding:16px}
header{display:flex;gap:16px;flex-wrap:wrap;align-items:center;justify-content:space-between}header a.home{font-weight:700;font-size:20px;color:var(--fg);text-decoration:none}
a{color:var(--link)}h1{font-size:24px;margin:8px 0 16px;overflow-wrap:anywhere}h2{font-size:18px;margin:28px 0 8px}form{display:flex;gap:8px;flex:1;max-width:560px}
input{flex:1;min-width:0;font:inherit;padding:8px 12px;border:1px solid var(--dim);border-radius:6px;background:var(--card);color:var(--fg)}button{font:inherit;padding:8px 16px;border:0;border-radius:6px;background:var(--link);color:var(--bg);min-height:44px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 20px;margin:0}dt{color:var(--dim)}dd{margin:0;overflow-wrap:anywhere}.wrap{overflow-x:auto}table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:8px 12px 8px 0;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--dim);font-weight:600;white-space:nowrap}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.mono{font-family:ui-monospace,monospace;font-size:14px;overflow-wrap:anywhere}.note{color:var(--dim)}.bad{border-left:4px solid #c0392b;padding:8px 12px;background:var(--card)}
@media(max-width:600px){dl{grid-template-columns:1fr;gap:0}dd{margin-bottom:10px}}'''

CSS_HASH = 'sha256-' + base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()  # 이 스타일만 허용


def page(title, body, notice=None):
    warn = f'<p class="bad" role="alert">{E(notice)}</p>' if notice else ''
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{E(title)} · 시험망 탐색기</title><style>{CSS}</style></head><body>
<header><a class="home" href="/">시험망 탐색기</a><form action="/search"><input name="q" aria-label="검색" placeholder="블록 높이, 해시, 거래, 주소"><button>찾기</button></form></header>
<main>{warn}{body}<p class="note">비공개 시험망입니다. 여기의 코인은 가치가 없고 언제든 초기화됩니다.</p></main></body></html>'''


class App:
    def __init__(self, rpc, index, supply=100_000_000 * COIN, nodes=None, fresh=2 * 3600):
        self.rpc, self.index, self.supply, self.nodes, self.fresh = rpc, index, supply, nodes, fresh

    def network(self):
        """망 전체 노드 수(tools/node_count.py 가 쓴 파일). 없거나 오래됐으면 숫자를 내지 않는다."""
        if not self.nodes:
            return {'reachable': None, 'reason': '노드 수 집계를 켜지 않았습니다'}
        try:
            f = pathlib.Path(self.nodes); st = f.stat()
            if st.st_size > 4_000_000:
                raise ValueError('너무 큼')
            key = (st.st_mtime_ns, st.st_size)                  # 파일이 바뀔 때만 다시 읽는다(요청마다 읽지 않게)
            if getattr(self, '_nkey', None) != key:
                self._ncache, self._nkey = json.loads(f.read_text()), key
            c = self._ncache
            age = time.time() - c['crawled_at']
            if not 0 <= age <= self.fresh:
                return {'reachable': None, 'reason': f'마지막 집계가 {int(age // 60):,}분 전이라 숨깁니다', 'crawled_at': c['crawled_at']}
            return {'reachable': int(c['reachable']), 'tried': int(c['tried']), 'crawled_at': int(c['crawled_at']), 'median_height': c.get('median_height')}
        except (OSError, ValueError, KeyError, TypeError) as e:
            return {'reachable': None, 'reason': f'집계 파일을 읽지 못했습니다 ({type(e).__name__})'}

    def notice(self, d):
        """색인이 노드의 현재 체인과 다르면 이유를 알린다. 잔액과 발행량은 색인에서 나오기 때문이다."""
        if self.index.error:
            return f'색인을 갱신하지 못해 잔액과 발행량을 숨깁니다. {self.index.error}'
        r = d.execute('SELECT height, hash FROM block ORDER BY height DESC LIMIT 1').fetchone()
        if not r or r['hash'] != self.rpc('getbestblockhash'):
            return f"색인이 노드를 따라잡는 중입니다. 잔액과 발행량은 블록 {r['height'] if r else 0:,} 까지만 반영되어 있어 잠시 숨깁니다."

    def home(self, d):
        i, n = self.rpc('getblockchaininfo'), self.rpc('getnetworkhashps')
        note = self.notice(d)
        s = d.execute('SELECT sum(value) v FROM coin WHERE spent_height IS NULL').fetchone()['v'] or 0
        rows = d.execute('SELECT * FROM block ORDER BY height DESC LIMIT 30').fetchall()
        body = ''.join(f'<tr><td><a href="/block/{r["hash"]}">{r["height"]:,}</a></td><td>{when(r["time"])}</td><td class="num">{r["txs"]:,}</td><td class="num">{r["size"]:,}</td></tr>' for r in rows)
        return page('개요', f'''<h1>블록 {i["blocks"]:,}</h1><dl><dt>발행량(미사용 합계)</dt><dd>{'확인 중' if note else amt(s)}</dd><dt>추정 채굴 속도</dt><dd>{n:,.1f} H/s</dd><dt>연결된 노드</dt><dd>{self.rpc("getconnectioncount")}</dd><dt>대기 중 거래</dt><dd>{self.rpc("getmempoolinfo")["size"]:,}</dd></dl>
<p><a href="/board">현황판: 발행량, 채굴자 집중도, 프로젝트 몫</a></p><h2>최근 블록</h2><div class="wrap"><table><tr><th>높이</th><th>시각</th><th class="num">거래</th><th class="num">크기(바이트)</th></tr>{body}</table></div>''', note)

    def stats(self, d):
        """현황판 숫자. 색인이 노드와 어긋나 있으면 숫자를 내지 않는다."""
        note = self.notice(d)
        if note:
            return {'ready': False, 'reason': note}
        tip = d.execute('SELECT * FROM block ORDER BY height DESC LIMIT 1').fetchone()
        sums = d.execute('SELECT sum(made) made, sum(project) project FROM block').fetchone()
        win = d.execute('SELECT * FROM block WHERE height>? AND height>0 ORDER BY height', (tip['height'] - WINDOW,)).fetchall()
        prev = d.execute('SELECT issued FROM block WHERE height=?', (tip['height'] - 1,)).fetchone()
        names = {}
        for b in win:
            names[b['miner']] = names.get(b['miner'], 0) + 1
        hidden = names.pop(None, 0)
        # 첫 블록(0번)의 시각은 시작 예고 시각이라 간격에 넣지 않는다
        gap = (win[-1]['time'] - win[0]['time']) / (len(win) - 1) if len(win) > 1 else None
        return {'ready': True, 'height': tip['height'], 'last_block_time': tip['time'],
                'average_interval_seconds': gap and round(gap, 1), 'hashes_per_second': float(self.rpc('getnetworkhashps')),
                'issued_sat': tip['issued'], 'created_sat': sums['made'], 'supply_sat': self.supply, 'last_reward_sat': tip['issued'] - (prev['issued'] if prev else 0),
                'project_sat': sums['project'], 'window_blocks': len(win), 'undeclared_blocks': hidden,
                'declared_miners': [{'name': k, 'blocks': v} for k, v in sorted(names.items(), key=lambda x: (-x[1], x[0]))],
                'peers': sum(p['version'] > 0 for p in self.rpc('getpeerinfo')), 'network': self.network()}

    def board(self, d):
        s = self.stats(d)
        if not s['ready']:
            return page('현황판', '<h1>현황판</h1><p>숫자를 확인하는 중입니다.</p>', s['reason'])
        pct = lambda a, b: f'{100 * a / b:.6f}'.rstrip('0').rstrip('.') + '%' if b else '-'
        n, top = s['window_blocks'], s['declared_miners'][:1]
        row = lambda name, v: f'<tr><td>{E(name)}</td><td class="num">{v:,}</td><td class="num">{100 * v / n:.1f}%</td></tr>'
        rows = ''.join(row(m['name'], m['blocks']) for m in s['declared_miners'][:20])
        if s['undeclared_blocks']:
            rows += row('이름을 밝히지 않음', s['undeclared_blocks'])
        w = s['network']
        netline = f"{w['reachable']:,} ({when(w['crawled_at'])} 집계)" if w['reachable'] is not None else E(w['reason'])
        gap = '-' if s['average_interval_seconds'] is None else f"{s['average_interval_seconds']:,}초"
        warn = f"이름을 밝힌 채굴자 «{top[0]['name']}» 이(가) 최근 블록의 30%를 넘게 캤습니다." if n >= 100 and top and top[0]['blocks'] > 0.3 * n else None
        return page('현황판', f'''<h1>현황판</h1><h2>발행</h2><dl><dt>지금까지 발행 한도</dt><dd>{amt(s["issued_sat"])} (총량 {s["supply_sat"] // COIN:,}개의 {pct(s["issued_sat"], s["supply_sat"])})</dd><dt>실제로 만들어진 코인</dt><dd>{amt(s["created_sat"])}</dd><dt>최근 블록 보상</dt><dd>{amt(s["last_reward_sat"])}</dd><dt>프로젝트 몫 합계</dt><dd>{amt(s["project_sat"])} (만들어진 코인의 {pct(s["project_sat"], s["created_sat"])})</dd></dl>
<h2>블록</h2><dl><dt>높이</dt><dd>{s["height"]:,}</dd><dt>마지막 블록</dt><dd>{when(s["last_block_time"])}</dd><dt>평균 간격</dt><dd>{gap} (목표 120초, 최근 {n:,}블록)</dd><dt>추정 채굴 속도</dt><dd>{s["hashes_per_second"]:,.1f} H/s</dd><dt>이 노드에 연결된 노드</dt><dd>{s["peers"]:,}</dd><dt>망에서 접속되는 노드</dt><dd>{netline}</dd></dl>
<h2>최근 {n:,}블록을 캔 사람</h2><div class="wrap"><table><tr><th>이름</th><th class="num">블록</th><th class="num">비율</th></tr>{rows}</table></div>
<p class="note">이름은 채굴자가 스스로 적은 것이며 확인된 신원이 아닙니다. 보상 주소는 블록마다 바뀌므로, 이름을 밝히지 않은 블록을 한 사람이 캤는지 여럿이 캤는지는 알 수 없습니다.</p><p class="note">«망에서 접속되는 노드»는 직접 접속해 확인한 노드만 셉니다. 받는 연결을 열지 않은 노드는 바깥에서 셀 수 없어 실제 노드는 이보다 많을 수 있습니다.</p>''', warn)

    def block(self, d, h):
        b = self.rpc('getblock', h, 1)
        side = '' if b['confirmations'] >= 0 else '<p class="bad">되돌려진 블록입니다. 현재 체인에 없습니다.</p>'
        link = lambda k, t: f'<a href="/block/{b[k]}">{t}</a>' if k in b else ''
        txs = ''.join(f'<tr><td class="mono"><a href="/tx/{t}">{t}</a></td></tr>' for t in b['tx'])
        return page(f'블록 {b["height"]}', f'''<h1>블록 {b["height"]:,}</h1>{side}<p>{link("previousblockhash", "← 이전")} {link("nextblockhash", "다음 →")}</p><dl><dt>해시</dt><dd class="mono">{b["hash"]}</dd><dt>시각</dt><dd>{when(b["time"])}</dd><dt>확인 수</dt><dd>{b["confirmations"]:,}</dd><dt>난이도 값</dt><dd class="mono">{b["bits"]}</dd><dt>논스</dt><dd>{b["nonce"]:,}</dd><dt>머클 루트</dt><dd class="mono">{b["merkleroot"]}</dd></dl><h2>거래 {len(b["tx"]):,}건</h2><div class="wrap"><table>{txs}</table></div>''', self.notice(d))

    def tx(self, d, x):
        t = self.rpc('getrawtransaction', x, 2)
        who = lambda s: (lambda a: f'<a href="/address/{E(a)}">{E(a)}</a>' if 'address' in s else '<span class="note">데이터(지출 불가)</span>' if s['type'] == 'nulldata' else E(s['type']))(s.get('address'))
        vin = ''.join('<tr><td>새로 발행된 보상</td><td></td></tr>' if 'coinbase' in i else f'<tr><td class="mono">{who(i["prevout"]["scriptPubKey"]) if "prevout" in i else ""} <a href="/tx/{i["txid"]}">{i["txid"][:16]}…:{i["vout"]}</a></td><td class="num">{amt(units(i["prevout"]["value"])) if "prevout" in i else ""}</td></tr>' for i in t['vin'])
        vout = ''.join(f'<tr><td class="mono">{who(o["scriptPubKey"])}</td><td class="num">{amt(units(o["value"]))}</td></tr>' for o in t['vout'])
        conf = t.get('confirmations', 0)
        blk = f'<a href="/block/{t["blockhash"]}">{t["blockhash"]}</a>' if 'blockhash' in t else '아직 블록에 없음'
        fee = f'<dt>수수료</dt><dd>{amt(units(t["fee"]))}</dd>' if 'fee' in t else ''
        return page('거래', f'''<h1>거래</h1><dl><dt>번호</dt><dd class="mono">{t["txid"]}</dd><dt>블록</dt><dd class="mono">{blk}</dd><dt>확인 수</dt><dd>{conf:,}</dd>{fee}</dl><h2>입력</h2><div class="wrap"><table>{vin}</table></div><h2>출력</h2><div class="wrap"><table>{vout}</table></div>''', self.notice(d))

    def address(self, d, a):
        if not self.rpc('validateaddress', a)['isvalid']:
            raise KeyError
        note = self.notice(d)
        s = d.execute('SELECT count(*) c, coalesce(sum(value),0) got, coalesce(sum(CASE WHEN spent_height IS NULL THEN value END),0) bal FROM coin WHERE addr=?', (a,)).fetchone()
        rows = d.execute('SELECT * FROM coin WHERE addr=? ORDER BY height DESC, txid LIMIT 100', (a,)).fetchall()
        body = ''.join(f'<tr><td>{r["height"]:,}</td><td class="mono"><a href="/tx/{r["txid"]}">{r["txid"][:24]}…</a></td><td class="num">{amt(r["value"])}</td><td>' + (f'<a href="/tx/{r["spent_txid"]}">사용됨</a>' if r['spent_txid'] else '보유') + '</td></tr>' for r in rows)
        return page('주소', f'''<h1 class="mono">{E(a)}</h1><dl><dt>잔액</dt><dd>{'확인 중' if note else amt(s["bal"])}</dd><dt>받은 합계</dt><dd>{'확인 중' if note else amt(s["got"])}</dd><dt>받은 횟수</dt><dd>{s["c"]:,}</dd></dl><h2>받은 내역(최근 100건)</h2><div class="wrap"><table><tr><th>높이</th><th>거래</th><th class="num">금액</th><th>상태</th></tr>{body}</table></div>''', note)

    def route(self, url):
        u, d = urlsplit(url), self.index.open()
        try:
            p = u.path.strip('/').split('/')
            if p == ['']:
                return 200, self.home(d)
            if p == ['api', 'status']:
                r = d.execute('SELECT max(height) h FROM block').fetchone()
                return 200, {'node_height': self.rpc('getblockcount'), 'index_height': r['h'], 'index_error': self.index.error}
            if p == ['board']:
                return 200, self.board(d)
            if p == ['api', 'board']:
                return 200, self.stats(d)
            if p == ['search']:
                q = parse_qs(u.query).get('q', [''])[0].strip()
                if re.fullmatch(r'\d{1,9}', q) and int(q) <= self.rpc('getblockcount'):
                    return 302, '/block/' + self.rpc('getblockhash', int(q))
                if re.fullmatch(r'[0-9a-fA-F]{64}', q):
                    q = q.lower()
                    try:
                        self.rpc('getblockheader', q)
                        return 302, '/block/' + q
                    except RpcError as e:
                        if e.code != -5:  # -5 = 그런 블록이 없음
                            raise
                        return 302, '/tx/' + q
                if re.fullmatch(r'[0-9A-Za-z]{20,100}', q):
                    return 302, '/address/' + q
                raise KeyError
            if len(p) == 2 and p[0] in ('block', 'tx') and re.fullmatch(r'[0-9a-f]{64}', p[1]):
                return 200, getattr(self, p[0])(d, p[1])
            if len(p) == 2 and p[0] == 'address' and re.fullmatch(r'[0-9A-Za-z]{20,100}', p[1]):
                return 200, self.address(d, p[1])
            raise KeyError
        except (KeyError, RpcError) as e:
            if isinstance(e, RpcError) and e.code not in (-5, -8):  # 없는 대상·잘못된 값이 아니면 노드 쪽 문제다
                return 503, page('노드 오류', '<h1>노드가 요청을 처리하지 못했습니다</h1><p>잠시 뒤 다시 열어 주세요.</p>', str(e))
            return 404, page('없음', '<h1>찾을 수 없습니다</h1><p>블록 높이, 64자리 해시, 주소를 확인해 주세요.</p>')
        except OSError as e:
            return 503, page('노드 연결 안 됨', '<h1>노드에 연결할 수 없습니다</h1><p>잠시 뒤 다시 열어 주세요.</p>', f'{type(e).__name__}: {e}')
        finally:
            d.close()


def serve(app, host, port):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            code, out = app.route(self.path)
            body = b'' if code == 302 else (json.dumps(out) if isinstance(out, dict) else out).encode()
            self.send_response(code)
            if code == 302:
                self.send_header('Location', out)
            self.send_header('Content-Type', 'application/json' if isinstance(out, dict) else 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src '" + CSS_HASH + "'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--rpchost', default='127.0.0.1')
    p.add_argument('--rpcport', type=int, default=29332)
    p.add_argument('--cookie', required=True)
    p.add_argument('--db', required=True)
    p.add_argument('--founding', type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent / 'founding-lab.json', help='프로젝트 몫을 받는 출력 스크립트 목록')
    p.add_argument('--listen', default='127.0.0.1')
    p.add_argument('--port', type=int, default=29380)
    p.add_argument('--nodes', help='tools/node_count.py 가 쓰는 노드 수 파일')
    a = p.parse_args()
    rpc = Rpc(a.rpchost, a.rpcport, a.cookie, parse_float=Decimal)
    idx = Index(rpc, a.db, json.loads(a.founding.read_text())['scripts'])
    threading.Thread(target=idx.run, daemon=True).start()
    serve(App(rpc, idx, nodes=a.nodes), a.listen, a.port)
