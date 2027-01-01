"""풀 장부 — 몫(share)·블록·적립·지급. SQLite 한 파일, 판정과 기록은 언제나 한 거래(BEGIN IMMEDIATE) 안에서.

돈의 흐름(전부 정수 사토시):
  블록을 찾으면 → blocks(pending) + 직전 N개 몫에 비례한 credits 를 한 거래로 쓴다(같은 블록 해시는 UNIQUE — 두 번 적립 불가)
  블록이 100확인(코인베이스 성숙)이면 confirmed, 주 체인에서 빠지면 orphan(그 적립은 지급 대상이 아니다)
  지급 가능액 = confirmed 블록의 적립 합 − (reserved·sent 지급 합)
  지급은 먼저 payouts(reserved) 를 쓰고 → 노드에 보내고(설명란 pool-payout:<id>) → txid 를 채운다.
  보내다 죽으면 다시 켤 때 지갑에서 그 설명란을 찾아 sent 로 고치고, 없으면(지갑이 기록 전 = 안 보냄) 그때 보낸다.
"""
import json, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS shares(id INTEGER PRIMARY KEY, at REAL NOT NULL, address TEXT NOT NULL, job_id TEXT NOT NULL,
  nonce INTEGER NOT NULL, UNIQUE(job_id, nonce));
CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY, at REAL NOT NULL, height INTEGER NOT NULL, hash TEXT NOT NULL UNIQUE,
  reward INTEGER NOT NULL, fee INTEGER NOT NULL, last_share INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','confirmed','orphan')));
CREATE TABLE IF NOT EXISTS credits(block_id INTEGER NOT NULL REFERENCES blocks(id), address TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0),
  PRIMARY KEY(block_id, address));
CREATE TABLE IF NOT EXISTS payouts(id INTEGER PRIMARY KEY, at REAL NOT NULL, items TEXT NOT NULL, total INTEGER NOT NULL,
  txid TEXT, fee INTEGER, state TEXT NOT NULL CHECK(state IN ('reserved','sent')));
CREATE TABLE IF NOT EXISTS payout_items(payout_id INTEGER NOT NULL REFERENCES payouts(id), address TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0),
  PRIMARY KEY(payout_id, address));
"""
COMMENT = 'pool-payout:'


class Ledger:
    def __init__(self, path, window=50, fee_bps=100, now=time.time):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
        self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(SCHEMA)
        self.window, self.fee_bps, self.now = window, fee_bps, now
        self.lock = threading.Lock()
        self._between = lambda: None      # 시험용 틈(판정과 기록 사이)

    def tx(self, fn):
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                r = fn(self.db)
                self.db.execute('COMMIT')
                return r
            except BaseException:
                self.db.execute('ROLLBACK')
                raise

    def q(self, sql, *a):
        with self.lock:
            return self.db.execute(sql, a).fetchall()

    # ── 몫 ──
    def add_share(self, address, job_id, nonce):
        """→ 몫 id, 같은 (작업, 논스)는 None(두 번 인정하지 않는다)"""
        def f(c):
            try:
                return c.execute('INSERT INTO shares(at,address,job_id,nonce) VALUES(?,?,?,?)', (self.now(), address, job_id, nonce)).lastrowid
            except sqlite3.IntegrityError:
                return None
        return self.tx(f)

    # ── 블록과 적립 ──
    def split(self, reward, weights):
        """PPLNS: 수수료를 떼고 몫 수에 비례해 나눈다. 나머지 사토시는 수수료로 — 합이 언제나 reward 와 같다."""
        fee = reward * self.fee_bps // 10_000
        pot, total = reward - fee, sum(weights.values())
        out = {a: pot * w // total for a, w in sorted(weights.items())}
        out = {a: v for a, v in out.items() if v > 0}
        fee += pot - sum(out.values())
        assert fee + sum(out.values()) == reward and fee >= 0
        return out, fee

    def add_block(self, height, block_hash, reward, share_id):
        """찾은 블록과 적립을 한 거래로. 같은 해시는 다시 적립하지 않는다 → 블록 id 또는 None"""
        def f(c):
            if c.execute('SELECT 1 FROM blocks WHERE hash=?', (block_hash,)).fetchone():
                return None
            rows = c.execute('SELECT address FROM shares WHERE id<=? ORDER BY id DESC LIMIT ?', (share_id, self.window)).fetchall()
            weights = {}
            for (a,) in rows:
                weights[a] = weights.get(a, 0) + 1
            credits, fee = self.split(reward, weights)
            self._between()
            bid = c.execute("INSERT INTO blocks(at,height,hash,reward,fee,last_share,state) VALUES(?,?,?,?,?,?,'pending')",
                            (self.now(), height, block_hash, reward, fee, share_id)).lastrowid
            c.executemany('INSERT INTO credits(block_id,address,amount) VALUES(?,?,?)', [(bid, a, v) for a, v in credits.items()])
            return bid
        return self.tx(f)

    def settle(self, node, maturity=100):
        """pending 블록을 주 체인과 맞춘다: 빠졌으면 orphan, maturity 확인이면 confirmed. → {hash: 새 상태}"""
        changed = {}
        for bid, h in self.q("SELECT id, hash FROM blocks WHERE state='pending'"):
            conf = node.rpc('getblockheader', h, wallet=False)['confirmations']
            new = 'orphan' if conf < 0 else 'confirmed' if conf >= maturity else None
            if new:
                self.tx(lambda c: c.execute("UPDATE blocks SET state=? WHERE id=? AND state='pending'", (new, bid)))
                changed[h] = new
        return changed

    # ── 지급 ──
    def payable(self, c=None):
        c = c or self.db
        earned = dict(c.execute("SELECT address, sum(amount) FROM credits JOIN blocks ON blocks.id=credits.block_id "
                                "WHERE blocks.state='confirmed' GROUP BY address").fetchall())
        paid = dict(c.execute('SELECT address, sum(amount) FROM payout_items GROUP BY address').fetchall())
        return {a: v - paid.get(a, 0) for a, v in earned.items() if v - paid.get(a, 0) > 0}

    def reserve_payout(self, min_sat):
        """지급할 것을 한 거래로 예약한다 → (id, {주소: 사토시}) 또는 None"""
        def f(c):
            due = {a: v for a, v in self.payable(c).items() if v >= min_sat}
            if not due:
                return None
            self._between()
            pid = c.execute("INSERT INTO payouts(at,items,total,state) VALUES(?,?,?,'reserved')",
                            (self.now(), json.dumps(due, sort_keys=True), sum(due.values()))).lastrowid
            c.executemany('INSERT INTO payout_items(payout_id,address,amount) VALUES(?,?,?)', [(pid, a, v) for a, v in due.items()])
            return pid, due
        return self.tx(f)

    def mark_sent(self, pid, txid, fee):
        self.tx(lambda c: c.execute("UPDATE payouts SET txid=?, fee=?, state='sent' WHERE id=? AND state='reserved'", (txid, fee, pid)))

    def reserved(self):
        return [(pid, json.loads(items)) for pid, items in self.q("SELECT id, items FROM payouts WHERE state='reserved' ORDER BY id")]
