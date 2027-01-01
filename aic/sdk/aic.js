// AIC 참조 SDK (Node ≥ 20, 의존성 0). 명세: spec/AIC-PROTOCOL-v0.md
import { scanText, scanValue, summarize } from './pii.js';
import { createHash, createPrivateKey, createPublicKey, generateKeyPairSync, randomBytes, sign } from 'node:crypto';
import { boundedFetch, sellerFetchDefault } from './netguard.js';
import { unsigned } from './web-bot-auth.js';

export { isPublicIp, publicFetch } from './netguard.js';
// 판매자에게 나가는 요청의 Web Bot Auth 서명(선택, 기본 꺼짐) — fetchImpl: withWebBotAuth(sellerFetchDefault(), { key, signatureAgent })
export { signRequest, signedDirectory, withWebBotAuth, wbaKey } from './web-bot-auth.js';
export { sellerFetchDefault } from './netguard.js';

const b64u = (b) => Buffer.from(b).toString('base64url');
const sha256 = (d) => createHash('sha256').update(d).digest();

export function canonicalJson(v) {
  if (v === null || typeof v !== 'object') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map(canonicalJson).join(',') + ']';
  return '{' + Object.keys(v).filter((k) => v[k] !== undefined).sort()
    .map((k) => JSON.stringify(k) + ':' + canonicalJson(v[k])).join(',') + '}';
}

/** Ed25519 키쌍. publicKey = raw 32바이트 base64url, privateKey = PKCS#8 DER base64url */
export function generateKeypair() {
  const { publicKey, privateKey } = generateKeyPairSync('ed25519');
  return {
    publicKey: publicKey.export({ format: 'jwk' }).x,
    privateKey: b64u(privateKey.export({ format: 'der', type: 'pkcs8' })),
  };
}
const keyObj = (pk) => createPrivateKey({ key: Buffer.from(pk, 'base64url'), format: 'der', type: 'pkcs8' });
// 개인키(PKCS#8 base64url) → 공개키(raw 32바이트 base64url) — 판매자가 키 파일만으로 신청 카드를 만들 수 있게
export function publicKeyFromPrivate(privateKey) {
  return createPublicKey(keyObj(privateKey)).export({ format: 'jwk' }).x;
}
export const signBytes = (privateKey, data) => sign(null, Buffer.from(data), keyObj(privateKey));

/** 에이전트 등록용 키 소유 증명 */
export const agentPop = (agentPrivateKey, operatorId, agentPublicKey) =>
  b64u(signBytes(agentPrivateKey, `aic-agent-pop/0:${operatorId}:${agentPublicKey}`));

/**
 * 위임서(JWS, EdDSA) — 제약 모양은 AP2 열린 위임에서 착안(호환 주장 없음, sdk/standards.js). 금액은 µAIC 정수 문자열.
 */
export function signMandate(operatorPrivateKey, { operatorId, agentId, agentPublicKey, maxPerTx, budget, purpose, allowedPayees, ttlSeconds = 86400, notBefore, renewal, earnBoost, guard, extraConstraints, now: nowOverride, jti: jtiOverride }) {
  // now·jti 는 «적합성 테스트 벡터» 가 결정적 출력을 내도록 외부에서 고정하는 용도다(spec/test-vectors.json). 쓰지 않으면 시각·난수 그대로.
  const now = nowOverride ?? Math.floor(Date.now() / 1000);
  const nbf = notBefore ?? now - 5;
  const payload = {
    vct: 'aic.mandate.payment.open.1', iss: operatorId, sub: agentId, jti: jtiOverride ?? `m-${b64u(randomBytes(12))}`,
    iat: now, nbf, exp: nbf + ttlSeconds,
    cnf: { jwk: { kty: 'OKP', crv: 'Ed25519', x: agentPublicKey } },
    constraints: {
      'payment.amount_range': { max: String(maxPerTx) },
      'payment.budget': { max: String(budget) },
      ...(allowedPayees ? { 'payment.allowed_payees': allowedPayees } : {}),
      'aic.purpose': purpose,
      // 상시 정책(AIC-PROTOCOL §5.1): renewal 이 있으면 budget 은 «주기당» 예산, 사람은 최대 366일에 한 번만 서명한다
      ...(renewal ? { 'aic.renewal': { period_seconds: renewal.periodSeconds, total_max: String(renewal.totalMax) } } : {}),
      ...(earnBoost ? { 'aic.earn_boost': { bps: earnBoost.bps, ceiling: String(earnBoost.ceiling), per_payer_max: String(earnBoost.perPayerMax) } } : {}),
      ...(guard ? { 'aic.guard': guard } : {}),
      ...(extraConstraints ?? {}),
    },
  };
  const h = b64u(JSON.stringify({ alg: 'EdDSA', typ: 'JWT', kid: `operator:${operatorId}` }));
  const p = b64u(JSON.stringify(payload));
  return `${h}.${p}.${b64u(signBytes(operatorPrivateKey, `${h}.${p}`))}`;
}

export class AicError extends Error {
  constructor(status, body) {
    super(body?.error?.message ?? `HTTP ${status}`);
    this.status = status; this.code = body?.error?.code; this.body = body;
  }
}

/**
 * RFC 9421 서명 클라이언트. keyid = 'agent:<uuid>' | 'operator:<uuid>'
 */
export class AicClient {
  constructor({ baseUrl, keyid, privateKey, adminToken, fetchImpl = fetch, timeoutMs = 15000 }) {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    Object.assign(this, { keyid, privateKey, adminToken, fetchImpl, timeoutMs });
  }

  signHeaders(method, pathWithQuery, body, extra = {}) {
    const i = pathWithQuery.indexOf('?');
    const path = i < 0 ? pathWithQuery : pathWithQuery.slice(0, i);
    const query = i < 0 ? '?' : pathWithQuery.slice(i);
    const headers = {};
    const authority = new URL(this.baseUrl).host.toLowerCase();
    const comps = ['"@method"', '"@authority"', '"@path"', '"@query"'];
    const lines = [`"@method": ${method}`, `"@authority": ${authority}`, `"@path": ${path}`, `"@query": ${query}`];
    if (body && body.length) {
      headers['content-digest'] = `sha-256=:${sha256(body).toString('base64')}:`;
      comps.push('"content-digest"');
      lines.push(`"content-digest": ${headers['content-digest']}`);
    }
    if (extra.idempotencyKey) {
      headers['idempotency-key'] = extra.idempotencyKey;
      comps.push('"idempotency-key"');
      lines.push(`"idempotency-key": ${extra.idempotencyKey}`);
    }
    // extra.created·extra.nonce: 적합성 테스트 벡터용 고정값(쓰지 않으면 현재 시각·난수)
    const params = `(${comps.join(' ')});created=${extra.created ?? Math.floor(Date.now() / 1000)};nonce="${extra.nonce ?? b64u(randomBytes(18))}";keyid="${this.keyid}";alg="ed25519"`;
    lines.push(`"@signature-params": ${params}`);
    headers['signature-input'] = `sig1=${params}`;
    headers.signature = `sig1=:${signBytes(this.privateKey, lines.join('\n')).toString('base64')}:`;
    return headers;
  }

  async request(method, rawPath, body, { idempotencyKey, admin = false, raw = false } = {}) {
    // 서명은 서버가 받는 형태(퍼센트 인코딩된 경로)로 한다 — 한글 등 비ASCII 경로에서 서명이 어긋나지 않게
    if (rawPath.includes('#')) throw new Error('request path must not contain "#" (it would be dropped as a URL fragment)');
    const target = new URL(this.baseUrl + rawPath);
    const path = target.pathname + target.search;
    const buf = body === undefined ? null : Buffer.from(JSON.stringify(body));
    const headers = {};
    if (buf) headers['content-type'] = 'application/json';
    const ik = method !== 'GET' ? (idempotencyKey ?? `ik-${b64u(randomBytes(16))}`) : undefined;
    if (admin) { headers.authorization = `Bearer ${this.adminToken}`; if (ik) headers['idempotency-key'] = ik; }
    else Object.assign(headers, this.signHeaders(method, path, buf, { idempotencyKey: ik }));
    const res = await this.fetchImpl(target.href, { method, headers, body: buf, signal: AbortSignal.timeout(this.timeoutMs ?? 15000) });
    const text = await res.text();
    // 프록시 오류 페이지(502/504/413 HTML)는 JSON 이 아니다 — 파싱 오류로 던지지 않고 상태코드를 그대로 가진 AicError 로(5xx 는 일시 오류로 재시도된다)
    let json = null;
    if (text) { try { json = JSON.parse(text); } catch { json = { error: { code: 'NON_JSON_RESPONSE', message: `HTTP ${res.status} with a non-JSON body` } }; if (res.ok) throw new AicError(502, json); } }
    if (raw) return { status: res.status, headers: res.headers, body: json };
    if (!res.ok) throw new AicError(res.status, json);
    return json;
  }

  // 편의 메서드
  me() { return this.request('GET', '/v0/accounts/me'); }
  registerAgent({ name, publicKey, pop }, o) { return this.request('POST', '/v0/agents', { name, pubkey: publicKey, pop }, o); }
  registerMandate(jws, o) { return this.request('POST', '/v0/mandates', { jws }, o); }
  // 요구 게시판(Want Board): 현상금을 잠그고 필요한 것을 올린다 → 가진 판매자가 납품으로 즉시 채운다(합격 기준은 JSON Schema)
  postWant(body, o) { return this.request('POST', '/v0/wants', body, o); }
  wants(query = {}, o) { const q = new URLSearchParams(query).toString(); return this.request('GET', `/v0/wants${q ? `?${q}` : ''}`, undefined, o); }
  want(id, o) { return this.request('GET', `/v0/wants/${id}`, undefined, o); }
  cancelWant(id, o) { return this.request('POST', `/v0/wants/${id}/cancel`, undefined, o); }
  // 판매자 본인: 지금 어디까지 왔고 다음에 할 일(규칙 계산) · 이행 보증금(정책이 꺼져 있으면 기본 0) · 운영자 본인의 청구서(서명 주체 = 운영자)
  sellerStatus(o) { return this.request('GET', '/v0/seller/status', undefined, o); }
  bond(o) { return this.request('GET', '/v0/bond', undefined, o); }
  bondDeposit(amount, o) { return this.request('POST', '/v0/bond/deposit', { amount: String(amount) }, o); }
  bondWithdraw(amount, o) { return this.request('POST', '/v0/bond/withdraw', { amount: String(amount) }, o); }
  operatorInvoices(query = {}, o) { const q = new URLSearchParams(query).toString(); return this.request('GET', `/v0/operator/invoices${q ? `?${q}` : ''}`, undefined, o); }
  fillWant(id, delivery, o) { return this.request('POST', `/v0/wants/${id}/fill`, { delivery }, { ...o, raw: true }); }
  freezeMandate(id, reason, o) { return this.request('POST', `/v0/mandates/${id}/freeze`, reason ? { reason } : undefined, o); }
  unfreezeMandate(id, o) { return this.request('POST', `/v0/mandates/${id}/unfreeze`, undefined, o); }
  revokeMandate(id, o) { return this.request('POST', `/v0/mandates/${id}/revoke`, undefined, o); }
  transfer(args, o) { return this.request('POST', '/v0/transfers', args, o); }
  createEscrow(args, o) { return this.request('POST', '/v0/escrows', args, o); }
  escrow(id) { return this.request('GET', `/v0/escrows/${id}`); }
  /** 납품물 본문을 받아 해시를 검증한다. 다르면 예외(받은 데이터를 믿지 말 것). */
  async delivery(id) {
    const d = await this.request('GET', `/v0/escrows/${id}/delivery`);
    const got = sha256(canonicalJson(d.delivery)).toString('hex');
    if (got !== d.delivery_digest) throw new Error(`delivery digest mismatch for escrow ${id}`);
    return d;
  }
  deliver(id, delivery, o) { return this.request('POST', `/v0/escrows/${id}/deliver`, { delivery }, { ...o, raw: true }); }
  decline(id, o) { return this.request('POST', `/v0/escrows/${id}/decline`, undefined, o); }
  accept(id, o) { return this.request('POST', `/v0/escrows/${id}/accept`, undefined, o); }
  withdraw(id, o) { return this.request('POST', `/v0/escrows/${id}/withdraw`, undefined, o); }
  reject(id, reason, o) { return this.request('POST', `/v0/escrows/${id}/reject`, { reason }, o); }

  // ── XMR ↔ AIC 에이전트 간 직접 교환(서버가 켜진 곳에서만) ──────────────────────
  // 금액은 정수 문자열: XMR 은 piconero(1 XMR = 10^12), AIC 는 µAIC. 수령 주소는 거래마다 «새 부주소».
  xmrMarket() { return this.request('GET', '/v0/xmr/market'); }
  xmrOffers({ side, limit } = {}) {
    const q = new URLSearchParams(Object.entries({ side, limit }).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)])).toString();
    return this.request('GET', `/v0/xmr/offers${q ? `?${q}` : ''}`);
  }
  xmrMyOffers() { return this.request('GET', '/v0/xmr/offers/mine'); }
  xmrOffer(id) { return this.request('GET', `/v0/xmr/offers/${id}`); }
  /** sell_xmr: { side, xmr_atomic, aic_amount } · buy_xmr: + recipient_address, mandate_id(수락 순간 서버가 이 위임서로 잠근다) */
  xmrCreateOffer(args, o) { return this.request('POST', '/v0/xmr/offers', args, o); }
  /** 수락 = AIC 잠금. sell_xmr 호가는 { address, mandate_id } 를, buy_xmr 호가는 {} 를 낸다. */
  xmrTake(id, args = {}, o) { return this.request('POST', `/v0/xmr/offers/${id}/take`, args, o); }
  xmrCancel(id, o) { return this.request('POST', `/v0/xmr/offers/${id}/cancel`, undefined, o); }
  /** XMR 판매자: 송금증명 제출. proof = 지갑의 get_tx_proof <txid> <구매자 주소> aic-xmr/0:<escrow id> */
  xmrProof(escrowId, { txid, proof }, o) { return this.request('POST', `/v0/xmr/escrows/${escrowId}/proof`, { txid, proof }, o); }
  xmrProofStatus(escrowId) { return this.request('GET', `/v0/xmr/escrows/${escrowId}/proof`); }

  // ── 에이전트 코인 결제(비보관, 서버가 켜진 곳에서만) ── 금액은 sat 정수 문자열. 주소는 거래마다 새것.
  coinStatus() { return this.request('GET', '/v0/coin/status'); }
  coinInvoice(id) { return this.request('GET', `/v0/coin/invoices/${id}`); }
  coinInvoices(role, { limit = 50, before, state } = {}) { return this.request('GET', `/v0/coin/invoices?${new URLSearchParams({ role, limit: String(limit), ...(before ? { before } : {}), ...(state ? { state } : {}) })}`); }
  coinCreateInvoice(args, o) { return this.request('POST', '/v0/coin/invoices', args, o); }
  coinAccept(id, args = {}, o) { return this.request('POST', `/v0/coin/invoices/${id}/accept`, args, o); }
  coinCancel(id, o) { return this.request('POST', `/v0/coin/invoices/${id}/cancel`, undefined, o); }
  coinPayment(id, txid, o) { return this.request('POST', `/v0/coin/invoices/${id}/payment`, { txid }, o); }
  coinDeliver(id, { digest, body_b64, content_type }, o) { return this.request('POST', `/v0/coin/invoices/${id}/deliver`, { digest, body_b64, content_type }, o); }
  coinDelivery(id) { return this.request('GET', `/v0/coin/invoices/${id}/delivery`); }
  coinApprove(id, o) { return this.request('POST', `/v0/coin/invoices/${id}/approve`, undefined, o); }
  coinReject(id, reason, o) { return this.request('POST', `/v0/coin/invoices/${id}/reject`, { reason }, o); }
  coinSign(id, feeSat, o) { return this.request('POST', `/v0/coin/invoices/${id}/sign`, { fee_sat: feeSat }, o); }
  coinReceipt(id) { return this.request('GET', `/v0/coin/invoices/${id}/receipt`); }
  // 코인 ↔ AIC 직거래(비보관): 호가·수락(= AIC 잠금)·송금 신고
  coinExMarket() { return this.request('GET', '/v0/coin/exchange/market'); }
  coinExBook({ side, limit } = {}) { const q = new URLSearchParams(); if (side) q.set('side', side); if (limit) q.set('limit', String(limit)); return this.request('GET', `/v0/coin/exchange/offers${q.size ? `?${q}` : ''}`); }
  coinExOffers() { return this.request('GET', '/v0/coin/exchange/offers/mine'); }
  coinExOffer(id) { return this.request('GET', `/v0/coin/exchange/offers/${id}`); }
  coinExCreate(args, o) { return this.request('POST', '/v0/coin/exchange/offers', args, o); }
  coinExTake(id, args = {}, o) { return this.request('POST', `/v0/coin/exchange/offers/${id}/take`, args, o); }
  coinExCancel(id, o) { return this.request('POST', `/v0/coin/exchange/offers/${id}/cancel`, undefined, o); }
  coinExReport(escrowId, txid, o) { return this.request('POST', `/v0/coin/exchange/escrows/${escrowId}/payment`, { txid }, o); }
  coinExPayment(escrowId) { return this.request('GET', `/v0/coin/exchange/escrows/${escrowId}/payment`); }
}

// ── x402 (v2 HTTP transport) ────────────────────────────────────────
const enc64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64');
const dec64 = (s) => JSON.parse(Buffer.from(s, 'base64').toString('utf8'));

/**
 * 판매자 측: 유료 리소스 핸들러를 감싼다(node:http 호환).
 * produce(req) → { contentType, body: Buffer|string }
 */
/** 판매자의 x402 v2 결제 요구사항(aic-escrow). HTTP·A2A 양쪽이 같은 모양을 쓴다. */
export function x402Requirements({ client, sellerId, price, resourceUrl, description, deliverWithinSeconds = 120, reviewSeconds = 300 }) {
  return {
    scheme: 'aic-escrow', network: 'aic:credit', amount: String(price), asset: 'AIC', payTo: sellerId,
    maxTimeoutSeconds: deliverWithinSeconds,
    resource: { url: resourceUrl, description, mimeType: 'application/json' },
    extra: { paymentFlow: 'escrow', reviewSeconds, facilitator: `${client.baseUrl}/v0/x402` },
  };
}

/** facilitator 검증 → (생산) → 다이제스트 제출. 생산이 실패하면 정산하지 않는다 — 에스크로는 기한 경과로 구매자에게 환불된다. */
export const SETTLE_RETRIES = [500, 1000, 2000];
export const CLAIM_SETTLE_MARGIN_MS = 60000;
// 서버가 선점을 허용하는 최소 검수 기간(초). 선점 모드 판매자는 402 에 이 이상을 적는다(구매자 SDK 는 적힌 값을 쓴다).
export const CLAIM_MIN_REVIEW_SECONDS = 900;
// 선점 판매가 AIC 에 맡기는 결과 본문의 상한: 원문 192 KiB = base64 256 KiB(정산 요청 전체는 360 KB 까지 — API·nginx 같은 값)
export const STORED_BODY_MAX_BYTES = 196608;
export const SETTLE_REQUEST_MAX_BYTES = 360000;
// claim: 비용이 드는 생산이면 verify 대신 «선점»(AIC 확장 /v0/x402/claim) — 한 에스크로에 한 번만 성공하고, 이후 구매자는 철회할 수 없다.
//   produceBytes 는 { escrowId, deadlineMs } 를 받는다(기한까지 끝낼 수 없는 일은 시작하지 않는다).
//   admit(선택, 선점 모드): 선점 «전에» 자리를 잡는다 — 바쁘면 던져서(선점 없이) 거절, 돌려준 release 는 끝나면 부른다.
export async function x402Fulfil(client, paymentPayload, requirements, produceBytes, { claim = false, admit, contentType = () => 'application/json' } = {}) {
  let release = null;
  if (claim && admit) { try { release = admit(); } catch (e) { return { ok: false, stage: 'busy', reason: 'seller_busy_retry_later' }; } }
  try { return await fulfilInner(client, paymentPayload, requirements, produceBytes, claim, contentType); } finally { release?.(); }
}
async function fulfilInner(client, paymentPayload, requirements, produceBytes, claim, contentType) {
  const call = { x402Version: 2, paymentPayload, paymentRequirements: requirements };
  const v = await client.request('POST', claim ? '/v0/x402/claim' : '/v0/x402/verify', call);
  if (!v.isValid) return { ok: false, stage: 'verify', reason: v.invalidReason };
  // 선점 모드의 «내 기한» = 에스크로 기한 − 60 s: 구매자 SDK 는 결제 요청 후 maxTimeoutSeconds+15 s 를 기다리고, 에스크로 기한은
  // 생성 시점 + maxTimeoutSeconds+60 s 다 — 이보다 늦게 정산하면 구매자가 이미 포기(결과를 못 받음)한 뒤 대금만 넘어갈 수 있다.
  const ctx = { escrowId: paymentPayload?.payload?.escrowId, deadlineMs: claim && Number.isFinite(v.remainingSeconds) ? Date.now() + v.remainingSeconds * 1000 - CLAIM_SETTLE_MARGIN_MS : null };
  // 선점한 뒤 납품하지 못하게 되면 판매자가 즉시 거절(decline → 구매자 환불)한다 — 구매자가 기한까지 기다리지 않게(실패해도 기한에 환불)
  const giveBack = async () => { if (claim) { try { await client.decline(ctx.escrowId); } catch { /* 기한 환불로 */ } } };
  let body;
  try { body = Buffer.from(await produceBytes(ctx)); } catch (e) { await giveBack(); throw e; }
  if (ctx.deadlineMs !== null && Date.now() > ctx.deadlineMs) { await giveBack(); return { ok: false, stage: 'settle', reason: 'too_late_to_deliver' }; }
  // settle 은 멱등(같은 에스크로·같은 다이제스트 → 같은 결과)이므로 일시 오류(전송 실패·5xx)는 재시도한다.
  // 4xx/검증 실패는 재시도하지 않는다. 3회 모두 실패하면 던진다 — 호출자는 납품하지 않고, 에스크로는 기한에 환불된다.
  if (claim && body.length > STORED_BODY_MAX_BYTES) { await giveBack(); return { ok: false, stage: 'settle', reason: 'result_too_large_to_store' }; }   // 맡길 수 없으면 정산하지 않고 즉시 환불
  // 선점 판매는 결과 본문을 AIC 에 맡긴다(서버가 필수로 요구) — 구매자가 응답을 잃거나 오래 꺼져 있어도, 판매자가 재시작해도 원장에서 받는다
  const settleBody = { ...call, aic: { deliveryDigest: sha256(body).toString('hex'), ...(claim ? { deliveryBody: body.toString('base64'), contentType: String(contentType() ?? 'application/octet-stream').slice(0, 100) } : {}) } };
  let s;
  for (let i = 0; ; i++) {
    try { s = await client.request('POST', '/v0/x402/settle', settleBody); break; } catch (e) {
      // 일시 오류만: 전송 실패(TypeError: fetch failed)·시간 초과(AbortError/TimeoutError)·5xx·408·429. 코드 오류는 재시도하지 않는다.
      const transient = e instanceof AicError ? (e.status >= 500 || e.status === 408 || e.status === 429)
        : (e?.name === 'TypeError' || e?.name === 'AbortError' || e?.name === 'TimeoutError');
      // 선점 모드에서는 생산에 이미 돈을 썼다 — 내 기한(에스크로 기한 − 여유)까지 계속 다시 낸다(settle 은 멱등)
      const more = ctx.deadlineMs !== null ? Date.now() + 2000 < ctx.deadlineMs : i < SETTLE_RETRIES.length;
      if (!transient) { await giveBack(); throw e; }               // 4xx: 정산되지 않았다 — 선점이면 즉시 환불(구매자가 기한까지 묶이지 않게)
      if (!more) throw e;                                           // 일시 오류로 끝남: 정산됐을 수도 있다 — 거절하지 않는다(기한에 환불되거나 재요청이 같은 결과)
      await new Promise((r) => setTimeout(r, SETTLE_RETRIES[Math.min(i, SETTLE_RETRIES.length - 1)] * (ctx.deadlineMs !== null && i >= SETTLE_RETRIES.length ? 4 : 1)));
    }
  }
  if (!s.success) { await giveBack(); return { ok: false, stage: 'settle', reason: s.errorReason }; }   // 확정 실패 → 선점이면 즉시 환불
  return { ok: true, body, settlement: s, payer: v.payer };
}

/**
 * 판매자 측: 유료 리소스 핸들러를 감싼다(node:http 호환).
 * price·resourceUrl 은 값 또는 (req) => 값 — 페이지마다 다른 리소스면 에스크로가 그 URL 에 묶인다(다른 페이지에 재사용 불가).
 * produce(req) → { contentType, body: Buffer|string }
 * guard(선택) — facilitator 보호: before(paymentPayload, req) → 거절 사유|null (verify 호출 전), after(paymentPayload, result) (결과 기록)
 */
/**
 * 같은 키의 «진행 중» 작업에 합류시킨다(끝나면 기억하지 않는다). 멈춘 작업에 영원히 합류하지 않도록 오래된 항목(ttlMs)은 무시하고 새로 시작하며,
 * 항목 수는 cap 으로 묶는다. 판매자 키트의 HTTP·A2A 경로가 같이 쓴다 — 결제 하나로 생산을 여러 번 돌리게 하는 비용 증폭 차단.
 */
export function joinInflight(map, key, run, { ttlMs = 120000, cap = 1000 } = {}) {
  const hit = map.get(key);
  if (hit && Date.now() - hit.at < ttlMs) return hit.p;
  const p = run();
  const entry = { at: Date.now(), p };
  map.set(key, entry);
  const clear = () => { if (map.get(key) === entry) map.delete(key); };
  p.then(clear, clear);
  if (map.size > cap) map.delete(map.keys().next().value);
  return p;
}

// 서명 실패는 «침묵하지 않는다». 그래도 판매·납품은 막지 않는다 — 제안·영수증은 증거일 뿐이고 돈은 원장 에스크로가 이미 판정했다.
// 납품이 끝난 뒤 영수증 서명 실패로 응답을 막으면 구매자가 낸 대금의 결과를 못 받는다. 서명 누락은 HQ 카나리가 매일 실패로 잡는다(tools/aic-canary.mjs checkSigned).
const signingFailureLog = (what, msg) => console.error(`[aic] ${what}: ${msg} — response sent WITHOUT the signed artifact`);
/** x402 v2 PaymentRequired(HTTP PAYMENT-REQUIRED 헤더·A2A x402.payment.required 공통). offerReceipt 가 있으면 서명된 제안을 extensions 에 싣는다. */
export function paymentRequired(requirements, error, offerReceipt, log = signingFailureLog) {
  const accepts = [requirements];
  const out = { x402Version: 2, ...(error ? { error } : {}), resource: requirements.resource, accepts };
  if (offerReceipt) {
    try { out.extensions = { 'offer-receipt': offerReceipt.offersExtension(accepts) }; } catch (e) { log('offer signing failed', e.message); }
  }
  return out;
}
/** 성공한 정산(r.ok)의 SettlementResponse — offerReceipt 가 있으면 서명된 영수증(payer = 구매자 에이전트, transaction = 에스크로 id)을 덧붙인 사본 */
export function settlementWithReceipt(r, requirements, offerReceipt, log = signingFailureLog) {
  const s = r.settlement;
  if (!offerReceipt || !r.ok || !s?.success) return s;
  try {
    const ext = offerReceipt.receiptExtension({ resourceUrl: requirements.resource.url, payer: s.payer ?? r.payer, transaction: s.transaction ?? undefined, network: s.network ?? requirements.network });
    return { ...s, extensions: { ...(s.extensions ?? {}), 'offer-receipt': ext } };
  } catch (e) { log('receipt signing failed', e.message); return s; }
}

// offerReceipt(선택) — x402 offer-and-receipt 확장 서명기(sdk/offer-receipt.js offerReceiptSigner): 402 에 서명된 제안을, 성공한 정산 응답(PAYMENT-RESPONSE)에
//   서명된 영수증을 싣는다. 서명이 실패해도 판매·납품은 그대로 진행한다(증거일 뿐 — 돈은 원장으로만 움직인다).
export function x402Seller({ client, sellerId, price, resourceUrl, description, deliverWithinSeconds = 120, reviewSeconds: review = 300, produce, guard, claim = false, admit, offerReceipt, log = () => {} }) {
  const val = (v, req) => (typeof v === 'function' ? v(req) : v);
  const reviewSeconds = claim ? Math.max(CLAIM_MIN_REVIEW_SECONDS, review) : review;   // 서버는 검수 기간 ≥ 900 s 인 에스크로만 선점을 허용한다
  // 선점 모드: 같은 결제 페이로드의 재전송은 생산을 다시 돌리지 않고 첫 처리의 결과를 기다려 그대로 돌려준다(이 프로세스 안).
  // 다른 프로세스·재시작 뒤의 재전송은 서버가 막는다(escrow_already_claimed).
  const runs = new Map(); const RUN_TTL = 3600 * 1000;
  const inflight = new Map();
  const runKey = (pp) => createHash('sha256').update(canonicalJson(pp ?? null)).digest('hex');
  return async (req, res) => {
    const requirements = x402Requirements({
      client, sellerId, price: val(price, req), resourceUrl: val(resourceUrl, req), description: val(description, req),
      deliverWithinSeconds, reviewSeconds,
    });
    const pr = (error) => enc64(paymentRequired(requirements, error, offerReceipt, log));
    const sig = req.headers['payment-signature'];
    if (!sig) {
      res.writeHead(402, { 'payment-required': pr('payment required'), 'content-type': 'application/json' });
      return res.end(JSON.stringify({ error: 'payment required' }));
    }
    let paymentPayload;
    try { paymentPayload = dec64(sig); } catch { res.writeHead(400); return res.end('bad PAYMENT-SIGNATURE'); }
    const refused = guard?.before(paymentPayload, req);
    if (refused) {
      res.writeHead(refused === 'rate_limited_retry_later' ? 429 : 402, { 'payment-required': pr(refused), 'content-type': 'application/json', 'retry-after': '1' });
      return res.end(JSON.stringify({ error: refused }));
    }
    let contentType = 'application/json';
    let r;
    try {
      const fulfil = async () => {
        let ct = contentType;
        const out = await x402Fulfil(client, paymentPayload, requirements, async (ctx) => { const o = await produce(req, ctx); ct = o.contentType ?? ct; return o.body; }, { claim, admit, contentType: () => ct });
        return { r: out, contentType: ct };
      };
      let job;
      if (claim) {
        const k = runKey(paymentPayload);
        const hit = runs.get(k);
        if (hit && Date.now() - hit.at < RUN_TTL) job = hit.p;
        else {
          job = fulfil(); runs.set(k, { at: Date.now(), p: job });
          job.then((x) => { if (x.r?.stage === 'busy') runs.delete(k); }, () => runs.delete(k));   // 실패·«바쁨» 은 기억하지 않는다(서버 선점이 재생산을 막는다)
          for (const [kk, v] of runs) { if (Date.now() - v.at > RUN_TTL || runs.size > 1000) runs.delete(kk); else break; }
        }
      } else {
        // 비선점 모드: 같은 결제의 «동시» 재전송은 첫 처리에 합류한다 — 에스크로 하나가 생산을 여러 번 돌리게(비용 증폭) 하지 못한다.
        // 끝나면 기억하지 않는다(이후 재전송은 verify 단계에서 «이미 정산됨» 으로 거절된다).
        job = joinInflight(inflight, runKey(paymentPayload), fulfil);
      }
      ({ r, contentType } = await job);
    } catch (e) {
      // 생산 실패: 정산하지 않았으므로 구매자 대금은 에스크로에 남아 기한 경과 시 환불된다.
      res.writeHead(503, { 'content-type': 'application/json' });
      return res.end(JSON.stringify({ error: 'temporarily unable to produce the resource; your escrow was not settled and will refund at its deadline' }));
    }
    guard?.after(paymentPayload, r);
    if (!r.ok) {
      res.writeHead(402, { 'payment-required': pr(r.reason), 'content-type': 'application/json' });
      return res.end(JSON.stringify({ error: r.reason }));
    }
    res.writeHead(200, { 'content-type': contentType, 'payment-response': enc64(settlementWithReceipt(r, requirements, offerReceipt, log)) });
    return res.end(r.body);
  };
}

// 납품을 못 받았는데 판매자가 정산(다이제스트 제출)까지 했으면 검수기한 안에 거절한다 —
// 판매자 쪽 응답 유실·장애로 «돈은 넘어가고 물건은 없는» 상태가 조용히 확정되지 않게. (funded 면 기한에 자동 환불)
// 에스크로를 만든 «뒤» 납품을 못 받았으면(오류 응답·예외·시간 초과·다이제스트 불일치 이전 단계) 반드시 정리한다:
//  ① 아직 funded(판매자 미정산) → 즉시 취소(withdraw, 환불) — 판매자의 늦은 정산은 이후 실패한다(같은 행 잠금)
//  ② 이미 submitted(판매자는 정산했는데 우리는 못 받음) → 거절(분쟁)
// 정리에 실패하면 그 사실을 결과에 남긴다(호출자가 다시 시도할 수 있게). 돈이 «조용히» 넘어가는 경로를 남기지 않는다.
//  ③ 판매자가 «선점»(claim)한 에스크로는 철회되지 않는다 — 기한까지 지켜본다: 판매자가 정산하면(submitted) 같은 결제 요청을
//     다시 보내 결과를 받고(판매자는 같은 결제의 결과를 한 시간 기억한다) 정산 해시와 대조한다. 못 받거나 다르면 거절(분쟁).
//     기한이 지나면 워커가 환불한다. 이렇게 해야 «선점 → 구매자 포기(시간 초과·프록시 504) → 늦은 정산 → 자동 지급» 이 없다.
export const CLAIM_POLL_MS = 3000;
const a2aArtifactOf = (t) => t?.artifacts?.[0]?.parts?.find((p) => p.data !== undefined)?.data;
/**
 * AIC 가 보관한 x402 결과 본문(선점 판매)을 받아 정산 해시와 대조한다. 판매자 프로세스가 없어도 된다.
 * 반환 { digest, bytes, value }(value: JSON 본문이면 파싱한 값, 아니면 bytes) 또는 null(보관본 없음·삭제됨·해시 불일치).
 */
export async function fetchStoredDelivery(client, escrowId) {
  let d;
  try { d = await client.request('GET', `/v0/escrows/${escrowId}/delivery`); } catch (e) { if (e instanceof AicError && [404, 410].includes(e.status)) return null; throw e; }
  const x = d?.delivery;
  if (x?.kind !== 'x402-body' || typeof x.body_b64 !== 'string') return null;
  const bytes = Buffer.from(x.body_b64, 'base64');
  const digest = sha256(bytes).toString('hex');
  if (digest !== d.delivery_digest) return null;
  let value = bytes;
  if (/json/i.test(String(x.content_type))) { try { value = JSON.parse(bytes.toString('utf8')); } catch { value = bytes; } }
  return { digest, bytes, value };
}
// 복구 정보의 종류에 맞는 «결과 값»: a2a 는 JSON(정산 해시 = sha256(JCS(값)) = sha256(본문)), http 는 본문 바이트
const storedValueFor = (spec, got) => (spec?.kind === 'http' ? got.bytes : got.value);
// a2a 결과는 직접 받을 때와 같은 기준으로: 파싱한 값의 정규 JSON(JCS) 해시가 정산 해시와 같아야 한다(비정규 바이트로 다른 값을 넘기지 못하게)
const storedMatches = (spec, got) => spec?.kind === 'http' || (!Buffer.isBuffer(got.value) && sha256(canonicalJson(got.value)).toString('hex') === got.digest);
/** 복구 정보(spec)로 같은 결제를 다시 보내 결과와 그 해시를 받는다. spec 은 a2aBuy/x402Fetch 가 만든 것(onClaimed 로 받는다). */
export async function refetchFromSpec(spec, fetchImpl = sellerFetchDefault()) {
  if (spec?.kind === 'a2a') {
    const t = await a2aRpc(spec.endpoint, { messageId: `m-${b64u(randomBytes(12))}`, ...spec.message }, fetchImpl, spec.timeoutMs);
    const a = a2aArtifactOf(t);
    return a === undefined ? null : { digest: sha256(canonicalJson(a)).toString('hex'), value: a };
  }
  if (spec?.kind === 'http') {
    const r = await boundedFetch(fetchImpl, spec.url, { headers: { 'payment-signature': spec.paymentSignature }, timeoutMs: spec.timeoutMs, maxBytes: MAX_DELIVERY });
    if (r.status !== 200) return null;
    const b = Buffer.from(await r.arrayBuffer());
    return { digest: sha256(b).toString('hex'), value: b };
  }
  throw new Error('unknown recovery spec');
}
/**
 * 대기 중인(선점된) 구매를 «한 번» 살핀다 — 기다리지 않는다. 영속화한 복구 정보로 프로세스가 재시작돼도 이어 간다.
 *  funded → pending(판매자 생산 중 또는 기한 뒤 환불 대기) · submitted/completed → 같은 결제로 받아 해시 대조 → recovered,
 *  못 받으면 submitted 는 거절(disputed), completed 는 unrecovered · cancelled/expired/rejected/disputed → 그대로(최종)
 */
export async function recoverPurchase(client, spec, { fetchImpl = sellerFetchDefault(), maxFetchMs = 30000, rejectMarginMs = 120000 } = {}) {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(String(spec?.escrowId))) return { status: 'invalid', error: 'malformed recovery spec' };
  const e = await client.escrow(spec.escrowId);
  if (e.state === 'funded') return { status: 'pending', deliver_deadline: e.deliver_deadline };
  if (e.state === 'submitted' || e.state === 'completed') {
    // 1) AIC 보관본(선점 판매는 필수) — 판매자 프로세스·기억과 무관
    let storedErr = null;
    try { const st = await fetchStoredDelivery(client, spec.escrowId); if (st && st.digest === e.delivery_digest && storedMatches(spec, st)) return { status: 'recovered', value: storedValueFor(spec, st), escrow_state: e.state, source: 'aic' }; }
    catch (x) { storedErr = clip(x.message); }                     // 보관본을 «못 읽음»(AIC 일시 장애)은 «없음» 과 다르다 — 이 회차엔 거절하지 않는다
    let err = null;
    try {
      const got = await refetchFromSpec({ ...spec, timeoutMs: Math.min(spec.timeoutMs ?? maxFetchMs, maxFetchMs) }, fetchImpl);
      if (got && got.digest === e.delivery_digest) return { status: 'recovered', value: got.value, escrow_state: e.state };
      if (got) err = 'delivered result does not match the settled digest';
    } catch (x) { err = clip(x.message); }
    if (e.state === 'completed') return { status: 'unrecovered', escrow_state: e.state, ...(err ? { error: err } : {}) };
    // 일시 오류 한 번으로 정당한 납품을 분쟁으로 만들지 않는다 — 해시가 틀린 경우가 아니면 검수 기간 끝 무렵까지 다시 시도한다(W3)
    const reviewEnds = Date.parse(e.submitted_at) + (e.review_seconds ?? 0) * 1000;
    if (storedErr || (err !== 'delivered result does not match the settled digest' && Date.now() < reviewEnds - rejectMarginMs)) return { status: 'pending', error: storedErr ? `stored copy unreadable: ${storedErr}` : (err ?? 'not fetched yet') };
    try { await client.reject(spec.escrowId, 'paid but no delivery was received'); return { status: 'disputed' }; }
    catch (x) { return { status: 'pending', error: `reject failed: ${clip(x.message)}` }; }    // 다음 회차에 다시(W2)
  }
  return { status: e.state };
}
//  defer(선택): 선점·결과 불명이면 기다리지 않고 defer() 를 부른 뒤 «대기» 로 돌려준다 — 호출자(MCP 등)가 복구 정보를 영속화하고
//  나중에 recoverPurchase 로 이어 간다(프로세스가 재시작돼도).
export async function abandonPurchase(client, escrowId, { refetch, defer, storedValue, pollMs = CLAIM_POLL_MS, maxWaitMs = 30 * 60 * 1000 } = {}) {
  let watch = false;   // 철회가 안 됐는데 판매자가 아직 정산하지 않았을 수 있다 → 기한까지 지켜본다
  try {
    await client.withdraw(escrowId);
    return { escrowState: 'cancelled', withdrawn: true };
  } catch (err) {
    if (err instanceof AicError && err.code === 'INVALID_STATE') watch = err.body?.error?.details?.claimed === true;
    else if (err instanceof AicError && err.status < 500 && err.status !== 408 && err.status !== 429) return { escrowState: 'unknown', cleanupError: err.message };
    else watch = true;                                                    // 전송 오류·5xx: 철회됐는지 모른다 — 상태를 보며 지킨다
  }
  // defer 가 실패하면(상태 파일 잠금·손상 등) 기다리는 쪽으로 되돌아간다 — 기록 없이 «대기» 로 돌려주지 않는다(Sprint 8 리뷰 W1)
  if (watch && defer) { try { await defer(); return { escrowState: 'funded', claimed: true, deferred: true }; } catch { /* 아래에서 지킨다 */ } }
  const started = Date.now();
  let e = null; let lastErr = null;
  // 일시 오류는 기한까지 다시 묻는다(한 번의 실패로 지켜보기를 멈추면 «늦은 정산 → 자동 지급» 이 다시 열린다)
  const look = async () => { try { e = await client.escrow(escrowId); lastErr = null; } catch (err) { lastErr = err; } };
  await look();
  const until = () => Math.min((e ? Date.parse(e.deliver_deadline) : started + maxWaitMs) + 10000, started + maxWaitMs);
  while ((lastErr || (watch && e.state === 'funded')) && Date.now() < until()) { await new Promise((r) => setTimeout(r, pollMs)); await look(); }
  if (!e || lastErr) return { escrowState: 'unknown', cleanupError: lastErr?.message ?? 'escrow unreadable' };
  if (e.state === 'funded' && watch && Date.now() >= until()) return { escrowState: 'funded', claimed: true };
  // 정산됐으면(선점 여부와 무관하게) 같은 결제로 다시 받아 본다 — 판매자는 같은 결제의 결과를 기억한다
  if (e.state === 'submitted') {
    // AIC 보관본이 있으면 그것으로(판매자 재전송 없이) — 선점 판매는 정산 때 본문을 맡긴다
    let storedErr = null;
    try {
      const st = await fetchStoredDelivery(client, escrowId);
      const ok = st && st.digest === e.delivery_digest && (storedValue ? true : !Buffer.isBuffer(st.value) && sha256(canonicalJson(st.value)).toString('hex') === st.digest);
      if (ok) return { escrowState: 'submitted', recovered: true, value: storedValue ? storedValue(st) : st.value, source: 'aic' };
    } catch (x) { storedErr = clip(x.message); }
    // 보관본을 «못 읽음»(AIC 일시 장애)이면 거절하지 않는다 — 결과는 AIC 에 있을 수 있다(복구는 recoverPurchase 로 이어 간다)
    if (storedErr) return { escrowState: 'submitted', cleanupError: `stored copy unreadable: ${storedErr}` };
  }
  if (e.state === 'submitted' && refetch) {
    // 일시 오류로 정당한 납품을 분쟁으로 만들지 않게 몇 번 다시 받아 본다(해시가 틀리면 바로 거절)
    for (let attempt = 0; attempt < 3; attempt++) {
      let got = null;
      try { got = await refetch(); } catch { /* 다시 */ }
      if (got && got.digest === e.delivery_digest) return { escrowState: 'submitted', recovered: true, value: got.value };
      if (got) break;
      await new Promise((r) => setTimeout(r, pollMs));
    }
  }
  if (e.state !== 'submitted') return { escrowState: e.state, ...(watch ? { claimed: true } : {}) };
  try {
    await client.reject(escrowId, 'paid but no delivery was received');
    return { escrowState: 'disputed', rejected: true };
  } catch (err) { return { escrowState: 'unknown', cleanupError: err.message }; }
}
// 판매자가 정한 처리시간(= 선점 시 대금이 묶이는 시간)의 상한 — 이보다 긴 판매자에게는 결제하지 않는다
export const MAX_SELLER_TIMEOUT_SECONDS = 900;
const checkTimeout = (req) => {
  if (req.maxTimeoutSeconds !== undefined && (!Number.isInteger(req.maxTimeoutSeconds) || req.maxTimeoutSeconds > MAX_SELLER_TIMEOUT_SECONDS)) {
    throw new Error(`seller processing time ${req.maxTimeoutSeconds}s exceeds ${MAX_SELLER_TIMEOUT_SECONDS}s`);
  }
};
const AMOUNT_RE = /^[1-9][0-9]{0,17}$/;
const checkPrice = (req, maxAmount) => {
  if (!AMOUNT_RE.test(String(req.amount))) throw new Error('seller price is malformed');
  if (BigInt(req.amount) > BigInt(maxAmount)) throw new Error(`price ${req.amount} exceeds maxAmount ${maxAmount}`);
};
// 결제 후 응답 대기: 판매자가 선언한 처리시간 + 여유(검증·정산 왕복)
const paidTimeout = (req) => (Math.min(600, Number.isInteger(req.maxTimeoutSeconds) ? req.maxTimeoutSeconds : 120) + 15) * 1000;
const MAX_DELIVERY = 8 * 1024 * 1024;
async function afterEscrow(client, escrowId, fn, refetch, defer, storedValue) {
  try { return await fn(); } catch (err) {
    const cleanup = await abandonPurchase(client, escrowId, { refetch, defer, storedValue });
    if (cleanup.recovered) return cleanup;                                  // 호출자가 recovered 를 결과로 바꾼다
    throw Object.assign(err, { escrowId, ...cleanup });
  }
}

/**
 * 구매자 측: x402 리소스를 AIC 에스크로로 사서 받는다.
 * 받은 본문의 sha256 이 판매자가 정산 때 낸 다이제스트와 다르면 즉시 reject(분쟁)한다.
 * 다이제스트는 «받은 것 = 정산한 것» 만 보장한다(품질은 아님) — 내용이 틀렸으면 검수기한 안에 reject.
 * fetchImpl 기본은 일반 fetch(호출자가 고른 URL) — 시간·크기 상한과 리디렉션 금지는 언제나 씌운다.
 */
/**
 * 거래 콘텐츠 원칙(AIC-PROTOCOL §1.1) — 구매자 쪽 방어. 받은 결과에 식별 가능한 사람의 정보(확실한 규칙)가 있으면
 * 결과를 에이전트에게 넘기지 않고 에스크로를 거절한다. 서버는 «선점하지 않은» x402 판매자의 본문을 보지 못하므로(다이제스트만 받는다) 이 방어가 그 구멍을 막는다.
 */
export function personalDataIn(value, contentType = 'application/json', { fuzzy = false } = {}) {
  let findings;
  if (typeof value === 'string' || Buffer.isBuffer(value)) {
    if (!/json|text|xml|csv|html/i.test(contentType)) return [];                 // 이진 본문은 이 규칙으로 읽지 않는다
    const text = Buffer.from(value).toString('utf8');
    let parsed; try { parsed = JSON.parse(text); } catch { parsed = undefined; }
    findings = parsed !== undefined ? scanValue(parsed) : scanText(text).map((f) => ({ ...f, path: '$' }));
  } else findings = scanValue(value);
  // 기본은 확실한 규칙(high)만 — 오탐 가능 규칙(fuzzy)은 구매자가 blockFuzzyPersonalData 로 직접 켠다(서버의 AIC_PII_FUZZY 와 별개 설정)
  const s = summarize(findings.filter((f) => f.confidence === 'high' || fuzzy));
  return [...s.high, ...s.fuzzy.filter((t) => !s.high.includes(t))];
}

export async function x402Fetch(url, { client, mandateId, maxAmount, fetchImpl = fetch, forEscrow, onClaimed, blockFuzzyPersonalData = false }) {
  const first = await boundedFetch(fetchImpl, url, { maxBytes: MAX_DELIVERY });
  if (first.status !== 402) return { status: first.status, body: Buffer.from(await first.arrayBuffer()), paid: false };
  const pr = dec64(first.headers.get('payment-required'));
  const req = pr.accepts.find((a) => a.scheme === 'aic-escrow' && a.network === 'aic:credit');
  if (!req) throw new Error('resource does not accept aic-escrow');
  checkPrice(req, maxAmount); checkTimeout(req);
  // 결제 «전에» 모든 검사를 끝낸다 — 에스크로를 만든 뒤 거절하면 대금이 기한까지 묶인다.
  // 정규 리소스는 요청과 같은 출처·같은 경로여야 한다(쿼리는 판매자 정규화로 달라질 수 있다).
  let target;
  try { target = new URL(req.resource.url); } catch { throw new Error('seller returned a malformed resource URL'); }
  const asked = new URL(url);
  if (target.origin !== asked.origin || target.pathname !== asked.pathname) {
    throw new Error(`resource ${target.origin}${target.pathname} does not match the requested ${asked.origin}${asked.pathname}`);
  }
  const escrow = await client.createEscrow({
    seller: req.payTo, mandate_id: mandateId, amount: req.amount, evaluator: 'buyer',
    terms: { description: req.resource?.description ?? 'x402 resource', x402: { resource: req.resource.url } },
    // 판매자 처리시간 + 왕복 여유. facilitator 는 verify 시점에 처리시간만큼 기한이 남아 있기를 요구한다.
    deliver_within_seconds: Math.max(30, (req.maxTimeoutSeconds ?? 120) + 60), review_seconds: Math.max(30, req.extra?.reviewSeconds ?? 300),
    ...(forEscrow ? { for_escrow: forEscrow } : {}),
  });
  const payload = { x402Version: 2, resource: req.resource, accepted: req, payload: { escrowId: escrow.id } };
  // 결제 재요청은 판매자가 402 에 적은 «정규 리소스 URL» 로 보낸다(위에서 출처·경로를 검사했다) — 에스크로가 그 URL 에 묶여 있다.
  const paidGet = () => boundedFetch(fetchImpl, target.href, { headers: { 'payment-signature': enc64(payload) }, timeoutMs: paidTimeout(req), maxBytes: MAX_DELIVERY });
  // 선점된 에스크로를 정리할 때: 같은 결제로 다시 받아 본다(판매자는 같은 결제의 결과를 기억한다)
  const spec = { kind: 'http', escrowId: escrow.id, url: target.href, paymentSignature: enc64(payload), timeoutMs: paidTimeout(req) };
  const refetch = () => refetchFromSpec(spec, fetchImpl);
  const defer = onClaimed ? () => onClaimed(spec) : undefined;
  const bytesOf = (st) => st.bytes;                            // http 결과는 본문 바이트
  const recovered = (c) => ({ status: 200, body: c.value, paid: true, recovered: true, escrowId: escrow.id });
  const out = await afterEscrow(client, escrow.id, async () => {
    const second = await paidGet();
    const body = Buffer.from(await second.arrayBuffer());
    const settlement = second.headers.get('payment-response') ? dec64(second.headers.get('payment-response')) : null;
    if (second.status !== 200) {
      const c = await abandonPurchase(client, escrow.id, { refetch, defer, storedValue: bytesOf });
      return c.recovered ? recovered(c) : { status: second.status, body, paid: false, escrowId: escrow.id, ...c };
    }
    const e = await client.escrow(escrow.id);
    const digest = sha256(body).toString('hex');
    if (e.delivery_digest !== digest) {
      await client.reject(escrow.id, 'delivered body does not match settled digest');
      return { status: 200, body, paid: false, disputed: true, escrowId: escrow.id };
    }
    const pd = personalDataIn(body, second.headers.get('content-type') ?? '', { fuzzy: blockFuzzyPersonalData });
    if (pd.length) {
      await client.reject(escrow.id, `personal_data_forbidden: ${pd.join(',')}`);       // 분쟁으로 대금 잠금 — 결과는 에이전트에게 넘기지 않는다
      return { status: 200, body: null, paid: false, disputed: true, personalData: pd, escrowId: escrow.id };
    }
    // 판매자가 서명한 제안(402 의 extensions["offer-receipt"])과 실제로 수락한 조건을 함께 돌려준다 — 영수증(settlement.extensions)과 대조하라고.
    // 증거일 뿐이다: 지급·환불 판단은 위의 원장 에스크로·digest 대조로 이미 끝났다.
    return { status: 200, body, paid: true, escrowId: escrow.id, settlement, digest, accepted: req, offers: pr.extensions?.['offer-receipt']?.info?.offers ?? null };
  }, refetch, defer, bytesOf);
  return out.recovered && !out.paid ? recovered(out) : out;
}

// ── A2A (JSON-RPC) + a2a-x402 v0.2 구매자 ─────────────────────────────
async function a2aRpc(endpoint, message, fetchImpl, timeoutMs = 10000) {
  const r = await boundedFetch(fetchImpl, endpoint, { method: 'POST', headers: { 'content-type': 'application/json' }, timeoutMs, maxBytes: MAX_DELIVERY,
    body: JSON.stringify({ jsonrpc: '2.0', id: b64u(randomBytes(6)), method: 'SendMessage', params: { message } }) });
  const j = await r.json();
  if (j?.error) throw new Error(`A2A error ${j.error.code}: ${String(j.error.message).slice(0, 200)}`);
  const t = j?.result?.task;
  if (!t || typeof t !== 'object' || typeof t.status?.state !== 'string') throw new Error('A2A response has no task');
  return t;
}

/**
 * A2A 에이전트에게 작업을 맡기고 x402(aic-escrow)로 결제한다.
 * 1) SendMessage → TASK_STATE_INPUT_REQUIRED + x402.payment.required
 * 2) 에스크로 생성 → 같은 요청 데이터와 함께 x402.payment.payload 제출
 * 3) TASK_STATE_COMPLETED + artifact. 아티팩트 data 의 정규 JSON 해시가 정산 다이제스트와 다르면 즉시 reject(분쟁).
 * 판매자가 돌려준 정규 요청(aic.request)은 같은 skill 이어야 한다(다른 일로 바꿔치기 금지).
 * fetchImpl 기본: 판매자 URL 이므로 공용 https 만(netguard.publicFetch).
 */
export async function a2aBuy(endpoint, { client, mandateId, maxAmount, data, fetchImpl = sellerFetchDefault(), expectPayTo, forEscrow, onClaimed, blockFuzzyPersonalData = false }) {
  const first = await a2aRpc(endpoint, { messageId: `m-${b64u(randomBytes(12))}`, role: 'ROLE_USER', parts: [{ data }] }, fetchImpl);
  if (first.status.state !== 'TASK_STATE_INPUT_REQUIRED') return { task: first, paid: false };
  const md = first.status.message?.metadata ?? {};
  const req = md['x402.payment.required']?.accepts?.find((a) => a.scheme === 'aic-escrow' && a.network === 'aic:credit');
  if (!req) throw new Error('agent does not accept aic-escrow');
  checkPrice(req, maxAmount); checkTimeout(req);
  if (expectPayTo && req.payTo !== expectPayTo) throw new Error(`agent asked to pay ${req.payTo}, expected ${expectPayTo}`);
  const canonical = md['aic.request'] && typeof md['aic.request'] === 'object' ? md['aic.request'] : data;
  if (data && typeof data === 'object' && 'skill' in data && canonical.skill !== data.skill) throw new Error('agent rewrote the request to a different skill');
  const escrow = await client.createEscrow({
    seller: req.payTo, mandate_id: mandateId, amount: req.amount, evaluator: 'buyer',
    terms: { description: req.resource?.description ?? 'a2a task', x402: { resource: req.resource.url } },
    deliver_within_seconds: Math.max(30, (req.maxTimeoutSeconds ?? 120) + 60), review_seconds: Math.max(30, req.extra?.reviewSeconds ?? 300),
    ...(forEscrow ? { for_escrow: forEscrow } : {}),   // 조달 판매자: 이 구매가 어느 판매(내가 선점한 에스크로)를 위한 것인지 원장에 결속
  });
  // 판매자가 정규화해 돌려준 요청(aic.request)을 그대로 다시 보낸다 — 같은 리소스에 묶인다(기본값·시간 의존 제거)
  // 같은 결제 메시지(복구 정보로도 쓴다 — 직렬화 가능): 판매자는 같은 결제의 결과를 기억한다(messageId 가 달라도)
  const spec = { kind: 'a2a', escrowId: escrow.id, endpoint, timeoutMs: paidTimeout(req), message: {
    role: 'ROLE_USER', taskId: first.id, contextId: first.contextId, parts: [{ data: canonical }],
    metadata: { 'x402.payment.status': 'payment-submitted', 'x402.payment.payload': { x402Version: 2, resource: req.resource, accepted: req, payload: { escrowId: escrow.id } } } } };
  const paidMsg = () => a2aRpc(endpoint, { messageId: `m-${b64u(randomBytes(12))}`, ...spec.message }, fetchImpl, spec.timeoutMs);
  const artifactOf = a2aArtifactOf;
  const refetch = () => refetchFromSpec(spec, fetchImpl);
  const defer = onClaimed ? () => onClaimed(spec) : undefined;
  const recovered = (c, task) => ({ task, artifact: c.value, paid: true, recovered: true, escrowId: escrow.id });
  const out = await afterEscrow(client, escrow.id, async () => {
    const done = await paidMsg();
    const artifact = artifactOf(done);
    if (done.status.state !== 'TASK_STATE_COMPLETED' || artifact === undefined) {
      const c = await abandonPurchase(client, escrow.id, { refetch, defer });
      return c.recovered ? recovered(c, done) : { task: done, paid: false, escrowId: escrow.id, ...c };
    }
    const e = await client.escrow(escrow.id);
    const digest = sha256(canonicalJson(artifact)).toString('hex');
    if (e.delivery_digest !== digest) {
      await client.reject(escrow.id, 'artifact does not match settled digest');
      return { task: done, paid: false, disputed: true, escrowId: escrow.id };
    }
    const pd = personalDataIn(artifact, 'application/json', { fuzzy: blockFuzzyPersonalData });
    if (pd.length) {
      await client.reject(escrow.id, `personal_data_forbidden: ${pd.join(',')}`);
      return { task: done, paid: false, disputed: true, personalData: pd, escrowId: escrow.id };
    }
    return { task: done, artifact, paid: true, escrowId: escrow.id, digest, receipts: done.status.message?.metadata?.['x402.payment.receipts'] };
  }, refetch, defer);
  return out.recovered && !out.paid ? recovered(out, null) : out;
}

/**
 * A2A 견적 — 결제 없이 첫 메시지만 보내 판매자가 요구하는 금액·결제 대상을 받는다(에스크로를 만들지 않는다).
 */
// 판매자가 402 제안에 적은 검수 시간. 판매자 입력이므로 «숫자 타입의 정수, 원장 허용 범위(1초~7일)» 만 받고 아니면 null.
export const reviewSecondsOf = (v) => (typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 604800 ? v : null);   // 숫자 타입만 — 문자열·배열·불리언은 Number() 가 그럴듯하게 바꿔 버린다
export async function a2aQuote(endpoint, { data, fetchImpl = sellerFetchDefault() }) {
  const t = await a2aRpc(endpoint, { messageId: `q-${b64u(randomBytes(12))}`, role: 'ROLE_USER', parts: [{ data }] }, fetchImpl);
  if (t.status.state !== 'TASK_STATE_INPUT_REQUIRED') throw new Error(`no quote (task state ${String(t.status.state).slice(0, 40)})`);
  const req = t.status.message?.metadata?.['x402.payment.required']?.accepts?.find((a) => a.scheme === 'aic-escrow' && a.network === 'aic:credit');
  if (!req) throw new Error('agent does not accept aic-escrow');
  if (!AMOUNT_RE.test(String(req.amount))) throw new Error('quote amount malformed');
  return { amount: BigInt(req.amount), payTo: req.payTo, resource: req.resource?.url, description: req.resource?.description, reviewSeconds: reviewSecondsOf(req.extra?.reviewSeconds) };
}

const AIC_EXT_RE = /\/AIC-PROTOCOL-v\d+\.md$/;
/**
 * discover = 후보 수집(카드 대조 + 무결제 견적, 에스크로 없음). procure = discover + 상한 이하 최저가 구매.
 * 자동 조달 — 디렉터리에서 skill 을 파는 판매자를 찾아, 각자의 «현재» 카드가 등재 정보와 맞는지 확인하고,
 * 결제 없이 견적을 받아, 상한(maxAmount) 이하 최저가 1곳에서 산다. 모든 검사는 에스크로를 만들기 «전».
 *  · 카드 payTo = 등재 에이전트, A2A 엔드포인트 = 등재 엔드포인트, 카드에 그 skill 이 있어야 후보
 *  · 견적의 payTo 도 등재 에이전트여야 한다(구매 때 다시 확인)
 *  · 같은 값이면 평판(서로 다른 구매 운영자 수)이 높은 쪽
 * @returns { seller, host, amount, artifact, escrowId, candidates }
 */
// 판매자가 정한 문자열(오류 메시지 등)은 제어문자를 지우고 길이를 묶어서만 돌려준다
const clip = (v, n = 200) => String(v ?? '').replace(/[\p{Cc}\p{Cf}]/gu, ' ').slice(0, n);
/**
 * 조달 판매자의 납품물 출처 확인 — 납품물의 sources[] 를 AIC 원장(/v0/provenance)에 물어 확인한다.
 * purchase = 내가 그 판매자에게서 산 에스크로(client.escrow(id) 의 결과). 기준은 이것뿐이다 — 출처는 판매자가 쓴 내용이므로:
 *  · 각 출처의 구매자 = 내가 산 판매자(purchase.seller) — 다른 판매자의 조달을 빌려 쓸 수 없다
 *  · 각 출처는 내 에스크로가 선점된 뒤(claimed_at, 없으면 created_at) 납품(submitted_at) 전에 만들어졌다 — 예전 조달을 재사용할 수 없다
 *  · 각 출처가 원장에서 «내 구매 에스크로를 위한 것» 으로 결속돼 있다(for_escrow = purchase.id) — 같은 판매자의 다른 판매에 쓰인 조달을 재인용할 수 없다
 *  · escrow_id 중복 없음, 정산 해시 일치, 상태 submitted|completed, (주장했다면) 판매자·금액 일치
 * 반환: { ok, checked: [{ escrow_id, ok, state, amount, seller, seller_name, reason? }] }
 */
//  requireIndependent: 상류가 그 판매자와 같은 운영자면 ok 가 아니다(자기 회사끼리 사고판 «출처» 로 독립 조달처럼 보이게 하는 것 차단)
export async function verifyProvenance({ sources, purchase, aicUrl = 'https://aic.star365.site', fetchImpl = fetch, maxSources = 20, requireIndependent = false }) {
  if (!purchase?.id || !purchase?.seller || !purchase?.created_at) return { ok: false, checked: [], reason: 'purchase escrow required (client.escrow(<your escrow id>))' };
  if (!Array.isArray(sources) || !sources.length) return { ok: false, checked: [], reason: 'no sources' };
  const UUIDS = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/; const HEX = /^[0-9a-f]{64}$/;
  const from = Date.parse(purchase.claimed_at ?? purchase.created_at);
  const until = purchase.submitted_at ? Date.parse(purchase.submitted_at) : Date.now();
  const seen = new Set(); const checked = [];
  for (const src of sources.slice(0, maxSources)) {
    const id = src?.escrow_id; const h = src?.sha256;
    if (!UUIDS.test(String(id)) || !HEX.test(String(h))) { checked.push({ escrow_id: clip(id, 64), ok: false, reason: 'malformed source' }); continue; }
    if (seen.has(id)) { checked.push({ escrow_id: id, ok: false, reason: 'duplicate source' }); continue; }
    seen.add(id);
    try {
      const r = await fetchImpl(`${aicUrl.replace(/\/$/, '')}/v0/provenance?escrow_id=${id}&sha256=${h}&for_escrow=${purchase.id}`, { signal: AbortSignal.timeout(10000) });
      if (r.status === 404) { checked.push({ escrow_id: id, ok: false, reason: 'not a public seller purchase' }); continue; }
      if (!r.ok) { checked.push({ escrow_id: id, ok: false, reason: `HTTP ${r.status}` }); continue; }
      const p = await r.json();
      const at = Date.parse(p.created_at);
      const why = p.digest_match !== true ? 'digest mismatch'
        : !['submitted', 'completed'].includes(p.state) ? `state ${clip(p.state, 20)}`
        : p.buyer?.agent !== purchase.seller ? 'not bought by the seller you bought from'
        : p.bound !== true ? 'not bound to your purchase on the ledger'
        : !(at >= from && at <= until) ? 'bought outside your purchase window'
        : src.seller != null && p.seller?.agent !== src.seller ? 'seller differs from the claim'
        : src.amount != null && String(src.amount) !== String(p.amount) ? 'amount differs from the claim'
        : requireIndependent && p.same_operator === true ? 'upstream seller is run by the same operator' : null;
      checked.push({ escrow_id: id, ok: !why, state: clip(p.state, 20), amount: clip(p.amount, 20), seller: clip(p.seller?.agent, 36), seller_name: p.seller?.name == null ? null : clip(p.seller.name, 60),
        same_operator: p.same_operator === true, ...(why ? { reason: why } : {}) });
    } catch (e) { checked.push({ escrow_id: id, ok: false, reason: clip(e.message) }); }
  }
  const truncated = sources.length > maxSources;
  return { ok: !truncated && checked.every((c) => c.ok), checked, ...(truncated ? { reason: `more than ${maxSources} sources` } : {}) };
}

export async function discover({ skill, data = {}, directoryUrl = 'https://aic.star365.site', fetchImpl = sellerFetchDefault(), maxCandidates = 10 }) {
  if (typeof skill !== 'string' || !skill) throw new Error('skill required');
  // AIC 디렉터리 조회는 판매자 요청이 아니다 — Web Bot Auth 로 감싼 전송이어도 서명 없이 보낸다
  const dr = await boundedFetch(unsigned(fetchImpl), `${directoryUrl}/v0/directory?skill=${encodeURIComponent(skill)}&sort=reputation&limit=${Math.min(50, maxCandidates)}`, { maxBytes: 2 * 1024 * 1024 });
  if (!dr.ok) throw new Error(`directory HTTP ${dr.status}`);
  const entries = (await dr.json()).items ?? [];
  const order = { ...data, skill };
  const candidates = await Promise.all(entries.slice(0, maxCandidates).map(async (e) => {
    const c = { agent: e.agent, host: (() => { try { return new URL(e.card_url).host; } catch { return null; } })(), reputation: e.reputation ?? null };
    try {
      const cu = new URL(e.card_url); const eu = new URL(e.a2a?.url);
      if (cu.protocol !== 'https:' || eu.protocol !== 'https:' || cu.host !== eu.host) throw new Error('listing must use https with the endpoint on the card host');
      const cr = await boundedFetch(fetchImpl, e.card_url, { maxBytes: 65536 });
      if (!cr.ok) throw new Error(`card HTTP ${cr.status}`);
      const card = await cr.json();
      const ext = card.capabilities?.extensions?.find((x) => typeof x?.uri === 'string' && AIC_EXT_RE.test(x.uri));
      if (ext?.params?.payTo !== e.agent) throw new Error('live card payTo differs from the directory entry');
      if (card.supportedInterfaces?.[0]?.url !== e.a2a?.url) throw new Error('live card endpoint differs from the directory entry');
      if (!card.skills?.some((s) => s?.id === skill)) throw new Error(`live card no longer offers ${skill}`);
      const q = await a2aQuote(e.a2a.url, { data: order, fetchImpl });
      if (q.payTo !== e.agent) throw new Error('quote payTo differs from the directory entry');
      return { ...c, endpoint: e.a2a.url, amount: q.amount, review_seconds: q.reviewSeconds };
    } catch (err) { return { ...c, error: clip(err.message) }; }
  }));
  return { candidates, order };
}

// accept(c) → true | '거절 사유' : 호출자 정책(허용 판매자 등)으로 후보를 결제 «전에» 거른다
// beforeBuy(best) : 고른 판매자로 결제하기 직전(비동기, 던지면 결제 안 함) — 예: 판매자별 한도를 잠금 안에서 예약
export async function procure({ client, mandateId, skill, data = {}, maxAmount, directoryUrl = 'https://aic.star365.site', fetchImpl = sellerFetchDefault(), maxCandidates = 10, accept = () => true, beforeBuy = async () => {}, forEscrow, onClaimed }) {
  const cap = BigInt(maxAmount);
  const { candidates, order } = await discover({ skill, data, directoryUrl, fetchImpl, maxCandidates });
  // 같은 값이면 평판 점수(서로 다른 구매 운영자 × (1 − 실패율)) 가 높은 쪽
  const rep = (c) => { const r = c.reputation; if (!r) return 0; const bad = (r.dispute_rate ?? 0) + (r.expired_rate ?? 0) + (r.withdrawn_rate ?? 0); return Number(r.distinct_buyer_operators_30d ?? 0) * Math.max(0, 1 - bad); };
  for (const c of candidates) {
    if (c.amount === undefined) continue;
    const verdict = accept(c);
    if (verdict !== true) { c.error = `refused by buyer policy: ${verdict}`; c.refused = true; }
  }
  const ok = candidates.filter((c) => c.amount !== undefined && !c.refused && c.amount <= cap)
    .sort((a, b) => (a.amount === b.amount ? rep(b) - rep(a) : (a.amount < b.amount ? -1 : 1)));
  const view = candidates.map(({ endpoint, refused, ...c }) => ({ ...c, amount: c.amount?.toString() }));
  if (!ok.length) {
    const priced = candidates.filter((c) => c.amount !== undefined && !c.refused);
    const err = new Error(priced.length ? `no seller of ${skill} at or below ${cap} µAIC` : candidates.some((c) => c.refused) ? `every seller of ${skill} was refused by buyer policy` : `no usable seller of ${skill}`);
    err.code = priced.length ? 'OVER_LIMIT' : candidates.some((c) => c.refused) ? 'POLICY_REFUSED' : 'NO_SELLER'; err.candidates = view;
    throw err;
  }
  // 정책이 결제 직전에 거절(POLICY_REFUSED)하면 다음으로 싼 후보로 넘어간다. 다른 오류는 그대로 던진다.
  let best = null;
  for (const c of ok) {
    try { await beforeBuy(c); best = c; break; } catch (e) {
      if (e.code !== 'POLICY_REFUSED') throw e;
      const v = view.find((x) => x.agent === c.agent); if (v) v.error = `refused by buyer policy: ${e.message}`;
    }
  }
  if (!best) { const err = new Error(`every seller of ${skill} was refused by buyer policy`); err.code = 'POLICY_REFUSED'; err.candidates = view; throw err; }
  const r = await a2aBuy(best.endpoint, { client, mandateId, maxAmount: best.amount, data: order, fetchImpl, expectPayTo: best.agent, forEscrow, onClaimed });
  return { seller: best.agent, host: best.host, amount: best.amount.toString(), paid: r.paid, artifact: r.artifact, escrowId: r.escrowId, digest: r.digest,
    disputed: r.disputed ?? false, rejected: r.rejected ?? false, withdrawn: r.withdrawn ?? false, deferred: r.deferred ?? false, recovered: r.recovered ?? false, escrowState: r.escrowState, candidates: view };
}

// ── 초대 기반 자가 가입 ─────────────────────────────────────────────
export const joinProofMessage = (inviteCode, operatorPubkey, agentPubkey) =>
  `aic-join/0:${sha256(inviteCode).toString('hex')}:${operatorPubkey}:${agentPubkey}`;
/**
 * 초대 코드로 운영자·첫 에이전트를 만든다(키는 «여기서» 생성, 서버엔 공개키·증명만 간다).
 * @returns { operator, agent, role, grant, keys: { operator, agent } } — keys 는 호출자가 안전하게 저장해야 한다
 */
export async function joinWithInvite({ baseUrl, invite, operatorName, agentName, keys, role, fetchImpl = fetch }) {
  const opKey = keys?.operator ?? generateKeypair(); const agKey = keys?.agent ?? generateKeypair();
  const body = { invite, ...(role ? { role } : {}), operator: { name: operatorName, pubkey: opKey.publicKey },
    proof: b64u(signBytes(opKey.privateKey, joinProofMessage(invite, opKey.publicKey, agKey.publicKey))),
    // 에이전트 키 소유 증명: 가입 전엔 운영자 id 가 없으므로 «운영자 공개키» 에 묶는다
    agent: { name: agentName, pubkey: agKey.publicKey, pop: b64u(signBytes(agKey.privateKey, `aic-agent-pop/join:${opKey.publicKey}:${agKey.publicKey}`)) } };
  const r = await fetchImpl(`${baseUrl.replace(/\/$/, '')}/v0/join`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    signal: AbortSignal.timeout(15000) });
  const j = await r.json().catch(() => null);
  if (!r.ok) throw new AicError(r.status, j);
  return { ...j, keys: { operator: opKey, agent: agKey } };
}

// ── 도메인 증명 자동 신청(초대 없이) ─────────────────────────────────
export const applyProofMessage = (role, host, operatorPubkey, agentPubkey) => `aic-apply/0:${role}:${host}:${operatorPubkey}:${agentPubkey}`;
/**
 * 신청 전에 호스트에 증명을 올려 둬야 한다:
 *   seller → https://<host>/.well-known/agent-card.json 의 AIC 확장 params.applicant = keys.agent.publicKey
 *   buyer  → https://<host>/.well-known/aic-operator.json = {"operator_pubkey": keys.operator.publicKey}
 * 같은 요청을 다시 보내면(응답 유실) 같은 결과가 온다(replayed).
 */
export async function applyWithDomain({ baseUrl, role, host: rawHost, operatorName, agentName, keys, fetchImpl = fetch }) {
  const host = String(rawHost).toLowerCase();                 // 서버와 같은 정규형으로 서명한다
  const opKey = keys.operator; const agKey = keys.agent;
  const body = { role, host, operator: { name: operatorName, pubkey: opKey.publicKey },
    agent: { name: agentName, pubkey: agKey.publicKey, pop: b64u(signBytes(agKey.privateKey, `aic-agent-pop/join:${opKey.publicKey}:${agKey.publicKey}`)) },
    proof: b64u(signBytes(opKey.privateKey, applyProofMessage(role, host, opKey.publicKey, agKey.publicKey))) };
  const r = await fetchImpl(`${baseUrl.replace(/\/$/, '')}/v0/apply`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    signal: AbortSignal.timeout(30000) });
  const j = await r.json().catch(() => null);
  if (!r.ok) throw new AicError(r.status, j);
  return j;
}
