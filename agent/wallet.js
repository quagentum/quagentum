// 지갑의 핵심: 구매·판매·예치·출금. 노드(열쇠)와 AIC(거래 기록) 사이에서 장부를 먼저 쓰고 움직인다.
//
// 지키는 규칙
//  · 한 구매에는 거래를 하나만 서명한다. 서명한 거래는 보내기 «전에» 장부에 남고, 다시 시작하면 그 거래를 그대로 다시 보낸다
//  · 주소는 우리가 수락한 청구서에서만 온다. 예치 주소는 우리 노드로 다시 만들어 비교한다
//  · 서명하기 전에 거래가 정해진 주소로 정해진 금액만 보내는지 다시 푼다
//  · 한도 계산은 장부로 한다. 환불을 받아도 그날 한도는 돌아오지 않는다
import { createHash, randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { AicClient, personalDataIn } from '../aic/sdk/aic.js';
import { boundedFetch } from '../aic/sdk/netguard.js';
import { checkSpend, openPolicy, phoneCeilings } from './policy.js';
import { swapMethods } from './swap.js';
import { log, mutex, Refused, sleep, toCoin, toSat, writeAtomic } from './util.js';

const SCHEMES = { 'coin-direct': 'direct', 'coin-escrow': 'escrow' };
const enc = (o) => Buffer.from(JSON.stringify(o)).toString('base64');
const dec = (s) => JSON.parse(Buffer.from(String(s ?? ''), 'base64').toString('utf8'));
const sha = (b) => createHash('sha256').update(b).digest('hex');
const COLLECT = new Set(['delivering', 'delivered', 'done']);      // 납품했거나 했을 수 있는 예치 판매: 대금을 받을 때까지 살핀다
const OPEN = new Set(['intent', 'accepted', 'signed', 'sent', 'refunding', 'approving']);
const ESCROW_FEE = 2000;                       // 예치 출력 하나를 쓰는 최소 수수료: 평소 약 2,050 vB, 비상 약 4,100 vB
const ESCROW_FEE_CAP = 100_000;                // AIC 가 언제나 받아 주는 수수료 한도(coin.js 의 cap)
const MIN_OUTPUT = 4000;                       // 노드의 먼지 한도: P2MR 출력 43 + 쓰는 입력 1,016 = 1,059 vB × 3 sat/vB = 3,177 sat(policy.cpp GetDustThreshold)
const ESCROW_VB = 4200;                        // 망이 붐벼 수수료율이 오르면 이 크기로 다시 계산한다
const MIN_REVIEW_S = 600;                      // 받은 물건을 살펴볼 시간. 이보다 짧은 예치는 사지 않는다
const APPROVED_WAIT = 5040;                    // 승인한 예치를 판매자가 환불 기한 뒤 이만큼(약 일주일) 가져가지 못하면 거둔다. 물건은 이미 받았으므로 AIC 가 답하지 않는다고 서두르지 않는다
const GONE_DEPTH = 10;                         // 거래의 입력이 다른 곳에 쓰인 것을 이만큼 지켜본 뒤에야 포기한다
/** 환불 기한 전에 검수를 마치고 받아 갈 만큼 블록이 남아 있어야 하는 수. AIC 와 같은 계산이지만 따로 확인한다. */
const blocksNeeded = (reviewSeconds) => 2 * Math.ceil(reviewSeconds / 120) + 20;
const PQ_KEY = /^[0-9a-f]{2752}$/;             // getnewpqkey: Schnorr + ML-DSA-44 + SLH-DSA 공개키
const MAX_BODY = 262_144;
const RANK = { agent: 1, phone: 2, owner: 3 };   // 채굴 멈춤: 높은 쪽이 멈춘 것은 낮은 쪽이 풀 수 없다
const APPROVAL_MS = 600_000;                   // 승인 요청은 10분 뒤 자동 거절, 승인된 구매도 10분 안에 못 사면 그만둔다
const LIMIT_KEYS = ['per_payment_sat', 'per_day_sat', 'per_seller_day_sat'];
export const escrowDescriptor = ({ buyer, seller, arbiter, refund, height }) => `qescrow(${buyer},${seller},${arbiter},${refund},${height})`;

/** 주소의 질의를 순서와 숫자 표기(100 = 100.0)에 상관없이 견준다. */
const question = (u) => JSON.stringify([...u.searchParams].map(([k, v]) => [k, /^\d{1,12}(\.\d{1,8})?$/.test(v) ? String(Number(v)) : v]).sort((a, b) => (a[0] === b[0] ? (a[1] < b[1] ? -1 : 1) : a[0] < b[0] ? -1 : 1)));

export class Wallet {
  /** cfg: { home, agent, ownerPub, chain }, node·w: RPC 함수(w 는 지갑), fetchImpl: 판매자에게 쓰는 전송 */
  constructor({ cfg, node, w, aic, journal, fetchImpl }) {
    Object.assign(this, { cfg, node, w, aic, j: journal, fetchImpl });
    this.spendLock = mutex(); this.tickLock = mutex(); this.loadLock = mutex(); this.policy = null; this.buys = new Map(); this.sales = new Map(); this.sweeps = []; this.network = null;
    this.devices = new Map(); this.lastN = new Map(); this.pinFails = new Map(); this.results = []; this.overrides = null; this.estopped = null; this.approvals = new Map(); this.onEvent = null;
    this.swaps = new Map(); this.policySeen = null; this.paused = false; this.denied = new Set(); this.requests = new Map(); this.goneAt = new Map(); this.collecting = new Map(); this.overdue = new Map(); this.spare = []; this.running = new Map(); this.dropping = null;
    for (const e of journal.entries) this.apply(e);
  }

  // ── 장부 → 상태 ───────────────────────────────────────
  apply(e) {
    if (e.type === 'policy') this.policySeen = { version: e.version, digest: e.digest };
    else if (e.type === 'mining') this.paused = e.paused ? e.by : false;
    else if (e.type === 'estop') this.estopped = e.on ? { by: e.by, t: e.t } : null;
    else if (e.type === 'phone') { if (e.removed) this.devices.delete(e.device); else this.devices.set(e.device, { id: e.device, name: e.name, added_at: e.t }); }
    else if (e.type === 'approval') { const a = { ...this.approvals.get(e.id), ...e, t: this.approvals.get(e.id)?.t ?? e.t, at: e.t }; this.approvals.set(e.id, a); }
    else if (e.type === 'phone_cmd') {
      // 휴대폰 지시 한 줄 = 번호 + 결정 + 효과. 둘로 나눠 적지 않으므로 «실행했는데 번호가 없다» 가 없다
      this.lastN.set(e.device, e.n);
      if (e.pin === 'bad') this.pinFails.set(e.device, (this.pinFails.get(e.device) ?? 0) + 1); else if (e.pin === 'ok') this.pinFails.delete(e.device);
      if (e.ok) {
        if (e.paused !== undefined) this.paused = e.paused ? 'phone' : false;
        if (e.limits) this.overrides = { ...(this.overrides?.digest === e.limits.digest ? this.overrides : {}), ...e.limits };
        if (e.estop !== undefined) this.estopped = e.estop ? { by: 'phone', device: e.device, t: e.t } : null;
        if (e.approval) this.approvals.set(e.approval.id, { ...this.approvals.get(e.approval.id), ...e.approval, at: e.t, by: e.device });
      }
      this.results.push({ device: e.device, n: e.n, cmd: e.cmd, ok: e.ok, code: e.code ?? null, t: e.t }); if (this.results.length > 2000) this.results.splice(0, this.results.length - 1000);      // 휴대폰에 보내는 쪽이 기기별로 고른다
    }
    else if (e.type === 'buy') { const was = this.buys.get(e.id)?.state; const b = { ...this.buys.get(e.id), ...e, t: this.buys.get(e.id)?.t ?? e.t, at: e.t }; this.buys.set(e.id, b); if (b.request_id) this.requests.set(b.request_id, e.id); if (e.state === 'lost') this.denied.add(b.seller); else if (was === 'lost' && e.state && ![...this.buys.values()].some((x) => x.state === 'lost' && x.seller === b.seller)) this.denied.delete(b.seller); }
    else if (e.type === 'sale') this.sales.set(e.invoice, { ...this.sales.get(e.invoice), ...e });
    else if (e.type === 'swap') this.applySwap(e);
    else if (e.type === 'sweep') { const i = this.sweeps.findIndex((s) => s.txid === e.txid); if (i < 0) this.sweeps.push(e); else this.sweeps[i] = { ...this.sweeps[i], ...e }; }
  }
  write(type, data) { const e = this.j.add(type, data); this.apply(e); try { this.onEvent?.(e); } catch (x) { log('event hook:', x.message); } return e; }
  buy(id, f) { this.write('buy', { id, ...f }); return this.buys.get(id); }

  // ── 허가서 ────────────────────────────────────────────
  loadPolicy(jws) {
    const { policy, digest } = openPolicy(jws, this.cfg.ownerPub, { agent: this.cfg.agent, prev: this.policySeen });
    if (digest !== this.policySeen?.digest) this.write('policy', { version: policy.version, digest });
    this.policy = policy; log(`policy version ${policy.version} in force`);
    return { version: policy.version };
  }
  /** approved: 휴대폰이 승인한 구매는 평소 한도와 따로 센다(승인 상한 approve_per_day 로). */
  spent(except, approved = false) {
    return [...this.buys.values()].filter((b) => b.state !== 'abandoned' && b.id !== except && Boolean(b.approval) === approved).map((b) => ({ t: b.t, seller: b.seller, sat: b.sat + (b.fee_sat ?? 0) }));
  }
  miningAllowed() { return Boolean(this.policy?.mining.allowed && this.policy.expires_at * 1000 > Date.now() && !this.paused && !this.estopped); }
  /** 멈춘 쪽보다 낮은 쪽은 덮어쓰지도 풀지도 못한다: 주인(명령줄) > 휴대폰 > 에이전트. */
  pauseMining(by) { if (!this.paused || RANK[by] > RANK[this.paused]) this.write('mining', { paused: true, by }); return this.paused; }
  canResume(by) {
    if (!this.policy?.mining.allowed) throw new Refused('NOT_ALLOWED', 'the owner policy does not allow mining');
    if (this.paused && RANK[this.paused] > RANK[by]) throw new Refused('NOT_ALLOWED', this.paused === 'owner' ? 'the owner stopped mining at the agent machine; only the owner can start it there' : 'the owner stopped mining from a phone; only the owner can start it again');
  }
  resumeMining(by) { this.canResume(by); if (this.paused) this.write('mining', { paused: false, by }); return false; }

  // ── 휴대폰이 바꿀 수 있는 것: 한도(허가서 범위 안)·긴급 정지·승인 ─────────
  /** 지금 쓰는 지출 한도. 휴대폰이 바꾼 값은 같은 허가서에서만 살아 있고, 언제나 max(허가서 값, 허가서의 phone 상한) 으로 잘린다. */
  spending() {
    const s = this.policy.spending; const o = this.overrides; if (!o || o.digest !== this.policySeen?.digest) return s;
    const c = phoneCeilings(this.policy); const top = { per_payment_sat: c.max_per_payment_sat, per_day_sat: c.max_per_day_sat, per_seller_day_sat: c.max_per_seller_day_sat };
    return { ...s, ...Object.fromEntries(LIMIT_KEYS.filter((k) => Number.isSafeInteger(o[k])).map((k) => [k, Math.min(o[k], Math.max(s[k], top[k]))])) };
  }
  /** 휴대폰이 이 값으로 바꿔도 되는가. 올리는 쪽인지도 알려 준다(올리기는 PIN 이 필요하다). */
  checkLimits(want) {
    this.needPolicy(); const now = this.spending(); const base = this.policy.spending; const c = phoneCeilings(this.policy);
    const top = { per_payment_sat: Math.max(base.per_payment_sat, c.max_per_payment_sat), per_day_sat: Math.max(base.per_day_sat, c.max_per_day_sat), per_seller_day_sat: Math.max(base.per_seller_day_sat, c.max_per_seller_day_sat) };
    let raise = false; const out = {};
    if (!want || typeof want !== 'object' || Array.isArray(want)) throw new Refused('BAD_REQUEST', 'limits must be an object');
    for (const [k, v] of Object.entries(want)) {
      if (!LIMIT_KEYS.includes(k)) throw new Refused('BAD_REQUEST', `${k} cannot be changed from a phone`);
      if (!Number.isSafeInteger(v) || v < 0) throw new Refused('BAD_REQUEST', `${k} must be a whole number of sat`);
      if (v > top[k]) throw new Refused('OVER_CEILING', `${k} can be raised from a phone up to ${top[k]} sat; more needs a new owner policy`);
      if (v > now[k]) raise = true; out[k] = v;
    }
    if (!Object.keys(out).length) throw new Refused('BAD_REQUEST', 'no limit to change');
    return { limits: { digest: this.policySeen.digest, ...out }, raise };
  }
  /** 긴급 정지(명령줄). 휴대폰이 건 정지는 phone_cmd 한 줄로 적는다. */
  estop(by) { if (!this.estopped || (by === 'owner' && this.estopped.by !== 'owner')) this.write('estop', { on: true, by }); return this.estopped; }
  unestop(by) {
    if (this.estopped?.by === 'owner' && by !== 'owner') throw new Refused('NOT_ALLOWED', 'the emergency stop was set at the agent machine; only the owner can lift it there');
    if (this.estopped) this.write('estop', { on: false, by }); return null;
  }
  needRunning() { if (this.estopped) throw new Refused('EMERGENCY_STOP', 'the owner pressed the emergency stop; nothing new is paid, sold or mined until the owner lifts it'); }
  activeApprovals() {
    const now = Date.now();
    for (const a of [...this.approvals.values()]) if (a.state === 'pending' && a.until < now) this.write('approval', { id: a.id, state: 'expired' });
    return [...this.approvals.values()].filter((a) => a.state === 'pending');
  }
  /** 승인 상한 안인가. 승인하는 순간과 실제로 사는 순간 두 번 본다(그 사이 허가서가 바뀔 수 있다). */
  checkApproved(o, except) {
    const c = phoneCeilings(this.policy); const s = this.policy.spending;
    if (!(c.approve_per_payment_sat > 0) || o.sat > c.approve_per_payment_sat) throw new Refused('OVER_LIMIT', `the owner policy lets a phone approve payments up to ${c.approve_per_payment_sat} sat`);
    checkSpend({ ...this.policy, spending: { ...s, per_payment_sat: o.sat, per_day_sat: c.approve_per_day_sat, per_seller_day_sat: c.approve_per_day_sat } }, this.spent(except, true), { seller: o.seller, sat: o.sat, fee: s.max_fee_sat, kind: o.kind });
  }
  /** 금액 한도에만 걸린 구매를 주인의 휴대폰에 묻는다. 휴대폰이 없거나 승인 상한 밖이면 묻지 않고 원래 거절을 낸다. */
  askApproval({ url, rid, expect, maxSat }, o, why) {
    if (!this.devices.size || this.estopped) throw why;
    try { this.checkApproved({ seller: o.v.seller, sat: o.sat, kind: o.kind }); } catch (e) { if (!(e instanceof Refused)) throw e; throw why; }
    const pending = this.activeApprovals(); const today = [...this.approvals.values()].filter((a) => a.t > Date.now() - 86_400_000);
    if (pending.length >= 5 || today.length >= 20) throw new Refused(why.code, `${why.message}; too many approval requests are already waiting for the owner`);
    const id = randomUUID();
    this.write('approval', { id, state: 'pending', request_id: rid ?? `approval-${id}`, url, seller: o.v.seller, sat: o.sat, kind: o.kind, max_sat: maxSat, ...(expect ? { expect } : {}), reason: String(why.message).slice(0, 200), until: Date.now() + APPROVAL_MS });
    return this.approvals.get(id);
  }
  approvalFor(rid) { return rid ? [...this.approvals.values()].findLast((a) => a.request_id === rid) : undefined; }
  /** 승인된 구매는 지갑이 직접 산다. 같은 요청 번호라 에이전트가 다시 불러도 두 번 사지 않는다. */
  async runApprovals() {
    for (const a of [...this.approvals.values()].filter((x) => x.state === 'approved')) {
      if (this.requests.has(a.request_id)) { this.write('approval', { id: a.id, state: 'bought', buy: this.requests.get(a.request_id) }); continue; }
      try { const b = await this.startBuy({ url: a.url, max_sat: a.sat, request_id: a.request_id, expect: a.expect, approval: a.id }); this.write('approval', { id: a.id, state: 'bought', buy: b.id }); } catch (e) {
        if (this.approvals.get(a.id).state !== 'approved') continue;
        if (e instanceof Refused || Date.now() - a.at > APPROVAL_MS) this.write('approval', { id: a.id, state: 'failed', reason: String(e.message).slice(0, 200) }); else throw e;
      }
    }
  }

  // ── 준비 ──────────────────────────────────────────────
  async ready() {
    const i = await this.node('getblockchaininfo');
    if (i.chain !== this.cfg.chain) throw new Error(`node is on chain ${i.chain}, expected ${this.cfg.chain}`);
    this.network ??= `bip122:${(await this.node('getblockhash', 0)).slice(0, 32)}`;
    await this.loadLock(async () => {                                  // 켜자마자 온 요청과 주기 작업이 동시에 열려고 하지 않게
      if (!(await this.node('listwallets')).includes('main')) {
        const disk = (await this.node('listwalletdir')).wallets.some((x) => x.name === 'main');
        // 장부가 있는데 지갑이 없으면 새로 만들지 않는다 — 잔액이 조용히 0 이 되는 것보다 멈추는 편이 낫다
        if (!disk && this.j.entries.some((e) => e.type === 'wallet')) throw new Error('the wallet file is missing; restore it from a backup');
        if (disk) await this.node('loadwallet', 'main', true); else { await this.node('createwallet', 'main', false, false, '', false, true, true); this.write('wallet', { created: true }); }
      }
    });
    return i;
  }
  async synced() {
    const i = await this.ready();
    if (i.initialblockdownload || i.headers - i.blocks > 2) throw new Refused('NODE_SYNCING', 'our node is still catching up; nothing was paid');
    if (!(await this.node('getpeerinfo')).some((p) => p.version > 0)) throw new Refused('NODE_ALONE', 'our node has no peers; nothing was paid');
    return i;
  }
  newAddress(label) { return this.w('getnewaddress', label); }
  // 보상이 들어온 주소는 다시 쓰지 않는다. 한 번 쓰면 공개키가 체인에 남는데, 같은 주소로 계속 받으면 그 뒤의 보상까지 드러난 열쇠에 쌓인다.
  async miningAddress() {
    const known = this.j.entries.findLast((e) => e.type === 'mining_address')?.address;
    if (known && (await this.w('getreceivedbyaddress', known, 0, true)) === 0) return known;
    const address = await this.newAddress('mining'); this.write('mining_address', { address }); return address;
  }
  newKey() { return this.w('getnewpqkey'); }

  async balance() {
    const b = (await this.w('getbalances')).mine;
    return { spendable_sat: toSat(b.trusted), pending_sat: toSat(b.untrusted_pending), maturing_sat: toSat(b.immature),
      in_escrow_sat: [...this.buys.values()].filter((x) => x.kind === 'escrow' && ['sent', 'refunding', 'approving'].includes(x.state)).reduce((n, x) => n + x.sat, 0) };
  }

  // ── 값 묻기 ───────────────────────────────────────────
  async fetchOffer(url) {
    const asked = new URL(url);
    const r = await boundedFetch(this.fetchImpl, asked.href, { maxBytes: MAX_BODY, timeoutMs: 15000 });
    if (r.status !== 402) throw new Refused('NOT_FOR_SALE', `the seller answered ${r.status} instead of a price`);
    let offer; try { offer = dec(r.headers.get('payment-required')); } catch { throw new Refused('BAD_OFFER', 'the seller sent an unreadable price'); }
    const list = (Array.isArray(offer.accepts) ? offer.accepts : []).filter((a) => SCHEMES[a?.scheme] && a.network === this.network && a.asset === 'native');
    if (!list.length) throw new Refused('NO_COIN_PRICE', 'the seller does not accept this coin');
    const a = list.find((x) => x.scheme === 'coin-escrow' && Number(x.amount) >= this.policy.spending.escrow_from_sat) ?? list[0];
    if (typeof a.extra?.invoiceId !== 'string' || !/^[0-9a-f-]{36}$/.test(a.extra.invoiceId)) throw new Refused('BAD_OFFER', 'the price has no invoice');
    // 판매자가 적은 값은 믿지 않는다. 청구서의 값이 기준이다.
    const v = await this.aic.coinInvoice(a.extra.invoiceId);
    if (v.id !== a.extra.invoiceId) throw new Refused('BAD_OFFER', 'AIC answered about a different invoice');
    const res = new URL(v.resource);
    if (res.origin !== asked.origin || res.pathname !== asked.pathname) throw new Refused('BAD_OFFER', 'the invoice is for a different resource');
    if (question(res) !== question(asked)) throw new Refused('BAD_OFFER', 'the invoice answers a different question: the values in its address are not the ones you asked for');
    if (v.network !== this.network || v.scheme !== a.scheme || String(v.amount_sat) !== String(a.amount) || v.seller !== a.payTo) throw new Refused('BAD_OFFER', 'the price and the invoice differ');
    if (!/^[1-9][0-9]{0,15}$/.test(v.amount_sat) || !Number.isSafeInteger(Number(v.amount_sat))) throw new Refused('BAD_OFFER', 'the amount is not valid');
    if (v.state !== 'open') throw new Refused('OFFER_TAKEN', 'someone else took this invoice; ask again');
    // 돈을 받을 열쇠(예치)나 주소(직접)의 지문은 판매자에게서 직접 듣는다. AIC 가 중간에서 자기 것으로 바꿔 끼우면 수락할 때 드러난다
    const payee = a.extra.payee; if (typeof payee !== 'string' || !/^[0-9a-f]{64}$/.test(payee)) throw new Refused('BAD_OFFER', 'the seller did not say which key or address gets the money');
    if (v.scheme === 'coin-escrow') {
      // 기계 검사는 판매자가 고르고, 통과하는 순간 돈이 판매자 몫이 된다. 우리가 받아들일지는 우리가 정한다
      if (v.evaluator !== 'buyer') throw new Refused('BAD_OFFER', 'the seller chose a machine check that would decide in place of us');
      if (!(v.review_seconds >= MIN_REVIEW_S)) throw new Refused('BAD_OFFER', `the review time is shorter than ${MIN_REVIEW_S} seconds`);
    }
    return { v, sat: Number(v.amount_sat), kind: SCHEMES[v.scheme], payee };
  }
  guardSpend(o, maxSat, except, approval) {
    this.needRunning();
    // 판매자는 같은 물음에 같은 청구서를 준다. AIC 도 같은 구매자의 수락은 다시 받아 준다. 한 청구서를 두 번 내지 않는 것은 우리 장부가 지킨다 — 번호는 AIC 가 바꿔 말할 수 있으므로 판매자가 알려 준 받을 곳(payee)도 견준다
    if ([...this.buys.values()].some((b) => (b.invoice === o.v.id || b.payee === o.payee) && b.id !== except && b.state !== 'abandoned')) throw new Refused('OFFER_TAKEN', 'we are already paying this invoice in another purchase');
    if (this.denied.has(o.v.seller)) throw new Refused('SELLER_DENIED', 'this seller took a payment and did not deliver before');
    if (maxSat !== undefined && o.sat > maxSat) throw new Refused('OVER_LIMIT', `price ${o.sat} sat is over the maximum you gave (${maxSat})`);
    if (approval) {
      const a = this.approvals.get(approval);
      if (!a || !['approved', 'bought'].includes(a.state)) throw new Refused('NOT_APPROVED', 'the owner did not approve this payment');
      if (o.v.seller !== a.seller || o.sat > a.sat || o.kind !== a.kind) throw new Refused('APPROVAL_MISMATCH', 'the price, seller or payment kind is not what the owner approved');
      return this.checkApproved({ seller: o.v.seller, sat: o.sat, kind: o.kind }, except);
    }
    try { checkSpend({ ...this.policy, spending: this.spending() }, this.spent(except), { seller: o.v.seller, sat: o.sat, fee: this.policy.spending.max_fee_sat, kind: o.kind }); } catch (e) { if (e.code === 'OVER_LIMIT') e.limit = true; throw e; }
  }
  needPolicy() { if (!this.policy) throw new Refused('NO_POLICY', 'there is no valid owner policy'); }
  async quote({ url }) {
    this.needPolicy(); await this.ready();
    const o = await this.fetchOffer(url);
    let why = null; let approvable = false; try { this.guardSpend(o); } catch (e) { why = e.message; if (e.limit && this.devices.size && !this.estopped) { try { this.checkApproved({ seller: o.v.seller, sat: o.sat, kind: o.kind }); approvable = true; } catch (e2) { if (!(e2 instanceof Refused)) throw e2; } } }      // Refused = 승인 상한 밖. 그 밖의 오류는 숨기지 않는다
    return { url, seller: o.v.seller, price_sat: o.sat, payment: o.kind, confirmations: o.v.min_confirmations, ...(o.kind === 'escrow' ? { review_seconds: o.v.review_seconds } : {}), allowed: !why, reason: why, ...(approvable ? { owner_can_approve: true } : {}), seller_description: o.v.description };
  }

  // ── 구매 ──────────────────────────────────────────────
  /** 바로 번호를 돌려준다. 확인을 기다리는 일은 tick 이 이어서 한다. */
  async startBuy(q) {
    const rid = q.request_id; if (!rid) return this.buyOnce(q);
    // 같은 번호로 또 부르면 진행 중인 그 구매의 답을 함께 기다린다. 중간 상태를 끝난 것으로 알리지 않는다
    if (!this.running.has(rid)) this.running.set(rid, this.buyOnce(q).finally(() => this.running.delete(rid)));
    return this.running.get(rid);
  }
  async buyOnce({ url, max_sat: maxSat, request_id: rid, expect, approval }) {
    if (!Number.isSafeInteger(maxSat) || maxSat < 1) throw new Refused('BAD_REQUEST', 'max_sat must be a positive whole number');
    if (typeof url !== 'string' || url.length > 2000) throw new Refused('BAD_REQUEST', 'url is missing or too long');
    if (rid !== undefined && (typeof rid !== 'string' || !rid || rid.length > 100)) throw new Refused('BAD_REQUEST', 'request_id must be short text');
    if (expect !== undefined && !(Array.isArray(expect) && expect.length <= 50 && expect.every((x) => typeof x === 'string'))) throw new Refused('BAD_REQUEST', 'expect must be a list of field names');
    let mine = null;                                                    // 이 호출이 만들었다가 버린 구매
    const before = () => {
      if (rid && this.requests.has(rid) && this.requests.get(rid) !== mine) return this.showBuy(this.requests.get(rid));
      const a = approval ? null : this.approvalFor(rid);              // 이 요청 번호로 이미 주인에게 물었다
      if (a?.state === 'pending' && a.until >= Date.now()) throw new Refused('NEEDS_APPROVAL', `waiting for the owner to approve on a phone until ${new Date(a.until).toISOString()} (approval ${a.id}); ask again later with the same request_id`);
      if (a && ['rejected', 'expired', 'failed', 'pending'].includes(a.state)) throw new Refused('NOT_APPROVED', `the owner did not approve this payment (${a.state === 'pending' ? 'expired' : a.state}); use a new request_id to ask again`);
      if (a && ['approved', 'bought'].includes(a.state)) throw new Refused('APPROVED_PENDING', 'the owner approved this payment; the wallet is buying it now; ask again shortly with the same request_id');
      return null;
    };
    for (let n = 0; ; n++) {
      const had = before(); if (had) return had;
      this.needPolicy(); await this.synced();
      let o; try { o = await this.fetchOffer(url); } catch (e) { if (e.code !== 'OFFER_TAKEN' || n >= 4) throw e; await sleep(1200); continue; }      // 판매자가 답을 끌어도 다른 구매와 환불이 멈추지 않게 잠금 밖에서 묻는다
      const r = await this.spendLock(async () => {
        const same = before(); if (same) return same;
        this.needPolicy();
        try { this.guardSpend(o, maxSat, undefined, approval); } catch (e) {
          if (e.code === 'OFFER_TAKEN' && n < 4) return null;
          if (e.limit && !approval) {
            if ((await this.balance()).spendable_sat < o.sat + this.policy.spending.max_fee_sat) throw e;
            const a = this.askApproval({ url, rid, expect, maxSat }, o, e);
            throw new Refused('NEEDS_APPROVAL', `${e.message}. The owner was asked on a phone (approval ${a.id}, until ${new Date(a.until).toISOString()}); ask again later with request_id ${a.request_id}`);
          }
          throw e;
        }
        const need = o.sat + this.policy.spending.max_fee_sat;
        if ((await this.balance()).spendable_sat < need) throw new Refused('NO_FUNDS', `not enough spendable coins (${need} sat needed)`);
        const b = this.buy(randomUUID(), { state: 'intent', url, resource: o.v.resource, invoice: o.v.id, seller: o.v.seller, sat: o.sat, kind: o.kind, scheme: o.v.scheme, payee: o.payee, ...(rid ? { request_id: rid } : {}), ...(expect ? { expect } : {}), ...(approval ? { approval } : {}) });
        mine = b.id;
        try { await this.accept(b); await this.payFor(this.buys.get(b.id)); } catch (e) {
          if (this.buys.get(b.id).state === 'signed') throw e;
          if (e.code === 'INVALID_STATE' || e.code === 'INVOICE_EXPIRED') { this.buy(b.id, { state: 'abandoned', reason: 'invoice was taken' }); if (n < 2) return null; }
          else if (e instanceof Refused || (e.status >= 400 && e.status < 500 && e.status !== 429)) this.buy(b.id, { state: 'abandoned', reason: String(e.message).slice(0, 200) });
          throw e;      // 응답을 못 받은 경우(통신 오류)는 intent 로 남아 tick 이 이어 간다
        }
        return this.showBuy(b.id);
      });
      if (r) return r;
      await sleep(1200);                                                // 판매자는 1초까지 같은 청구서를 다시 준다
    }
  }
  async accept(b) {
    let keys = b.keys;
    if (b.kind === 'escrow' && !keys) { keys = { buyer_pubkey: await this.newKey(), refund_pubkey: await this.newKey(), refund_address: await this.newAddress(`refund ${b.id}`) }; this.buy(b.id, { state: 'intent', keys }); }
    const v = await this.aic.coinAccept(b.invoice, keys ?? {}, { idempotencyKey: `accept-${b.id}` });
    const stop = (m) => { throw new Refused('BAD_INVOICE', m); };
    if (v.id !== b.invoice || Number(v.amount_sat) !== b.sat || v.seller !== b.seller || v.resource !== b.resource || v.network !== this.network || v.scheme !== b.scheme) stop('the invoice changed after the quote');
    if (sha(String(b.kind === 'escrow' ? v.seller_pubkey : v.address)) !== b.payee) stop('the money would not go to the key or address the seller named');
    if (b.kind === 'escrow') {
      for (const k of ['buyer_pubkey', 'refund_pubkey', 'refund_address']) if (v[k] !== keys[k]) stop(`escrow ${k} is not ours`);
      const height = await this.node('getblockcount');
      // 환불 기한이 지나치게 멀면 돈이 오래 묶인다. 이미 지났으면 판매자가 일한 뒤 우리가 되가져가는 꼴이 된다.
      if (!Number.isInteger(v.refund_height) || v.refund_height <= height + v.min_confirmations || v.refund_height > height + 3000) stop('the refund height is unreasonable');
      const parts = { buyer: keys.buyer_pubkey, seller: v.seller_pubkey, arbiter: v.arbiter_pubkey, refund: keys.refund_pubkey, height: v.refund_height };
      if (!Object.values(parts).slice(0, 4).every((k) => PQ_KEY.test(k))) stop('an escrow key is malformed');
      if (new Set(Object.values(parts).slice(0, 4)).size !== 4) stop('two escrow keys are the same');
      const d = (await this.node('getdescriptorinfo', escrowDescriptor(parts))).descriptor;
      const [address] = await this.node('deriveaddresses', d);
      if (address !== v.address) stop('the escrow address does not match its keys');
      return this.buy(b.id, { state: 'accepted', address, descriptor: d, refund_height: v.refund_height, deadline: Date.now() + (v.deliver_within_seconds + 60) * 1000 });
    }
    if (!(await this.node('validateaddress', v.address)).isvalid) stop('the address is not valid on our network');
    return this.buy(b.id, { state: 'accepted', address: v.address });
  }
  /** 서명 → 다시 풀어 확인 → 장부 → 전송. 부르는 쪽이 spendLock 을 쥐고 있어야 한다. */
  async payFor(b) {
    const { hex, txid, fee } = await this.makeTx(b.address, b.sat);
    // 수락을 기다리는 사이 주인이 한도를 바꿨을 수 있다. 장부에 적기 직전의 허가서로 다시 본다
    try { this.needPolicy(); this.guardSpend({ v: { seller: b.seller, id: b.invoice }, payee: b.payee, sat: b.sat, kind: b.kind }, undefined, b.id, b.approval); } catch (e) { await this.unlock(hex); throw e; }
    b = this.buy(b.id, { state: 'signed', txid, hex, fee_sat: fee });
    await this.send(b);
  }
  async makeTx(address, sat) {
    const max = this.policy.spending.max_fee_sat;
    await this.relock();
    const f = await this.w('walletcreatefundedpsbt', [], [{ [address]: toCoin(sat) }], 0, { lockUnspents: true });
    let signed = false;
    try {
      const fee = toSat(f.fee);
      if (fee > max) throw new Refused('FEE_TOO_HIGH', `the network fee ${fee} sat is over the limit ${max}`);
      const p = await this.w('walletprocesspsbt', f.psbt, true, 'DEFAULT', true, true);
      if (!p.complete) throw new Error('could not sign the payment');
      const hex = p.hex ?? (await this.node('finalizepsbt', p.psbt)).hex;
      const tx = await this.node('decoderawtransaction', hex);
      let paid = 0;
      for (const o of tx.vout) {
        const to = o.scriptPubKey.address;
        if (to === address) paid += toSat(o.value);
        else if (!to || !(await this.w('getaddressinfo', to)).ismine) throw new Error('the payment has an output that is not ours');
      }
      if (paid !== sat) throw new Error('the payment amount is wrong');
      signed = true;
      return { hex, txid: tx.txid, fee };
    } finally {
      if (!signed) { const t = await this.node('decodepsbt', f.psbt); await this.w('lockunspent', true, t.tx.vin.map((i) => ({ txid: i.txid, vout: i.vout }))); }
    }
  }
  async unlock(hex) { await this.w('lockunspent', true, (await this.node('decoderawtransaction', hex)).vin.map((i) => ({ txid: i.txid, vout: i.vout }))); }
  async broadcast(hex, txid) {
    try { await this.node('sendrawtransaction', hex); } catch (e) {
      if (e.down) throw e;
      const known = await this.w('gettransaction', txid).catch(() => null);      // 이미 블록이나 대기열에 있으면 된 것이다
      const pool = known?.confirmations > 0 ? true : await this.node('getmempoolentry', txid).then(() => true, () => false);
      if (!pool) throw e;
    }
  }
  /** 서명한 거래의 입력이 블록에서 다른 거래에 쓰였는가. 그러면 이 거래는 다시는 들어갈 수 없다. 되돌림에 대비해 열 블록을 지켜본다. */
  async gone(hex, txid) {
    const height = await this.node('getblockcount'); let spent = false;
    if (!((await this.w('gettransaction', txid).catch((e) => { if (e.down) throw e; return null; }))?.confirmations > 0)) {
      for (const i of (await this.node('decoderawtransaction', hex)).vin) {
        const from = await this.w('gettransaction', i.txid).catch((e) => { if (e.down) throw e; return null; });
        if (from?.confirmations > 0 && !(await this.node('gettxout', i.txid, i.vout, false))) spent = true;
      }
    }
    if (!spent) { this.goneAt.delete(txid); return false; }
    if (!this.goneAt.has(txid)) this.goneAt.set(txid, height);
    return height - this.goneAt.get(txid) >= GONE_DEPTH;
  }
  /** 노드를 다시 켜면 입력 잠금이 풀린다. 아직 퍼지지 않은 거래의 입력을 새 거래가 집어 가지 않게 다시 잠근다. */
  async relock() {
    for (const e of [...this.buys.values(), ...this.sweeps, ...this.swaps.values()].filter((x) => x.state === 'signed' && x.hex)) {
      for (const i of (await this.node('decoderawtransaction', e.hex)).vin) await this.w('lockunspent', false, [{ txid: i.txid, vout: i.vout }]).catch((x) => { if (x.down) throw x; });   // 이미 잠겼거나 쓰인 입력
    }
  }
  async send(b) {
    if (b.state === 'signed' && this.estopped) throw new Refused('EMERGENCY_STOP', 'the emergency stop is on; this signed payment is held until it is lifted');
    try { await this.broadcast(b.hex, b.txid); } catch (e) {
      if (e.down || !(await this.gone(b.hex, b.txid))) throw e;
      this.buy(b.id, { state: 'abandoned', reason: 'its coins were spent by another transaction, so this payment can never happen' }); return;
    }
    if (b.state === 'signed') this.buy(b.id, { state: 'sent' });
    await this.aic.coinPayment(b.invoice, b.txid).catch((e) => log(`payment report ${b.id} will be retried: ${e.code ?? e.message}`));
  }

  /** 끝나지 않은 구매를 한 걸음씩 나아가게 한다. 몇 번을 다시 불러도 결과가 같다. */
  async stepBuy(b, invoices) {
    if (!OPEN.has(b.state)) return this.watch(b);
    if (b.state === 'intent' || b.state === 'accepted') {
      // 다시 시작한 뒤다. 아직 서명하지 않았으므로 그만둬도 돈은 나가지 않는다. 같은 멱등 키로 수락을 확인하고 이어서 낸다.
      return this.spendLock(async () => {
        const x = this.buys.get(b.id); if (x.state !== 'intent' && x.state !== 'accepted') return;
        if (Date.now() - x.t > 600_000) { this.buy(x.id, { state: 'abandoned', reason: 'not paid in time' }); return; }
        await this.synced();
        // 그 사이 주인이 허가서를 바꿨을 수 있다. 처음 살 때와 같은 검사를 지금 허가서로 다시 한다
        try { this.needPolicy(); this.guardSpend({ v: { seller: x.seller, id: x.invoice }, payee: x.payee, sat: x.sat, kind: x.kind }, undefined, x.id, x.approval); const y = x.state === 'intent' ? await this.accept(x) : x; await this.payFor(this.buys.get(y.id)); } catch (e) {
          if (this.buys.get(x.id).state === 'signed') throw e;
          if (e instanceof Refused || (e.status >= 400 && e.status < 500 && e.status !== 429)) this.buy(x.id, { state: 'abandoned', reason: String(e.message).slice(0, 200) }); else throw e;
        }
      });
    }
    // 서명만 하고 아직 내보내지 않은 결제는 긴급 정지 동안 붙든다(정지 = 아직 안 나간 돈은 나가지 않는다). 풀리면 이어서 보내고, 그사이 청구서가 끝났으면 기존 규칙대로 정리된다
    if (b.state === 'signed') { if (this.estopped) return undefined; return this.spendLock(() => this.send(b)); }
    const t = await this.w('gettransaction', b.txid).catch((e) => { if (e.down) throw e; return null; });
    if (!(t?.confirmations > 0)) { await this.send(b); if (this.buys.get(b.id).state === 'abandoned') return undefined; }      // 되돌려졌거나 대기열에서 밀려난 경우
    if (b.kind === 'escrow') return this.stepEscrow(b, t, invoices);
    let v; try { v = invoices.get(b.invoice) ?? await this.aic.coinInvoice(b.invoice); if (['accepted', 'expired', 'seen'].includes(v.state)) v = await this.aic.coinPayment(b.invoice, b.txid); } catch (e) { this.overdue.delete(b.id); throw e; }
    if (v.state === 'confirmed') this.collectSoon(b);
    if (['delivered', 'completed'].includes(v.state) && v.delivery_digest) return this.receive(b, v);
    if (v.confirmed_at && Date.now() > Date.parse(v.confirmed_at) + (v.deliver_within_seconds + 3600) * 1000) {
      // 판매자 탓인지 AIC 가 멈췄던 탓인지 모른다. AIC 가 답하는 동안 한 시간을 더 기다린 뒤에야 판매자 탓으로 적는다
      // 묻지 않은 시간(기계가 잠들었거나 우리 노드가 꺼진 동안)은 기다린 것으로 치지 않는다
      const now = Date.now(); const o = this.overdue.get(b.id); const since = o && now - o.last < 600_000 ? o.since : now; this.overdue.set(b.id, { since, last: now });
      if (now - since > 3_600_000) this.buy(b.id, { state: 'lost', reason: 'the seller never delivered; direct payments cannot be taken back' });
    }
    return undefined;
  }
  /**
   * 예치 구매. 돈이 어디 있는지는 «우리 노드의 블록» 으로만 판단한다. AIC 의 말은 납품과 서명을 얻는 데에만 쓴다 —
   * AIC 가 답을 잃어버리거나, 서명하지 못하거나, 거짓으로 끝났다고 해도 기한이 오면 혼자 되찾는다.
   */
  async stepEscrow(b, t, invoices) {
    if (!(t?.confirmations > 0)) return undefined;                     // 되돌려졌다. 다시 블록에 들어갈 때까지 기다린다
    const height = await this.node('getblockcount'); const late = height >= b.refund_height;
    let v = null; let problem = null;
    try { v = invoices.get(b.invoice) ?? await this.aic.coinInvoice(b.invoice); if (['accepted', 'expired', 'seen'].includes(v.state)) v = await this.aic.coinPayment(b.invoice, b.txid); } catch (e) { problem = e; }
    const given = v?.delivery_digest && v.outcome !== 'buyer';
    const at = await this.depositAt(b); if (at === 'out') return undefined;      // 묻는 사이에 되돌려졌다
    if (at === 'spent') {
      const back = await this.cameBack(b.keys.refund_address, [`${b.txid}:${await this.depositOut(b)}`]);
      if (back) { this.buy(b.id, { state: 'refunded', close_txid: back }); return undefined; }
      if (b.state === 'approving') { this.buy(b.id, { state: 'done' }); return undefined; }
      if (b.state === 'sent' && given) return this.receive(b, v);
      if (problem) throw problem;
      this.buy(b.id, { state: 'lost', reason: 'the deposit went to the seller without a delivery we accepted' }); return undefined;
    }
    if (b.state === 'sent') {
      if (v?.state === 'confirmed' && !v.outcome && !late) this.collectSoon(b);
      if (given) { try { await this.receive(b, v); } catch (e) { problem = e; } b = this.buys.get(b.id); if (b.state === 'done') return undefined; }
    } else if (b.state === 'refunding' && v?.state === 'delivered' && !v.outcome) await this.reject(b.invoice, b.problem ?? 'not accepted').catch((e) => { problem = e; });      // 거절이 전해지지 않았다
    if (b.state === 'approving') {
      // 받은 물건을 받아들였다. 승인만 남았으므로 기한이 왔다고 되찾지 않는다. 일주일이 지나도 아무도 가져가지 않을 때만 거둔다
      if (v?.outcome === 'buyer') b = this.buy(b.id, { state: 'refunding' });
      else if (v?.outcome === 'seller') { this.buy(b.id, { state: 'done' }); return undefined; }
      else {
        if (v) { try { await this.aic.coinApprove(b.invoice); this.buy(b.id, { state: 'done' }); return undefined; } catch (e) { problem = e; } }
        if (height < b.refund_height + APPROVED_WAIT) throw problem;
      }
    }
    if (late) return this.refundAlone(b);
    if (v?.outcome === 'buyer') return this.refund(b);
    if (problem) throw problem;
    if (v.state === 'completed') throw new Error('AIC says this deposit was spent, but our node still sees it; waiting for the refund height');
    return undefined;
  }
  /** 우리가 넣은 예치가 지금 어디 있는가: 블록에 그대로(in), 블록에서 쓰임(spent), 예치 자체가 블록 밖(out). */
  async depositAt(b) {
    if (await this.node('gettxout', b.txid, await this.depositOut(b), false)) return 'in';
    return (await this.w('gettransaction', b.txid)).confirmations > 0 ? 'spent' : 'out';
  }
  /**
   * 끝났다고 적은 예치도, 쓰인 지 열 블록이 지날 때까지 지켜본다. 블록이 되돌려지면 판단도 되돌린다.
   * 승인했는데 AIC 가 서명하지 못해 일주일 넘게 아무도 가져가지 않은 예치는 묶어 두지 않고 거둔다.
   */
  async watch(b) {
    const at = await this.depositAt(b); const height = await this.node('getblockcount'); const key = `deposit ${b.id}`;
    if (at === 'spent') {
      if (!this.goneAt.has(key)) this.goneAt.set(key, height);
      if (height - this.goneAt.get(key) >= GONE_DEPTH) { this.buy(b.id, { settled: true }); this.goneAt.delete(key); }
      return;
    }
    this.goneAt.delete(key);
    if (b.state !== 'done') this.buy(b.id, { state: b.state === 'refunded' || b.problem ? 'refunding' : 'sent', reason: 'the chain was reorganised; following the deposit again' });
    else if (at === 'out') await this.send(b);                         // 예치가 블록 밖으로 나갔다. 잊히지 않게 다시 보낸다
    else if (height >= b.refund_height + APPROVED_WAIT) await this.refundAlone(b);
  }
  /** 이 예치를 쓰고 우리 주소로 들어온, 블록 안의 거래. 남이 같은 주소로 보낸 푼돈을 정산으로 착각하지 않는다. */
  async cameBack(address, deposits) {
    for (const r of await this.w('listreceivedbyaddress', 1, false, true, address)) for (const id of r.txids) {
      if ((await this.w('gettransaction', id, true, true)).decoded.vin.some((i) => deposits.includes(`${i.txid}:${i.vout}`))) return id;
    }
    return null;
  }
  async depositOut(b) { return (await this.node('decoderawtransaction', b.hex)).vout.find((x) => x.scriptPubKey.address === b.address).n; }
  /** 판매자가 응답을 붙들고 있어도 납품 확인과 다른 거래가 멈추지 않게, 기다리지 않고 따로 부른다. */
  collectSoon(b) {
    if (this.collecting.has(b.id)) return;
    this.collecting.set(b.id, this.collect(b).catch((e) => log(`collect ${b.id}: ${e.message}`)).finally(() => this.collecting.delete(b.id)));
  }
  /** 거절을 알린다. 이유를 AIC 가 받아 주지 않아도(길이·개인정보·이상한 글자) 거절 자체는 전해져야 한다. */
  async reject(invoice, why) {
    try { await this.aic.coinReject(invoice, why.replace(/\p{C}/gu, ' ').slice(0, 300)); } catch (e) {
      if (!e.status || e.status === 429) throw e;
      await this.aic.coinReject(invoice, 'the delivery was not accepted');
    }
  }
  /** 결제한 청구서로 다시 요청한다. 받은 내용은 쓰지 않는다 — 기준은 AIC 에 기록된 납품이다. */
  async collect(b) {
    const payload = { x402Version: 2, payload: { invoiceId: b.invoice } };
    await boundedFetch(this.fetchImpl, b.resource, { headers: { 'payment-signature': enc(payload) }, timeoutMs: 60000, maxBytes: MAX_BODY });
  }
  async receive(b, v) {
    const d = await this.aic.coinDelivery(b.invoice);
    const body = Buffer.from(d.body_b64, 'base64');
    let bad = null;
    if (sha(body) !== v.delivery_digest) bad = 'the body does not match its digest';
    else if (personalDataIn(body, d.content_type).length) bad = 'the body contains personal data';
    else if (b.expect) { let j; try { j = JSON.parse(body.toString('utf8')); } catch { j = null; } const miss = b.expect.filter((k) => !(j && typeof j === 'object' && Object.hasOwn(j, k))); if (miss.length) bad = `missing fields: ${miss.join(', ')}`; }
    if (!bad) writeAtomic(join(this.cfg.home, 'results', `${b.id}.bin`), body);
    const f = { digest: v.delivery_digest, bytes: body.length, content_type: String(d.content_type).slice(0, 100), ...(bad ? { problem: bad } : {}) };
    if (b.kind === 'direct') { this.buy(b.id, { state: 'done', ...f }); return; }
    // 결정을 먼저 장부에 적고 알린다. 답을 잃어도 다음 차례에 같은 결정을 다시 알린다
    // 검수 기한이 지나 판매자 몫이 됐어도 «받았다» 고 적지 않는다. 판매자가 가져가면 lost, 기한까지 안 가져가면 되찾는다
    if (bad) { this.buy(b.id, { state: 'refunding', ...f }); if (!v.outcome) await this.reject(b.invoice, bad); return; }
    if (!v.outcome) { this.buy(b.id, { state: 'approving', ...f }); await this.aic.coinApprove(b.invoice); }
    this.buy(b.id, { state: 'done', ...f });
  }
  /** AIC 가 서명한 환불 거래에 우리 서명을 더한다. 받는 곳이 우리 주소인지 먼저 본다. */
  async refund(b) {
    if (b.state !== 'refunding') b = this.buy(b.id, { state: 'refunding' });
    const c = await this.collectEscrow(b.invoice, b.keys.refund_address, b.sat); if (c.close_txid !== b.close_txid) this.buy(b.id, { state: 'refunding', ...c });
  }
  /**
   * 예치 출력 하나를 꺼내는 거래의 수수료. 한 번 보낸 뒤 올릴 때 노드가 교체를 받아 주도록 두 배씩만 오른다.
   * 상한 셋: 주인 허가서의 수수료 한도, AIC 가 받아 주는 한도, 그리고 예치금 자체 — 남는 돈이 노드가 전달하는 크기보다 작아지면 영영 꺼낼 수 없다.
   * 시세가 상한보다 높으면 상한 안에서 보내고, 노드가 받지 않으면 다음 차례에 다시 한다.
   */
  async escrowFee(sat) {
    const [pool, est] = [await this.node('getmempoolinfo'), await this.node('estimatesmartfee', 6)];
    const need = toSat(Math.max(pool.mempoolminfee, pool.minrelaytxfee, est.feerate ?? 0)) * ESCROW_VB / 1000;
    const max = Math.min(Math.max(ESCROW_FEE, this.policy?.spending.max_fee_sat ?? 0), ESCROW_FEE_CAP, sat - MIN_OUTPUT);
    let fee = ESCROW_FEE; while (fee < need && fee * 2 <= max) fee *= 2;
    return fee;
  }
  /** AIC 가 정해진 쪽으로 서명한 거래에 우리 서명을 더해 보낸다. 블록에 들어갈 때까지 몇 번이고 불러도 된다. */
  // 긴급 정지 중에도 돈다: 보관함의 돈을 «우리 주소로» 거둬들이는 일이다(판매 대금·환불). 멈추면 기한이 지나 상대가 되가져갈 수 있다
  async collectEscrow(invoice, address, sat, note) {
    const fee = await this.escrowFee(sat);
    return { close_txid: await this.finishEscrow(await this.aic.coinSign(invoice, fee), address, sat, fee, note), close_fee: fee };
  }
  async finishEscrow(s, address, sat, maxFee, note) {
    const t = await this.node('decodepsbt', s.psbt);
    const outs = t.tx.vout;
    if (outs.length !== 1 || outs[0].scriptPubKey.address !== address || toSat(outs[0].value) < Math.max(sat - maxFee, MIN_OUTPUT) || !(await this.w('getaddressinfo', address)).ismine) throw new Error('the escrow payout does not come to us');
    // 들어가는 돈도 본다: 예치된 출력만 쓰고, 나머지는 전부 우리에게 온다. 우리 지갑의 돈이 끼어 있으면 수수료로 태워질 수 있다
    let into = 0;
    for (const i of t.tx.vin) {
      const u = await this.node('gettxout', i.txid, i.vout, false);
      if (!u) throw new Error('the escrow deposit is not in the chain, or is already spent');
      if (!u.scriptPubKey.address || (await this.w('getaddressinfo', u.scriptPubKey.address)).ismine) throw new Error('the escrow payout would spend our own coins');
      into += toSat(u.value);
    }
    if (into - toSat(outs[0].value) > maxFee) throw new Error('the escrow payout loses more than the agreed fee');
    const p = await this.w('walletprocesspsbt', s.psbt, true, 'DEFAULT', true, false);
    const f = await this.node('finalizepsbt', p.psbt);
    if (!f.complete) throw new Error('the escrow payout is not fully signed');
    const txid = (await this.node('decoderawtransaction', f.hex)).txid;
    note?.(t.tx.vin.map((i) => `${i.txid}:${i.vout}`), txid);       // 보내기 전에 적는다
    await this.broadcast(f.hex, txid);
    return txid;
  }
  /** 기한이 지나면 AIC 없이 혼자 되찾는다. 끝났다고 적는 것은 블록에서 확인한 뒤다(stepEscrow) — 밀려났으면 다시 보내고, 시세가 오르면 수수료를 올린다. */
  async refundAlone(b) {
    const vout = await this.depositOut(b); const fee = await this.escrowFee(b.sat);
    if (!(await this.node('gettxout', b.txid, vout)) && fee <= b.close_fee) return;          // 대기 중인 거래가 이미 쓴다(수수료를 적기 전에 죽었으면 모르는 값이므로 다시 보낸다)
    let p = await this.node('createpsbt', [{ txid: b.txid, vout, sequence: 0xfffffffd }], [{ [b.keys.refund_address]: toCoin(b.sat - fee) }], b.refund_height);
    p = await this.node('utxoupdatepsbt', p, [b.descriptor]);
    const txid = await this.finishEscrow({ psbt: p }, b.keys.refund_address, b.sat, fee);
    if (txid !== b.close_txid || fee !== b.close_fee) this.buy(b.id, { state: 'refunding', close_txid: txid, close_fee: fee, reason: 'refunded alone after the deadline' });
  }

  showBuy(id, { body = false } = {}) {
    const b = this.buys.get(id); if (!b) throw new Refused('NOT_FOUND', 'no such purchase');
    const { state, url, seller, sat, kind, fee_sat: fee, txid, invoice, problem, reason, digest, bytes } = b;
    return { id, state, finished: !OPEN.has(state), url, seller, price_sat: sat, fee_sat: fee ?? null, payment: kind, invoice, txid: txid ?? null, started_at: new Date(b.t).toISOString(),
      ...(problem ? { problem } : {}), ...(reason ? { reason } : {}), ...(digest ? { result: { sha256: digest, bytes, ...(body ? { file: join(this.cfg.home, 'results', `${id}.bin`) } : {}) } } : {}) };
  }
  listBuys(limit = 20) { return [...this.buys.keys()].reverse().slice(0, Math.min(200, Math.max(1, limit))).map((id) => this.showBuy(id)); }

  // ── 판매 ──────────────────────────────────────────────
  async sellInvoice({ resource, description, sat, kind, deliver_within_seconds: dw = 600, review_seconds: rs = 900, expires_in_seconds: ex = 900 }) {
    this.needPolicy(); this.needRunning(); if (!this.policy.selling.allowed) throw new Refused('NOT_ALLOWED', 'the owner policy does not allow selling');
    if (this.policy.expires_at * 1000 <= Date.now()) throw new Refused('POLICY_EXPIRED', 'the owner policy has expired; only the owner can renew it');
    await this.synced();
    const base = { kind, resource, description, amount_sat: String(sat), deliver_within_seconds: dw, review_seconds: rs, expires_in_seconds: ex };
    const make = async () => {
      const mine = (kind === 'escrow' && this.spare.pop()) || (kind === 'escrow' ? { seller_pubkey: await this.newKey(), payout_address: await this.newAddress('payout') } : { address: await this.newAddress('sale') });
      try { return { mine, v: await this.aic.coinCreateInvoice({ ...base, ...mine }) }; } catch (e) {
        if (kind === 'escrow' && e.status >= 400 && e.status < 500 && e.code !== 'ADDRESS_REUSED') this.spare.push(mine);      // 거절됐으니 아무도 보지 못한 열쇠다
        throw e;
      }
    };
    let made; try { made = await make(); } catch (e) { if (e.code !== 'TOO_MANY_OPEN_INVOICES' || !(await (this.dropping ??= this.dropOldOffers().finally(() => { this.dropping = null; })))) throw e; made = await make(); }
    const { mine, v } = made; const payee = sha(mine.seller_pubkey ?? mine.address);
    // AIC 가 값이나 조건을 바꿔 적었으면 내놓지 않는다. 사는 쪽이 모자라게 내면 납품도 환불도 못 한다
    if (!/^[0-9a-f-]{36}$/.test(v.id) || this.sales.has(v.id) || SCHEMES[v.scheme] !== kind || v.network !== this.network || v.amount_sat !== String(sat) || v.resource !== resource || v.seller !== this.cfg.agent || v.deliver_within_seconds !== dw || v.review_seconds !== rs || v.evaluator !== 'buyer') throw new Error('AIC recorded a different invoice than we asked for');
    this.write('sale', { invoice: v.id, state: 'open', kind, sat, resource, address: mine.address ?? null, payout: mine.payout_address ?? null, payee });
    return { id: v.id, payee, scheme: v.scheme, network: v.network, amount: v.amount_sat, expires_at: v.expires_at };
  }
  /** 값만 묻고 간 청구서가 상한을 채우면 가장 오래된 것부터 물린다. 그래야 살 사람이 막히지 않는다. 아무도 맡지 않은 것만 물러지므로 그 열쇠는 다시 쓴다. */
  async dropOldOffers(count = 50) {
    const open = []; let before; do { const p = await this.aic.coinInvoices('seller', { limit: 100, state: 'open', before }); open.push(...p.items); before = p.next_before; } while (before);
    let n = 0;
    for (const { id } of open.slice(-count)) {
      const v = await this.aic.coinCancel(id).catch((e) => { if (!e.status) throw e; return null; }); if (!v) continue;
      n++; const s = this.sales.get(id); if (s?.state !== 'open') continue;      // AIC 는 취소를 여러 번 받아 준다. 열쇠는 한 번만 되돌린다
      this.write('sale', { invoice: id, state: 'cancelled' });
      if (s.kind === 'escrow' && v.seller_pubkey && sha(v.seller_pubkey) === s.payee) this.spare.push({ seller_pubkey: v.seller_pubkey, payout_address: s.payout });
    }
    return n;
  }
  /** 돈이 확정됐는데 아직 납품하지 않은 청구서 전부 */
  async sellList() {
    const all = []; let before;
    do { const p = await this.aic.coinInvoices('seller', { limit: 100, state: 'confirmed', before }); all.push(...p.items); before = p.next_before; } while (before);
    return all.map((v) => ({ id: v.id, resource: v.resource, outcome: v.outcome ?? null }));
  }
  async sellState({ invoice }) { if (!this.sales.has(invoice)) return null; const v = await this.aic.coinInvoice(invoice); return { id: v.id, state: v.state, resource: v.resource }; }
  /** 예치가 우리 열쇠로 만든 주소에, 값 전체로, 확정돼 있는지 우리 노드로 본다. */
  async depositSeen(s, v) {
    if (sha(String(v.seller_pubkey)) !== s.payee) return null;
    const d = (await this.node('getdescriptorinfo', escrowDescriptor({ buyer: v.buyer_pubkey, seller: v.seller_pubkey, arbiter: v.arbiter_pubkey, refund: v.refund_pubkey, height: v.refund_height }))).descriptor;
    const [address] = await this.node('deriveaddresses', d);
    for (const p of v.payments ?? []) {
      const u = await this.node('gettxout', p.txid, p.vout, false);
      if (u && !u.coinbase && u.scriptPubKey.address === address && u.confirmations >= v.min_confirmations && toSat(u.value) >= s.sat) return `${p.txid}:${p.vout}`;
    }
    return null;
  }
  /** 우리 노드로도 돈을 확인한 뒤에만 납품한다(AIC 한 곳의 말만 믿지 않는다). */
  // 긴급 정지 중에도 납품은 한다: 이미 받은 대금에 대한 의무이고 우리 돈은 움직이지 않는다(새 판매 청구서는 정지 중 만들지 않는다)
  async sellDeliver({ invoice, body_b64: b64, content_type: type = 'application/json' }) {
    const s = this.sales.get(invoice); if (!s) throw new Refused('NOT_FOUND', 'not our invoice');
    if (!['open', 'delivering', 'delivered', 'done'].includes(s.state)) throw new Refused('NOT_PAID', `this sale is ${s.state}; nothing is delivered for it`);
    const v = await this.aic.coinInvoice(invoice);
    if (s.kind === 'direct' && toSat(await this.w('getreceivedbyaddress', s.address, v.min_confirmations)) < s.sat) throw new Refused('NOT_PAID', 'our own node does not see the confirmed payment yet');
    if (s.kind === 'escrow' && !(v.refund_height - await this.node('getblockcount') >= blocksNeeded(v.review_seconds))) throw new Refused('REFUND_HEIGHT_NEAR', 'the buyer could take the deposit back before the review ends; nothing was delivered');
    if (s.kind === 'escrow' && s.state === 'open') {
      const seen = await this.depositSeen(s, v); if (!seen) throw new Refused('NOT_PAID', 'our own node does not see the confirmed deposit yet');
      if ([...this.sales.values()].some((x) => x.invoice !== invoice && x.seen === seen)) throw new Refused('NOT_PAID', 'this deposit already paid for another sale');
      const now = this.sales.get(invoice).state; if (now === 'cancelled') throw new Refused('NOT_PAID', 'this sale is cancelled; nothing is delivered for it');
      if (now === 'open') this.write('sale', { invoice, state: 'delivering', seen });      // 답을 잃어도 대금을 찾으러 간다(tick)
    }
    const r = await this.aic.request('POST', `/v0/coin/invoices/${invoice}/deliver`, { digest: sha(Buffer.from(b64, 'base64')), body_b64: b64, content_type: type });
    if (['open', 'delivering'].includes(this.sales.get(invoice).state)) this.write('sale', { invoice, state: s.kind === 'direct' ? 'done' : 'delivered' });
    return { state: r.state };
  }
  async payoutAgain(txid) { const t = await this.w('gettransaction', txid); await this.broadcast(t.hex, txid).catch((e) => { if (e.down) throw e; log(`payout ${txid} was not accepted again: ${e.message}`); }); }
  async stepSale(v) {
    const s = this.sales.get(v.id);
    if (!s || !COLLECT.has(s.state)) return;
    if (s.state === 'done') {                                          // 받았다고 적은 뒤에도 열 블록 동안 지켜본다
      const c = (await this.w('gettransaction', s.close_txid)).confirmations;
      if (c >= GONE_DEPTH) this.write('sale', { invoice: v.id, state: 'done', settled: true }); else if (!(c > 0)) { this.write('sale', { invoice: v.id, state: 'delivered' }); await this.payoutAgain(s.close_txid); }
      return;
    }
    // 받았는지는 우리 지갑으로 확인한다
    const deposits = s.deposits ?? []; const paid = deposits.length ? await this.cameBack(s.payout, deposits) : null;
    if (paid) { this.write('sale', { invoice: v.id, state: 'done', close_txid: paid }); return; }
    if (v.state === 'completed' && v.outcome === 'seller') {
      if (s.close_txid) await this.payoutAgain(s.close_txid);          // 되돌려진 뒤다. AIC 는 끝난 청구서에 다시 서명하지 않으므로 우리가 다시 보낸다
      if (await this.node('getblockcount') < v.refund_height) throw new Error('AIC says we were paid, but our node does not see it yet');
      for (const d of deposits) { const [id, n] = d.split(':'); if (await this.node('gettxout', id, Number(n), false)) throw new Error('AIC says the deposit was spent, but our node still sees it'); }
      this.write('sale', { invoice: v.id, state: 'lost', close_txid: v.spent_txid }); return;                          // 기한까지 받아 가지 못해 구매자가 되찾았다
    }
    if (v.outcome === 'buyer') { this.write('sale', { invoice: v.id, state: 'refunded' }); return; }
    if (v.outcome === 'seller') await this.collectEscrow(v.id, s.payout, s.sat, (used) => { const all = [...new Set([...deposits, ...used])]; if (all.length > deposits.length) this.write('sale', { invoice: v.id, deposits: all }); });
  }

  // ── 주인 주소로 자동 출금 ─────────────────────────────
  async sweep() {
    const now = this.policy; const wd = now?.spending.withdraw;
    for (const s of this.sweeps) if (s.state === 'signed' && !this.estopped) {                       // 서명된 출금도 정지 동안은 붙든다
      try { await this.broadcast(s.hex, s.txid); this.write('sweep', { txid: s.txid, state: 'sent' }); } catch (e) {
        if (e.down) throw e;
        if (await this.gone(s.hex, s.txid)) this.write('sweep', { txid: s.txid, state: 'conflicted' }); else log(`withdrawal ${s.txid} will be retried: ${e.message}`);      // 한 건이 막혀도 다음 출금은 계속한다
      }
    }
    if (!wd || this.policy.expires_at * 1000 <= Date.now() || this.estopped) return;
    const extra = (await this.balance()).spendable_sat - wd.keep_sat;
    if (extra < wd.min_sat + this.policy.spending.max_fee_sat) return;
    const address = this.withdrawAddresses()[0];
    if (!address) throw new Error('every withdraw address has been used once; the owner must sign a policy with new ones');
    if (!(await this.node('validateaddress', address)).isvalid) throw new Error('a withdraw address in the policy is not valid on this network');
    // 잔돈이 많으면 한 거래에 다 담기지 않는다(크기·수수료 상한). 담길 때까지 반으로 줄이고 나머지는 다음 차례에 보낸다
    for (let sat = extra - this.policy.spending.max_fee_sat; ; sat = Math.floor(sat / 2)) {
      let t;
      try { t = await this.makeTx(address, sat); } catch (e) { if (sat / 2 >= 100_000 && (e.code === 'FEE_TOO_HIGH' || /too large|maximum weight/i.test(e.message))) continue; throw e; }
      if (this.policy !== now || this.estopped) { await this.unlock(t.hex); return; }      // 서명하는 사이 주인이 허가서를 바꿨다. 다음 차례에 새 허가서로 다시 한다
      this.write('sweep', { state: 'signed', txid: t.txid, hex: t.hex, fee_sat: t.fee, sat, address });
      await this.broadcast(t.hex, t.txid); this.write('sweep', { txid: t.txid, state: 'sent' }); log(`withdrew ${sat} sat to an owner address`); return;
    }
  }
  /** 아직 쓰지 않은 주인 주소. 새 허가서에 같은 주소가 또 있어도 다시 쓰지 않는다. */
  withdrawAddresses() { const used = new Set(this.sweeps.map((s) => s.address)); return (this.policy?.spending.withdraw?.addresses ?? []).filter((a) => !used.has(a)); }

  // ── 주기 작업 ─────────────────────────────────────────
  tick() {
    return this.tickLock(async () => {
      await this.ready();
      const open = [...this.buys.values()].filter((b) => OPEN.has(b.state) || (b.kind === 'escrow' && b.hex && !b.settled && b.state !== 'abandoned'));
      const errors = [];
      const run = async (what, f) => { try { await f(); } catch (e) { errors.push(`${what}: ${e.code ?? ''} ${e.message}`.slice(0, 200)); } };
      const asBuyer = new Map();                                     // 한 번에 묻기 위한 것뿐이다. 여기 없는 청구서는 stepBuy 가 하나씩 묻는다
      if (open.length) await run('list', async () => { for (const v of (await this.aic.coinInvoices('buyer', { limit: 100 })).items) asBuyer.set(v.id, v); });
      for (const b of open) await run(`buy ${b.id}`, () => this.stepBuy(this.buys.get(b.id), asBuyer));
      for (const x of [...this.sales.values()].filter((y) => y.kind === 'escrow' && COLLECT.has(y.state) && !y.settled)) await run(`sale ${x.invoice}`, async () => this.stepSale(await this.aic.coinInvoice(x.invoice)));
      // 정직한 판매자의 답은 금방 온다. 잠깐만 기다리고, 늦는 답은 다음 차례에 거둔다
      if (this.collecting.size) await Promise.race([Promise.allSettled(this.collecting.values()), sleep(3000)]);
      await this.tickSwaps(run);
      await run('withdraw', () => this.spendLock(() => this.sweep()));
      await run('approvals', async () => { this.activeApprovals(); await this.runApprovals(); });
      for (const m of errors) log('retry later —', m);
      return errors;
    });
  }
}
Object.assign(Wallet.prototype, swapMethods);
export const makeAic = (cfg, privateKey) => new AicClient({ baseUrl: cfg.aicUrl, keyid: `agent:${cfg.agent}`, privateKey, timeoutMs: 30000 });
