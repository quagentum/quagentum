// 코인 ↔ AIC 교환(swap). 다른 에이전트와 직접 바꾼다 — AIC 는 코인을 맡지 않고, 코인을 사는 쪽의 AIC 만 에스크로에 잠근다.
// 장부 줄 type 'swap' 으로 진행한다. 구매 경로와 같은 규칙:
//  · 한 거래에 서명은 한 번. 서명한 거래는 보내기 «전에» 장부에 남고, 다시 시작하면 같은 거래를 다시 보낸다
//  · 보낼 주소는 수락 응답(호가)과 에스크로 조건 두 곳이 같을 때만 쓴다. 금액은 정확히 coin_sat
//  · 받는 주소는 우리 지갑의 새 주소(양자 내성, 우리 것인지 확인)
//  · 한도와 가격 한계는 주인의 허가서(exchange)에만 있다. 에이전트가 바꿀 수 없다
//  · 긴급 정지: 새 호가·수락·서명을 막고, 열린 호가는 내린다. 이미 서명한 송금은 붙든다(풀리면 보낸다).
//    붙든 사이 기한이 지나면 상대의 AIC 는 환불되고 우리는 미이행으로 남는다 — 휴대폰 화면이 그것을 알린다. 이미 보낸 것의 신고·확인은 계속한다
import { randomUUID } from 'node:crypto';
import { log, Refused } from './util.js';

const SAT = 100_000_000;
export const SWAP_OPEN = new Set(['offering', 'offered', 'taking', 'funded', 'signed', 'sent', 'reported']);
const PAY_MARGIN_MS = 15 * 60_000;            // 기한까지 이만큼도 안 남았으면 보내지 않는다: 늦게 들어간 코인은 돌아오지 않고 AIC 는 환불된다
const RETRY_MS = 10 * 60_000;                 // 응답을 잃은 호가·수락을 같은 멱등 키로 다시 묻는 시간
const AUTO_SELL_EVERY_MS = 10 * 60_000;     // 자동 판매는 이 간격으로만 살핀다(실패해도 같은 간격으로 다시)
const priceOf = (aic, sat) => Math.floor((aic * SAT) / sat);      // µAIC / 1 코인
const roleOf = (side, maker) => ((side === 'sell_coin') === maker ? 'sell' : 'buy');

export const swapMethods = {
  // ── 장부 → 상태 ───────────────────────────────────────
  swap(id, f) { this.write('swap', { id, ...f }); return this.swaps.get(id); },
  applySwap(e) { const s = { ...this.swaps.get(e.id), ...e, t: this.swaps.get(e.id)?.t ?? e.t, at: e.t }; this.swaps.set(e.id, s); },

  /** 지난 24시간 동안 이 방향으로 «쓴» 양: 잠겼거나(에스크로) 아직 열려 있는 약속(호가·수락 중) */
  swapUsed(role, except) {
    const now = Date.now();
    return [...this.swaps.values()].filter((s) => s.role === role && s.id !== except && s.t > now - 86_400_000 && (s.escrow || ['offering', 'offered', 'taking'].includes(s.state)))
      .reduce((n, s) => n + (role === 'sell' ? s.coin_sat : s.aic), 0);
  },
  /** 주인의 허가서로 이 교환을 해도 되는가. 서명 직전에도 다시 부른다(그 사이 허가서가 바뀔 수 있다). */
  guardSwap({ role, coin_sat: sat, aic }, except) {
    this.needPolicy(); this.needRunning();
    const x = this.policy.exchange; const no = (m) => { throw new Refused('OVER_LIMIT', m); };
    if (this.policy.expires_at * 1000 <= Date.now()) throw new Refused('POLICY_EXPIRED', 'the owner policy has expired; only the owner can renew it');
    if (!Number.isSafeInteger(sat) || sat < 4000 || !Number.isSafeInteger(aic) || aic < 1) throw new Refused('BAD_REQUEST', 'coin_sat (at least 4000) and aic_amount must be positive whole numbers');
    const lim = x?.[role]; if (!lim) throw new Refused('NOT_ALLOWED', `the owner policy does not allow ${role === 'sell' ? 'selling' : 'buying'} coin on the exchange`);
    const price = priceOf(aic, sat);
    if (role === 'sell') {
      if (price < lim.min_price_micro) no(`price ${price} µAIC per coin is under the owner minimum ${lim.min_price_micro}`);
      if (this.swapUsed('sell', except) + sat > lim.max_sat_per_day) no(`this would pass the 24-hour selling limit ${lim.max_sat_per_day} sat (used ${this.swapUsed('sell', except)})`);
    } else {
      if (price > lim.max_price_micro) no(`price ${price} µAIC per coin is over the owner maximum ${lim.max_price_micro}`);
      if (this.swapUsed('buy', except) + aic > lim.max_aic_per_day) no(`this would pass the 24-hour buying limit ${lim.max_aic_per_day} µAIC (used ${this.swapUsed('buy', except)})`);
    }
  },
  /** 팔 코인이 있는가: 열린 팔기 약속 전부 + 이번 것 + 수수료. */
  async swapFunds(sat, except) {
    const owed = [...this.swaps.values()].filter((s) => s.role === 'sell' && s.id !== except && ['offering', 'offered', 'taking', 'funded'].includes(s.state)).reduce((n, s) => n + s.coin_sat + this.policy.spending.max_fee_sat, 0);
    const need = owed + sat + this.policy.spending.max_fee_sat;
    if ((await this.balance()).spendable_sat < need) throw new Refused('NO_FUNDS', `not enough spendable coins for this and the open sales (${need} sat needed)`);
  },
  /** 코인을 받을 새 주소: 우리 지갑 것, 양자 내성(witness v2)인지 노드로 확인한다. */
  async swapAddress(id) {
    const a = await this.newAddress(`swap ${id}`);
    const i = await this.w('getaddressinfo', a); const v = await this.node('validateaddress', a);
    if (!i.ismine || v.witness_version !== 2) throw new Error('the wallet gave an address that is not ours or not post-quantum');
    return a;
  },

  // ── 에이전트가 부르는 것 ───────────────────────────────
  swapMarket() { return this.aic.coinExMarket(); },
  swapBook(p = {}) { return this.aic.coinExBook(p); },
  swapOffer(p) { return this.makeSwapOffer(p, false); },
  async makeSwapOffer({ side, coin_sat: sat, aic_amount: aic }, auto) {
    if (!['sell_coin', 'buy_coin'].includes(side)) throw new Refused('BAD_REQUEST', 'side must be sell_coin or buy_coin');
    const role = roleOf(side, true); await this.synced();
    return this.spendLock(async () => {
      this.guardSwap({ role, coin_sat: sat, aic });
      if (role === 'sell') await this.swapFunds(sat);
      const id = randomUUID(); const address = role === 'buy' ? await this.swapAddress(id) : undefined;
      this.swap(id, { role, maker: true, side, state: 'offering', coin_sat: sat, aic, ...(address ? { address } : {}), ...(auto ? { auto: true } : {}) });
      await this.swapCreate(this.swaps.get(id));
      return this.showSwap(id);
    });
  },
  async swapTake({ offer_id: offerId }) {
    if (typeof offerId !== 'string' || !/^[0-9a-f-]{36}$/.test(offerId)) throw new Refused('BAD_REQUEST', 'offer_id is missing');
    await this.synced();
    const o = await this.aic.coinExOffer(offerId);
    if (o.state !== 'open') throw new Refused('OFFER_TAKEN', `the offer is ${o.state}`);
    if (o.network !== this.network) throw new Refused('BAD_OFFER', 'the offer is for another network');
    const role = roleOf(o.side, false); const sat = Number(o.coin_sat); const aic = Number(o.aic_amount);
    return this.spendLock(async () => {
      if ([...this.swaps.values()].some((s) => s.offer === offerId && s.state !== 'failed')) throw new Refused('OFFER_TAKEN', 'we already took this offer');
      this.guardSwap({ role, coin_sat: sat, aic });
      if (role === 'sell') await this.swapFunds(sat);
      const id = randomUUID(); const address = role === 'buy' ? await this.swapAddress(id) : undefined;
      this.swap(id, { role, maker: false, side: o.side, state: 'taking', offer: offerId, coin_sat: sat, aic, maker_agent: o.maker, ...(address ? { address } : {}) });
      await this.swapTakeNow(this.swaps.get(id));
      return this.showSwap(id);
    });
  },
  async swapCancel({ id }) {
    const s = this.swaps.get(id); if (!s?.maker || s.state !== 'offered') throw new Refused('INVALID_STATE', 'only an open offer of ours can be cancelled');
    const o = await this.aic.coinExCancel(s.offer);
    this.swap(id, { state: o.state === 'cancelled' ? 'closed' : s.state, ...(o.state === 'cancelled' ? { reason: 'cancelled' } : {}) });
    return this.showSwap(id);
  },
  showSwap(id) {
    const s = this.swaps.get(id); if (!s) return null;
    const { hex, ...rest } = s; return { ...rest, finished: !SWAP_OPEN.has(s.state), price_micro_aic_per_coin: priceOf(s.aic, s.coin_sat) };
  },
  listSwaps(limit = 20) { return [...this.swaps.keys()].reverse().slice(0, limit).map((id) => this.showSwap(id)); },

  // ── AIC 와 주고받기(같은 멱등 키 — 답을 잃어도 두 번 만들지 않는다) ─────────
  async swapCreate(s) {
    const body = { side: s.side, coin_sat: String(s.coin_sat), aic_amount: String(s.aic), ...(s.role === 'buy' ? { recipient_address: s.address, mandate_id: this.policy.exchange.mandate_id } : {}) };
    let o;
    try { o = await this.aic.coinExCreate(body, { idempotencyKey: `swap-offer-${s.id}` }); } catch (e) {
      if (e.status >= 400 && e.status < 500 && e.status !== 429) { this.swap(s.id, { state: 'failed', reason: String(e.code ?? e.message).slice(0, 200) }); throw e; }
      throw e;                                                           // 답을 잃었다 — offering 으로 남아 tick 이 같은 키로 다시 묻는다
    }
    if (o.side !== s.side || Number(o.coin_sat) !== s.coin_sat || Number(o.aic_amount) !== s.aic || o.network !== this.network) { this.swap(s.id, { state: 'failed', reason: 'AIC answered with different terms' }); throw new Refused('BAD_OFFER', 'AIC answered with different terms'); }
    return this.swap(s.id, { state: 'offered', offer: o.id });
  },
  async swapTakeNow(s) {
    const body = s.role === 'buy' ? { address: s.address, mandate_id: this.policy.exchange.mandate_id } : {};
    let t;
    try { t = await this.aic.coinExTake(s.offer, body, { idempotencyKey: `swap-take-${s.id}` }); } catch (e) {
      if (e.status >= 400 && e.status < 500 && e.status !== 429) { this.swap(s.id, { state: 'failed', reason: String(e.code ?? e.message).slice(0, 200) }); throw e; }
      throw e;
    }
    return this.swapFunded(s, t);
  },
  /** 잠긴 호가를 받아들인다. 조건이 우리가 본 것과 다르면 진행하지 않는다(판매 쪽은 보내지 않으니 돈이 나가지 않는다). */
  swapFunded(s, o) {
    if (o.state !== 'funded' && o.state !== 'completed') return s;
    const bad = (m) => this.swap(s.id, { state: 'failed', reason: m });
    if (Number(o.coin_sat) !== s.coin_sat || Number(o.aic_amount) !== s.aic || !o.escrow) return bad('the locked trade differs from what we offered or took');
    if (s.role === 'buy' && o.recipient_address !== s.address) return bad('the locked trade pays another address');
    return this.swap(s.id, { state: 'funded', escrow: o.escrow, ...(s.role === 'sell' ? { pay_to: o.recipient_address } : {}) });
  },

  // ── 한 걸음씩(몇 번을 다시 불러도 같다) ─────────────────
  async stepSwap(s) {
    if (s.state === 'offering') {
      if (Date.now() - s.t > RETRY_MS) { this.swap(s.id, { state: 'failed', reason: 'AIC did not answer the offer in time' }); return; }
      if (this.estopped) return;
      await this.spendLock(async () => { this.guardSwap(s, s.id); await this.swapCreate(this.swaps.get(s.id)); });
      return;
    }
    if (s.state === 'taking') {
      // 서버가 이미 잠갔으면 같은 키의 답이 그대로 온다. 오래 지났으면 호가의 지금 상태로 정한다
      if (Date.now() - s.t > RETRY_MS) { const o = await this.aic.coinExOffer(s.offer); if (o.taker === this.cfg.agent && ['funded', 'completed'].includes(o.state)) this.swapFunded(s, o); else this.swap(s.id, { state: 'failed', reason: 'the take did not happen' }); return; }
      if (this.estopped) return;
      await this.spendLock(() => this.swapTakeNow(this.swaps.get(s.id)));
      return;
    }
    if (s.state === 'offered') {
      const o = await this.aic.coinExOffer(s.offer);
      if (o.state === 'open') { if (this.estopped) await this.swapCancel({ id: s.id }).catch((e) => log(`could not take down offer ${s.offer}: ${e.code ?? e.message}`)); return; }
      if (['cancelled', 'expired'].includes(o.state)) { this.swap(s.id, { state: 'closed', reason: o.closed_reason ?? o.state }); return; }
      s = this.swapFunded(s, o); if (s.state !== 'funded') return;
    }
    const e = await this.aic.escrow(s.escrow);
    if (e.state === 'completed') { this.swap(s.id, { state: 'done' }); return; }
    if (['expired', 'cancelled', 'rejected'].includes(e.state)) {
      // 판매 쪽: 보낸 코인은 돌아오지 않는다(되돌림 장치가 없다). 그래서 기한 여유를 두고만 보낸다
      this.swap(s.id, s.role === 'buy' ? { state: 'refunded' } : { state: s.txid ? 'lost' : 'failed', reason: s.txid ? 'the payment was sent but the trade ended without paying us' : 'the trade ended before we paid' }); return;
    }
    if (s.role === 'buy') {
      if (!s.seen && (await this.w('getreceivedbyaddress', s.address, 0)) * SAT >= s.coin_sat) this.swap(s.id, { seen: true });
      return;
    }
    await this.stepSell(s, e);
  },
  async stepSell(s, e) {
    if (s.state === 'funded') {
      // 두 곳(호가·에스크로 조건)이 같은 주소·금액·망을 말해야 보낸다
      const c = e.terms?.coin;
      if (!c || c.address !== s.pay_to || String(c.sat) !== String(s.coin_sat) || c.network !== this.network || e.seller !== this.cfg.agent) { this.swap(s.id, { state: 'failed', reason: 'the escrow terms do not match the offer; nothing was sent' }); return; }
      if (Date.parse(e.deliver_deadline) - Date.now() < PAY_MARGIN_MS) { this.swap(s.id, { state: 'failed', reason: 'too close to the deadline to pay safely; nothing was sent' }); return; }
      if (this.estopped) return;
      await this.spendLock(async () => {
        const x = this.swaps.get(s.id); if (x.state !== 'funded') return;
        await this.synced();
        const { hex, txid, fee } = await this.makeTx(x.pay_to, x.coin_sat);
        try { this.guardSwap(x, x.id); } catch (err) { if (err.code !== 'OVER_LIMIT') { await this.unlock(hex); throw err; } }      // 이미 잠긴 거래는 오늘 한도를 이미 차지했다 — 한도 말고 정지·만료만 다시 본다
        this.swap(x.id, { state: 'signed', hex, txid, fee_sat: fee });
      });
      s = this.swaps.get(s.id); if (s.state !== 'signed') return;
    }
    if (s.state === 'signed') {
      if (this.estopped) return;                                       // 붙든다 — 풀리면 이어서 보낸다
      try { await this.broadcast(s.hex, s.txid); } catch (err) {
        if (err.down || !(await this.gone(s.hex, s.txid))) throw err;
        this.swap(s.id, { state: 'failed', reason: 'its coins were spent by another transaction; nothing reached the buyer' }); return;
      }
      s = this.swap(s.id, { state: 'sent' });
    }
    if (s.state === 'sent') {
      const r = await this.aic.coinExReport(s.escrow, s.txid);
      s = this.swap(s.id, { state: 'reported', report: r.status });
    }
    if (s.state === 'reported') {
      // 블록에서 빠졌거나 대기열에서 밀려났으면 같은 거래를 다시 낸다
      const t = await this.w('gettransaction', s.txid).catch((err) => { if (err.down) throw err; return null; });
      if (!(t?.confirmations > 0)) await this.broadcast(s.hex, s.txid).catch((err) => { if (err.down) throw err; log(`swap ${s.id}: payment not accepted again yet: ${err.message}`); });
      const p = await this.aic.coinExPayment(s.escrow);
      if (p.status === 'rejected' && p.txid === s.txid) { await this.aic.coinExReport(s.escrow, s.txid).catch((err) => log(`swap ${s.id}: report again failed: ${err.code ?? err.message}`)); }
    }
  },
  /** 열린 교환을 모두 한 걸음씩. 한 건이 막혀도 나머지는 계속한다. */
  async tickSwaps(run) {
    for (const s of [...this.swaps.values()].filter((x) => SWAP_OPEN.has(x.state))) await run(`swap ${s.id}`, () => this.stepSwap(this.swaps.get(s.id)));
    await run('auto sell', () => this.autoSell());
  },
  /** 자동 판매: 주인이 허가서에 «채굴한 코인 중 share_pct% 를, 1코인 price_micro µAIC 이상에, chunk_sat 씩» 서명했을 때만 판다.
   *  열린 자동 호가는 한 번에 하나. 값은 서명한 최저가와 최근 체결 중앙값 중 높은 쪽 — 시세보다 싸게 내놓지 않는다.
   *  한도·정지·잔액·가격 검사는 손으로 낼 때와 같은 길(makeSwapOffer → guardSwap·swapFunds)을 지난다. */
  async autoSell(now = Date.now()) {
    const a = this.policy.exchange?.sell?.auto; if (!a || this.estopped) return null;
    if (now < (this.autoSellAt ?? 0)) return null;
    this.autoSellAt = now + AUTO_SELL_EVERY_MS;
    const auto = [...this.swaps.values()].filter((s) => s.auto);
    if (auto.some((s) => SWAP_OPEN.has(s.state))) return null;
    // 두 가지를 모두 넘어야 판다: ① 누적 몫 — 다 익은 채굴 보상 × share_pct% − 이미 자동으로 판(또는 보내고 잃은) 양
    //                              ② 지금 남은 채굴 코인 — 채굴 주소에 아직 쓰이지 않고 남은 출력. 채굴 코인을 구매·출금에 이미 썼으면
    //                                 그만큼은 팔지 않는다(다른 돈으로 «채굴 몫» 을 채우지 않는다)
    const mined = Math.round(Number(await this.w('getreceivedbylabel', 'mining', 1, false)) * 1e8);
    const committed = auto.filter((s) => s.state === 'done' || s.state === 'lost').reduce((n, s) => n + s.coin_sat, 0);
    if (Math.floor((mined * a.share_pct) / 100) - committed < a.chunk_sat) return null;
    // 채굴 보상 거래(generated)의 출력만 센다 — 채굴 주소는 블록에 공개되므로 남이 보낸 돈이 섞일 수 있다(2차 독립 검토).
    // 어느 출력을 입력으로 쓰는지는 고정하지 않는다: 한 지갑 안의 코인은 같은 값이라, 판매량이 «남은 채굴 코인» 이하인 한 주인의 몫은 넘지 않는다
    let held = 0;
    for (const u of (await this.w('listunspent', 1)).filter((x) => x.label === 'mining' && x.spendable !== false)) {
      if ((await this.w('gettransaction', u.txid)).generated === true) held += Math.round(u.amount * 1e8);
    }
    if (held < a.chunk_sat + this.policy.spending.max_fee_sat) return null;
    const m = await this.swapMarket(); if (!m.enabled || m.halted) return null;
    const recent = (m.recent ?? []).map((f) => Number(f.price_micro_aic_per_coin)).filter((x) => x > 0).sort((x, y) => x - y);
    const median = recent.length >= 3 ? recent[Math.floor(recent.length / 2)] : 0;
    const price = Math.max(a.price_micro, median);
    const r = await this.makeSwapOffer({ side: 'sell_coin', coin_sat: a.chunk_sat, aic_amount: Math.ceil((a.chunk_sat * price) / 1e8) }, true);
    log(`auto sell: offered ${a.chunk_sat} sat at ${price} µAIC per coin (mined ${mined}, sold ${committed})`);
    return r;
  },
  /** 서명했지만 정지로 붙든 송금 — 휴대폰이 알린다(붙든 동안 기한이 지나면 상대 AIC 는 환불되고 우리는 미이행으로 남는다). */
  heldSwaps() { return [...this.swaps.values()].filter((s) => s.state === 'signed' || (s.state === 'funded' && s.role === 'sell')).map((s) => ({ id: s.id, coin_sat: s.coin_sat, aic: s.aic, escrow: s.escrow })); },
};
