// 주인 휴대폰과의 연결. 에이전트 컴퓨터가 먼저 AIC 로 나가 «기다리는 요청» 으로 지시를 받아 간다 — 들어오는 연결은 받지 않는다.
// AIC 는 잠긴 봉투만 맡는다. 휴대폰의 권한은 화면이 아니라 이 파일과 주인의 허가서가 정한다(화면은 AIC 가 내려 주므로 바뀔 수 있다).
//
// 지키는 규칙
//  · 지시 한 건 = 장부 한 줄(번호·결정·효과). 같은 번호 이하는 다시 실행하지 않는다
//  · 올리기·승인·켜기·정지 풀기는 10분 안에 본 상태에서만, PIN 이 필요한 것은 PIN 으로. PIN 은 5번 틀리면 그 휴대폰에서 막힌다
//  · 주소·허가서는 휴대폰으로 바꿀 수 없다. 한도와 승인은 허가서의 phone 상한을 넘지 못한다
//  · 휴대폰이 하나도 없으면 AIC 우편함에 한 번도 연결하지 않는다
import { createHash, randomBytes, scryptSync, timingSafeEqual } from 'node:crypto';
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { phoneB64u, phoneChannel, phoneCheckCode, phoneOpen, phoneSeal, phoneUnb64u } from '../aic/sdk/phone-channel.js';
import { phoneCeilings } from './policy.js';
import { log, Refused, sleep, writeAtomic } from './util.js';

const FRESH_MS = 600_000;                    // 위험한 쪽 지시는 10분 안에 본 상태에서만
const SAFE_MS = 7 * 86_400_000;              // 멈추기·내리기·거절은 일주일까지
const PAIR_MS = 600_000;
const PIN_TRIES = 5;
const ELEVATED = new Set(['mining_start', 'estop_off', 'approve', 'limits_raise']);
const NAME_RE = /^[^\p{Cc}\p{Cf}]{1,40}$/u;
const SCRYPT = { N: 1 << 15, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
// 이 휴대폰의 최근 하루 지시 결과. 50개를 넘으면 잘랐다고 밝힌다(화면은 보낸 지 한 시간 안의 것만 찾는다)
const lastResults = (all) => { const day = all.filter((r) => r.t > Date.now() - 86_400_000); return { results: day.slice(-50), ...(day.length > 50 ? { results_truncated: day.length - 50 } : {}) }; };
const pinHash = (pin, salt) => scryptSync(String(pin), salt, 32, SCRYPT);
const fromHex = (h) => Uint8Array.from(Buffer.from(h, 'hex'));
const within = (p, ms) => Promise.race([p, sleep(ms).then(() => { throw new Error('timed out'); })]);

export class Phones {
  /** mining: { status(), kill() } — kill 은 채굴 프로그램이 실제로 끝난 뒤에 돌아온다. */
  constructor({ home, cfg, wallet, aic, mining, alive = () => true }) {
    Object.assign(this, { home, cfg, wallet, aic, mining, alive });
    this.dir = join(home, 'phones'); mkdirSync(this.dir, { recursive: true, mode: 0o700 });
    this.channels = new Map(); this.pair = null; this.acks = []; this.watched = new Set(); this.sent = new Map(); this.seq = 0; this.alerts = []; this.wake = null; this.ready = new Set();
    this.miningWatch = { on: null, since: Date.now(), told: false };
    wallet.onEvent = (e) => this.onEvent(e);
  }

  async load() {
    for (const f of readdirSync(this.dir).filter((x) => /^[0-9a-f]{16}\.json$/.test(x))) {
      const id = f.slice(0, 16);
      if (!this.wallet.devices.has(id)) { rmSync(join(this.dir, f), { force: true }); continue; }     // 장부가 지운 휴대폰(복원한 백업 등)은 되살리지 않는다
      const d = JSON.parse(readFileSync(join(this.dir, f), 'utf8'));
      this.channels.set(id, { ...d, ch: await phoneChannel(fromHex(d.k), 'phone') });
    }
    for (const id of this.wallet.devices.keys()) if (!this.channels.has(id)) log(`phone ${id} is registered but its key file is missing; remove it with: coin-agent phone remove ${id}`);
  }

  // ── 등록 ──────────────────────────────────────────────
  async startPair() {
    if (this.channels.size >= 10) throw new Refused('TOO_MANY', 'ten phones are already registered; remove one first');
    const secret = randomBytes(32); const ch = await phoneChannel(new Uint8Array(secret), 'pair');
    const until = Date.now() + PAIR_MS;
    await this.aic.request('POST', '/v0/coin/mailboxes', { id: ch.id, token_hash: createHash('sha256').update(ch.token).digest('hex'), kind: 'pair', ttl_seconds: PAIR_MS / 1000 });
    if (this.pair) await this.dropMailbox(this.pair.ch.id);
    this.pair = { secret: new Uint8Array(secret), ch, until, offer: null };
    this.kick();
    return { url: `${this.cfg.aicUrl}/coin/manage#p=${phoneB64u(secret)}`, expires_at: new Date(until).toISOString() };
  }
  pairState() {
    const p = this.pair; if (!p || p.until < Date.now()) return { state: 'none' };
    if (!p.offer) return { state: 'waiting', expires_at: new Date(p.until).toISOString() };
    return { state: 'offered', name: p.offer.name, check_code: p.offer.code };
  }
  async confirmPair({ accept, code }) {
    const p = this.pair; if (!p?.offer || p.until < Date.now()) throw new Refused('NO_PAIRING', 'no phone is waiting; run phone add again');
    if (accept && code !== p.offer.code) throw new Refused('BAD_CODE', 'the check code does not match');
    this.pair = null;
    if (!accept) { await this.tell(p.ch, { ok: false }).catch(() => {}); await this.dropMailbox(p.ch.id); return { added: false }; }
    const id = randomBytes(8).toString('hex'); const k = p.offer.k;
    const salt = randomBytes(16).toString('hex');
    writeAtomic(join(this.dir, `${id}.json`), JSON.stringify({ id, name: p.offer.name, k: Buffer.from(k).toString('hex'), pin: { salt, hash: pinHash(p.offer.pin, Buffer.from(salt, 'hex')).toString('hex') } }));
    const ch = await phoneChannel(k, 'phone');
    await this.openMailbox(id, ch);
    this.wallet.write('phone', { device: id, name: p.offer.name });
    this.channels.set(id, { id, name: p.offer.name, k: Buffer.from(k).toString('hex'), pin: JSON.parse(readFileSync(join(this.dir, `${id}.json`), 'utf8')).pin, ch });
    this.alert('device_added', { except: id });
    await this.tell(p.ch, { ok: true, device: id, agent: this.cfg.agent }).catch((e) => log('pairing answer:', e.message));
    setTimeout(() => { this.dropMailbox(p.ch.id).catch(() => {}); }, 120_000).unref();      // 휴대폰이 «등록됨» 을 읽을 시간
    this.kick();
    return { added: true, id, name: p.offer.name };
  }
  list() { return [...this.wallet.devices.values()].map((d) => ({ id: d.id, name: d.name, added_at: new Date(d.added_at).toISOString(), key_present: this.channels.has(d.id), pin_locked: (this.wallet.pinFails.get(d.id) ?? 0) >= PIN_TRIES })); }
  async remove(id) {
    if (!this.wallet.devices.has(id)) throw new Refused('NOT_FOUND', 'no such phone');
    const c = this.channels.get(id);
    this.wallet.write('phone', { device: id, removed: true });                                   // 장부가 먼저: 이 순간부터 지시가 열리지 않는다
    this.channels.delete(id); this.ready.delete(id); rmSync(join(this.dir, `${id}.json`), { force: true });
    if (c) await this.dropMailbox(c.ch.id).catch((e) => log(`phone mailbox ${id} stays on AIC until it expires: ${e.message}`));
    return { removed: id };
  }
  async openMailbox(id, ch) {
    await this.aic.request('POST', '/v0/coin/mailboxes', { id: ch.id, token_hash: createHash('sha256').update(ch.token).digest('hex'), kind: 'phone', ttl_seconds: 180 * 86400 });
    this.ready.add(id);
  }
  async dropMailbox(mailbox) { await this.aic.request('POST', `/v0/coin/mailboxes/${mailbox}/remove`); }
  async tell(ch, obj) { await this.aic.request('POST', `/v0/coin/mailboxes/${ch.id}/status`, { body: await phoneSeal(ch, 'down', obj) }); }

  // ── 고리 ──────────────────────────────────────────────
  kick() { this.wake?.(); }
  async run() {
    let wait = 1000;
    while (this.alive()) {
      if (!this.channels.size && !this.pair) { await new Promise((r) => { this.wake = r; setTimeout(r, 2000); }); continue; }      // 휴대폰이 없으면 연결하지 않는다
      try {
        for (const [id, c] of this.channels) if (!this.ready.has(id)) await this.openMailbox(id, c.ch);
        if (this.pair && this.pair.until < Date.now()) this.pair = null;
        const r = await this.aic.request('POST', '/v0/coin/mailboxes/poll', { wait_seconds: this.alerts.some((a) => !a.sent) ? 0 : 20, ack: this.acks.splice(0) });
        this.watched = new Set(r.watched ?? []);
        for (const m of r.messages ?? []) { await this.handle(m); this.acks.push({ mailbox: m.mailbox, seq: m.seq }); }
        await this.publish();
        wait = 1000;
      } catch (e) {
        log('phone link waiting:', e.code ?? '', String(e.message).slice(0, 200));
        if (e.status === 404 || e.code === 'NOT_FOUND') this.ready.clear();                       // AIC 가 우편함을 잃었다(만료·복원). 다시 연다
        await sleep(wait); wait = Math.min(wait * 2, 60_000);
      }
    }
  }

  async handle(m) {
    if (this.pair && m.mailbox === this.pair.ch.id) return this.handleOffer(m);
    const c = [...this.channels.values()].find((x) => x.ch.id === m.mailbox); if (!c) return undefined;
    let q; try { q = await phoneOpen(c.ch, 'up', m.body); } catch (e) { log(`phone ${c.id}: a message did not open (${e.message}); ignored`); return undefined; }
    // 실행 중 오류(장부를 못 썼다 등)는 «받았다» 고 알리지 않는다: AIC 에 남아 다시 온다. 이미 장부에 적힌 번호면 다시 와도 실행하지 않는다
    await this.command(c, q);
    return undefined;
  }
  async handleOffer(m) {
    const p = this.pair; if (p.offer) return;                                                      // 먼저 온 하나만. 엿본 사람이 끼어들면 확인 숫자가 다르다
    let o; try { o = await phoneOpen(p.ch, 'up', m.body); } catch { return; }
    let k; try { k = phoneUnb64u(o.k); } catch { return; }
    if (k.length !== 32 || typeof o.name !== 'string' || !NAME_RE.test(o.name) || typeof o.pin !== 'string' || !/^[0-9]{6,12}$/.test(o.pin)) return;
    p.offer = { k, name: o.name, pin: o.pin, code: await phoneCheckCode(k, p.secret) };
  }

  /** 지시 하나. 결정과 효과를 장부 한 줄로 적은 뒤 실행한다. */
  async command(c, q) {
    const w = this.wallet; const id = c.id;
    if (!q || typeof q !== 'object' || !Number.isSafeInteger(q.n) || !Number.isSafeInteger(q.seen) || typeof q.cmd !== 'string') return;
    if (q.cmd === 'ping') { this.sent.delete(id); return; }                                     // 새 상태만 달라는 것. 아무것도 바꾸지 않는다
    if (q.n <= (w.lastN.get(id) ?? 0)) return;                                                   // 이미 본 번호: 다시 하지 않는다
    const now = Date.now(); const a = q.args && typeof q.args === 'object' && !Array.isArray(q.args) ? q.args : {};
    const rec = (ok, extra = {}) => w.write('phone_cmd', { device: id, n: q.n, cmd: q.cmd, ok, ...extra });
    const no = (code, extra = {}) => { rec(false, { code, ...extra }); };
    let kind = q.cmd; let limits = null;
    try { if (q.cmd === 'limits') { limits = w.checkLimits(a.limits); if (limits.raise) kind = 'limits_raise'; } } catch (e) { return no(e.code ?? 'BAD_REQUEST'); }
    const elevated = ELEVATED.has(kind);
    if (q.seen > now + 5000 || now - q.seen > (elevated ? FRESH_MS : SAFE_MS)) return no('STALE');      // 오래 붙들려 있던 지시
    const needsPin = ['estop_off', 'approve', 'limits_raise'].includes(kind);
    let pin;
    if (needsPin) {
      if ((w.pinFails.get(id) ?? 0) >= PIN_TRIES) return no('PIN_LOCKED');
      const good = typeof q.pin === 'string' && q.pin.length <= 12 && timingSafeEqual(pinHash(q.pin, Buffer.from(c.pin.salt, 'hex')), Buffer.from(c.pin.hash, 'hex'));
      if (!good) return no('BAD_PIN', { pin: 'bad' });
      pin = 'ok';
    }
    const P = pin ? { pin } : {};
    try {
      switch (q.cmd) {
        case 'mining_stop': rec(true, { ...P, ...(!w.paused || w.paused === 'agent' ? { paused: true } : {}) }); await this.killMiner(); break;      // 결정을 먼저 적는다: 그 뒤로는 다시 켜지지 않는다
        case 'mining_start':
          w.needRunning(); w.canResume('phone'); rec(true, { ...P, ...(w.paused ? { paused: false } : {}) }); break;
        case 'estop': rec(true, { ...P, ...(w.estopped ? {} : { estop: true }) }); this.alert('estop', { except: id }); await this.killMiner(); break;
        case 'estop_off':
          if (w.estopped?.by === 'owner') throw new Refused('NOT_ALLOWED', 'set at the agent machine');
          rec(true, { ...P, ...(w.estopped ? { estop: false } : {}) }); break;
        case 'limits': rec(true, { ...P, limits: limits.limits }); this.alert('limits', { except: id }); break;
        case 'approve': {
          const x = w.approvals.get(a.id);
          if (!x || x.state !== 'pending' || x.until < now) throw new Refused('NOT_PENDING', 'this approval is no longer waiting');
          if (a.sat !== x.sat) throw new Refused('APPROVAL_MISMATCH', 'the amount on the phone is not the amount asked');
          w.needRunning(); w.needPolicy(); w.checkApproved({ seller: x.seller, sat: x.sat, kind: x.kind });
          rec(true, { ...P, approval: { id: x.id, state: 'approved' } }); w.runApprovals().catch((e) => log('approved purchase will be retried:', e.message)); break;
        }
        case 'reject': {
          const x = w.approvals.get(a.id); if (!x || x.state !== 'pending') throw new Refused('NOT_PENDING', 'this approval is no longer waiting');
          rec(true, { ...P, approval: { id: x.id, state: 'rejected' } }); break;
        }
        case 'forget': rec(true, P); await this.remove(id); return undefined;
        default: throw new Refused('UNKNOWN_COMMAND', 'unknown command');
      }
    } catch (e) { if (w.lastN.get(id) !== q.n) no(e.code ?? 'FAILED', P); else throw e; }
    this.sent.clear();                                                                           // 모든 휴대폰에 새 상태를 곧 보낸다
    return undefined;
  }

  // ── 알림 ──────────────────────────────────────────────
  /** 알림은 «무엇이 일어났는지» 종류만 알린다(내용은 상태 봉투에). 아직 못 보낸 같은 종류는 하나로 합친다 — 버리지 않는다.
   *  보낸 것만 최근 20개를 남긴다(휴대폰이 «새 알림» 을 가려낼 기록). */
  alert(kind, { except } = {}) {
    const same = this.alerts.find((a) => !a.sent && a.kind === kind && a.except === except);
    if (same) same.t = Date.now(); else this.alerts.push({ id: randomBytes(6).toString('hex'), kind, t: Date.now(), except, sent: false });
    while (this.alerts.filter((a) => a.sent).length > 20) this.alerts.splice(this.alerts.findIndex((a) => a.sent), 1);
    this.sent.clear(); this.kick();
  }
  /** 채굴 프로그램이 끝나지 않으면 «멈춤» 으로 두지 않고 알린다(장부의 멈춤 결정은 그대로 — 다시 켜지지 않게). */
  async killMiner() {
    try { await this.mining.kill(); } catch (e) { log('the miner did not stop:', e.message); this.alert('miner_stuck'); }
    if (this.mining.status().process_running) this.alert('miner_stuck');
  }
  onEvent(e) {
    if (e.type === 'approval' && e.state === 'pending') this.alert('approval');
    const big = Math.max(1, Math.floor((this.wallet.policy?.spending.per_payment_sat ?? 0) / 2));
    if ((e.type === 'buy' && e.state === 'signed' && this.wallet.buys.get(e.id)?.sat >= big) || (e.type === 'sweep' && e.state === 'signed')) this.alert('big_payment');
  }
  watchMining() {
    const m = this.mining.status(); const w = this.wallet; const now = Date.now(); const s = this.miningWatch;
    if (s.on !== m.mining_now) { s.on = m.mining_now; s.since = now; if (m.mining_now) s.told = false; }
    if (!m.mining_now && !s.told && w.miningAllowed() && s.wasOnFor > 60_000 && now - s.since > 120_000) { s.told = true; this.alert('mining_stopped'); }
    if (m.mining_now) s.wasOnFor = now - s.since;
  }

  // ── 상태 ──────────────────────────────────────────────
  async snapshot() {
    const w = this.wallet; const p = w.policy; const out = { agent: this.cfg.agent, mining: this.mining.status(), estop: w.estopped ? { by: w.estopped.by, t: w.estopped.t } : null, paused_by: w.paused || null };
    try {
      const i = await within(w.node('getblockchaininfo'), 5000); const peers = (await within(w.node('getpeerinfo'), 5000)).filter((x) => x.version > 0).length;
      out.node = { height: i.blocks, synced: !i.initialblockdownload && i.headers - i.blocks <= 2, peers };
      out.balance = await within(w.balance(), 5000);
      const txs = await within(w.w('listtransactions', '*', 21, 0, true), 5000); if (txs.length > 20) { txs.shift(); out.txs_more = true; }      // 20건만 보내고 더 있음을 밝힌다
      out.txs = txs.reverse().map((t) => ({ kind: t.category === 'generate' || t.category === 'immature' ? (t.category === 'immature' ? 'maturing' : 'mined') : t.category === 'receive' ? 'in' : 'out',
        sat: Math.abs(Math.round(t.amount * 1e8)), height: t.blockheight ?? null, confirmations: t.confirmations, t: (t.time ?? 0) * 1000, txid: t.txid, ...(t.category === 'immature' ? { blocks_to_mature: Math.max(0, 101 - t.confirmations) } : {}) }));
    } catch (e) { out.node = { error: String(e.message).slice(0, 120) }; }
    if (p) {
      const day = (approved) => w.spent(undefined, approved).filter((x) => x.t > Date.now() - 86_400_000).reduce((n, x) => n + x.sat, 0);
      out.limits = { policy_version: p.version, expires_at: p.expires_at * 1000, policy: { per_payment_sat: p.spending.per_payment_sat, per_day_sat: p.spending.per_day_sat, per_seller_day_sat: p.spending.per_seller_day_sat },
        now: (({ per_payment_sat, per_day_sat, per_seller_day_sat }) => ({ per_payment_sat, per_day_sat, per_seller_day_sat }))(w.spending()), ceilings: phoneCeilings(p), used_24h_sat: day(false), approved_24h_sat: day(true), mining_allowed: p.mining.allowed };
    }
    // 교환: 열린 것과, 정지로 붙든 판매 송금(붙든 사이 기한이 지나면 상대 AIC 는 환불되고 우리는 미이행으로 남는다)
    out.swaps = { recent: w.listSwaps(10).map((x) => ({ id: x.id, role: x.role, coin_sat: x.coin_sat, aic: x.aic, state: x.state, at: x.at })), open: [...w.swaps.values()].filter((x) => !w.showSwap(x.id).finished).length, held: w.estopped ? w.heldSwaps() : [], ...(w.estopped && w.heldSwaps().length ? { held_note: 'held_sale_refund_risk' } : {}) };
    out.approvals = w.activeApprovals().map((a) => ({ id: a.id, seller: a.seller, sat: a.sat, kind: a.kind, url: String(a.url).slice(0, 300), reason: a.reason, until: a.until }));
    out.recent_approvals = [...w.approvals.values()].filter((a) => a.state !== 'pending').slice(-5).map((a) => ({ id: a.id, state: a.state, sat: a.sat, at: a.at }));
    out.devices = this.list().map(({ id, name, added_at: at }) => ({ id, name, added_at: at }));
    return out;
  }
  async publish() {
    this.watchMining();
    const due = [...this.channels.values()].filter((c) => this.ready.has(c.id)).filter((c) => {
      const last = this.sent.get(c.id); return !last || Date.now() - last > (this.watched.has(c.ch.id) ? 20_000 : 300_000);
    });
    const fresh = this.alerts.filter((a) => !a.sent);
    if (!due.length && !fresh.length) return;
    const base = await this.snapshot();
    for (const c of [...new Set([...due, ...[...this.channels.values()].filter((x) => this.ready.has(x.id) && fresh.length)])]) {
      this.seq = Math.max(this.seq + 1, Date.now());
      const mine = this.alerts.filter((a) => a.except !== c.id).map(({ id, kind, t }) => ({ id, kind, t }));
      const body = { v: 1, seq: this.seq, t: Date.now(), device: c.id, ...base, ...lastResults(this.wallet.results.filter((r) => r.device === c.id)), pin_locked: (this.wallet.pinFails.get(c.id) ?? 0) >= PIN_TRIES, alerts: mine };
      const notify = fresh.some((a) => a.except !== c.id);
      await this.aic.request('POST', `/v0/coin/mailboxes/${c.ch.id}/status`, { body: await phoneSeal(c.ch, 'down', body), ...(notify ? { notify: true } : {}) });
      this.sent.set(c.id, Date.now());
    }
    for (const a of fresh) a.sent = true;
  }
}
