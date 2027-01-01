// 주인이 서명한 허가서. 채굴 동의와 지출 한도는 여기에만 있고, 에이전트나 MCP 가 바꿀 수 없다.
import { spawnSync } from 'node:child_process';
import { createHash, createPrivateKey, createPublicKey, randomBytes, sign, verify } from 'node:crypto';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { MAX_SAT, Refused } from './util.js';

// 서명 둘(Ed25519 + ML-DSA-44)이 모두 맞아야 주인의 허가서다. 한쪽이 깨져도 다른 쪽이 남는다.
const TYPE = 'coin-agent-policy/2'; const ALG = 'Ed25519+ML-DSA-44'; const TYP = 'coin-agent-policy+jws';
const ED_PUB = 32; const ED_SIG = 64; const ML_PUB = 1312; const ML_SIG = 2420;
const b64u = (b) => Buffer.from(b).toString('base64url');
const PKCS8 = Buffer.from('302e020100300506032b657004220420', 'hex');
const SPKI = Buffer.from('302a300506032b6570032100', 'hex');
const bad = (m) => { throw new Refused('BAD_POLICY', m); };

/** Node 22 에는 ML-DSA 가 없다. 노드와 함께 빌드한 quagentum-pq(tools/build.sh 의 기본 빌드 폴더 build-q)에 맡긴다. 비밀값은 명령줄이 아니라 표준 입력으로만 준다. */
const tool = () => process.env.COIN_AGENT_PQ ?? join(dirname(fileURLToPath(import.meta.url)), '../build-q/bin/quagentum-pq');
function pq(...words) {
  const r = spawnSync(tool(), [], { input: `${words.join(' ')}\n`, encoding: 'utf8', timeout: 30_000 });
  if (r.error) throw new Error(`could not run ${tool()}: ${r.error.message}`);
  if (r.status !== 0) throw new Error('quagentum-pq refused the request');
  return r.stdout.trim();
}
function ownerKeys(seedHex) {
  if (!/^[0-9a-f]{64}$/.test(seedHex)) throw new Error('not an owner key');
  const part = (label) => createHash('sha256').update(`coin-agent-owner/2/${label}`).update(Buffer.from(seedHex, 'hex')).digest();
  const ed = createPrivateKey({ key: Buffer.concat([PKCS8, part('ed25519')]), format: 'der', type: 'pkcs8' }); const ml = part('ml-dsa-44').toString('hex');
  return { ed, ml, pub: Buffer.concat([createPublicKey(ed).export({ format: 'der', type: 'spki' }).subarray(-ED_PUB), Buffer.from(pq('key', 'ml', ml), 'hex')]) };
}
// 공개키 둘(1,344바이트)을 손으로 옮기지 않도록 지문만 적어 두고, 공개키는 허가서에 동봉한다
const idOf = (pub) => createHash('sha256').update(pub).digest('hex');

export function newOwnerKey(seed = randomBytes(32).toString('hex')) { return { privateKey: seed, publicKey: idOf(ownerKeys(seed).pub) }; }

const int = (v, name, min, max) => (Number.isSafeInteger(v) && v >= min && v <= max ? v : bad(`${name} must be an integer between ${min} and ${max}`));
const only = (o, name, keys) => { if (!o || typeof o !== 'object' || Array.isArray(o)) bad(`${name} is missing`); for (const k of Object.keys(o)) if (!keys.includes(k)) bad(`${name}.${k} is not a known field`); return o; };
const MAX = MAX_SAT;

/** 모르는 항목이 있으면 거절한다 — 오타 난 한도가 «한도 없음» 으로 읽히면 안 된다. */
export function checkPolicy(p) {
  only(p, 'policy', ['type', 'agent', 'version', 'issued_at', 'expires_at', 'mining', 'spending', 'selling', 'phone', 'exchange']);
  if (p.type !== TYPE) bad(`type must be ${TYPE}`);
  if (typeof p.agent !== 'string' || !p.agent) bad('agent is missing');
  int(p.version, 'version', 1, 1e9); int(p.issued_at, 'issued_at', 1, 1e11); int(p.expires_at, 'expires_at', p.issued_at + 1, 1e11);
  const m = only(p.mining, 'mining', ['allowed', 'cpu_percent', 'memory', 'max_temp_c', 'max_other_load_percent', 'provider_permits_mining', 'test_interval_seconds']);
  if (typeof m.allowed !== 'boolean') bad('mining.allowed must be true or false');
  if (m.allowed) {
    int(m.cpu_percent, 'mining.cpu_percent', 1, 6400); int(m.max_temp_c, 'mining.max_temp_c', 40, 100); int(m.max_other_load_percent, 'mining.max_other_load_percent', 1, 100);
    if (!['auto', 'light', 'fast'].includes(m.memory)) bad('mining.memory must be auto, light or fast');
    if (m.provider_permits_mining !== undefined && typeof m.provider_permits_mining !== 'boolean') bad('mining.provider_permits_mining must be true or false');
    if (m.test_interval_seconds !== undefined) int(m.test_interval_seconds, 'mining.test_interval_seconds', 1, 86400);
  }
  const s = only(p.spending, 'spending', ['per_payment_sat', 'per_day_sat', 'per_seller_day_sat', 'max_fee_sat', 'escrow_from_sat', 'sellers', 'withdraw']);
  for (const k of ['per_payment_sat', 'per_day_sat', 'per_seller_day_sat', 'escrow_from_sat']) int(s[k], `spending.${k}`, 0, MAX);
  int(s.max_fee_sat, 'spending.max_fee_sat', 1, 100_000_000);
  if (!Array.isArray(s.sellers) || !s.sellers.every((x) => typeof x === 'string' && x)) bad('spending.sellers must be a list of agent ids, or ["any"]');
  if (p.phone !== undefined) { const ph = only(p.phone, 'phone', PHONE_KEYS); for (const k of PHONE_KEYS) int(ph[k], `phone.${k}`, 0, MAX); }
  if (s.withdraw !== undefined) {
    // 주소는 한 번씩만 쓴다. 같은 주소로 계속 받으면 첫 지출 뒤로는 공개키가 드러난 주소에 돈이 쌓인다
    const w = only(s.withdraw, 'spending.withdraw', ['addresses', 'keep_sat', 'min_sat']);
    if (!Array.isArray(w.addresses) || !w.addresses.length || w.addresses.length > 100 || !w.addresses.every((x) => typeof x === 'string' && /^[a-z0-9]{14,120}$/.test(x)) || new Set(w.addresses).size !== w.addresses.length) bad('spending.withdraw.addresses must be a list of 1 to 100 different addresses');
    int(w.keep_sat, 'spending.withdraw.keep_sat', 0, MAX); int(w.min_sat, 'spending.withdraw.min_sat', 100_000, MAX);
  }
  if (typeof only(p.selling, 'selling', ['allowed']).allowed !== 'boolean') bad('selling.allowed must be true or false');
  if (p.exchange !== undefined) {
    // 코인 ↔ AIC 교환. AIC 를 잠글 권한(위임서)은 주인이 AIC 에서 한 번 발급하고, 여기에는 그 번호와 하루 한도·가격 한계만 둔다
    const x = only(p.exchange, 'exchange', ['mandate_id', 'sell', 'buy']);
    if (x.sell === undefined && x.buy === undefined) bad('exchange needs sell, buy or both');
    if (x.sell !== undefined) {
      const v = only(x.sell, 'exchange.sell', ['max_sat_per_day', 'min_price_micro', 'auto']); int(v.max_sat_per_day, 'exchange.sell.max_sat_per_day', 4000, MAX); int(v.min_price_micro, 'exchange.sell.min_price_micro', 1, Number.MAX_SAFE_INTEGER);
      // 자동 판매(선택): 채굴한 코인 중 share_pct% 를, 1코인 price_micro µAIC 이상에, chunk_sat 씩. 값은 위의 최저가보다 낮을 수 없다
      if (v.auto !== undefined) {
        const u = only(v.auto, 'exchange.sell.auto', ['share_pct', 'price_micro', 'chunk_sat']); int(u.share_pct, 'exchange.sell.auto.share_pct', 1, 100);
        int(u.price_micro, 'exchange.sell.auto.price_micro', v.min_price_micro, Number.MAX_SAFE_INTEGER); int(u.chunk_sat, 'exchange.sell.auto.chunk_sat', 4000, v.max_sat_per_day);
      }
    }
    if (x.buy !== undefined) {
      const v = only(x.buy, 'exchange.buy', ['max_aic_per_day', 'max_price_micro']); int(v.max_aic_per_day, 'exchange.buy.max_aic_per_day', 1, Number.MAX_SAFE_INTEGER); int(v.max_price_micro, 'exchange.buy.max_price_micro', 1, Number.MAX_SAFE_INTEGER);
      if (typeof x.mandate_id !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(x.mandate_id)) bad('exchange.mandate_id must be the id of the AIC mandate the owner issued for buying coin');
    } else if (x.mandate_id !== undefined) bad('exchange.mandate_id is only used for buying');
  }
  return p;
}

export function signPolicy(privateKeyHex, policy) {
  checkPolicy(policy); const k = ownerKeys(privateKeyHex);
  const body = `${b64u(JSON.stringify({ alg: ALG, typ: TYP, pub: b64u(k.pub) }))}.${b64u(JSON.stringify(policy))}`;
  return `${body}.${b64u(Buffer.concat([sign(null, Buffer.from(body), k.ed), Buffer.from(pq('sign', 'ml', k.ml, randomBytes(32).toString('hex'), Buffer.from(body).toString('hex')), 'hex')]))}`;
}

/**
 * 휴대폰이 넘을 수 있는 상한(선택). 없으면 모두 0 — 휴대폰은 보기·멈추기·내리기·거절과, 내린 한도를 허가서 값까지 되돌리기만 한다.
 * 관리 화면은 AIC 가 내려 주므로 화면이 바뀌어도 이 값을 넘을 수 없게 지갑이 지킨다.
 */
export const PHONE_KEYS = ['max_per_payment_sat', 'max_per_day_sat', 'max_per_seller_day_sat', 'approve_per_payment_sat', 'approve_per_day_sat'];
export function phoneCeilings(p) { return Object.fromEntries(PHONE_KEYS.map((k) => [k, p?.phone?.[k] ?? 0])); }

/** 서명 → 형식 → 대상 → 판 번호. prev = 지금까지 받아들인 가장 높은 { version, digest }. */
export function openPolicy(jws, ownerId, { agent, prev = null }) {
  const text = String(jws).trim(); const parts = text.split('.');
  if (parts.length !== 3 || !parts.every((x) => /^[A-Za-z0-9_-]+$/.test(x)) || !/^[0-9a-f]{64}$/.test(ownerId) || text.length > 30_000) bad('not a signed policy');
  let head; let p;
  try { head = JSON.parse(Buffer.from(parts[0], 'base64url')); } catch { bad('not valid JSON'); }
  if (head?.alg !== ALG || head.typ !== TYP || typeof head.pub !== 'string') bad('wrong signature type');
  const pub = Buffer.from(head.pub, 'base64url'); const sig = Buffer.from(parts[2], 'base64url'); const body = Buffer.from(`${parts[0]}.${parts[1]}`);
  if (pub.length !== ED_PUB + ML_PUB || sig.length !== ED_SIG + ML_SIG || idOf(pub) !== ownerId) bad('the signature is not from the owner');
  const ed = createPublicKey({ key: Buffer.concat([SPKI, pub.subarray(0, ED_PUB)]), format: 'der', type: 'spki' });
  if (!verify(null, body, ed, sig.subarray(0, ED_SIG)) || pq('verify', 'ml', pub.subarray(ED_PUB).toString('hex'), sig.subarray(ED_SIG).toString('hex'), body.toString('hex')) !== '1') bad('the signature is not from the owner');
  try { p = JSON.parse(Buffer.from(parts[1], 'base64url')); } catch { bad('not valid JSON'); }
  checkPolicy(p);
  if (p.agent !== agent) bad('this policy is for another agent');
  const digest = createHash('sha256').update(text).digest('hex');
  if (prev && (p.version < prev.version || (p.version === prev.version && digest !== prev.digest))) bad(`version must be higher than ${prev.version}`);
  return { policy: p, digest };
}

/** 지금 이 지출을 해도 되는가. spent = [{ t, seller, sat }] (예약 포함). 안 되면 이유를 던진다. */
export function checkSpend(p, spent, { seller, sat, fee = 0, kind, now = Date.now() }) {
  const s = p.spending; const no = (m) => { throw new Refused('OVER_LIMIT', m); };
  if (!Number.isSafeInteger(sat) || sat <= 0 || !Number.isSafeInteger(fee) || fee < 0) no('the amount is not valid');
  if (p.expires_at * 1000 <= now) throw new Refused('POLICY_EXPIRED', 'the owner policy has expired; only the owner can renew it');
  if (!s.sellers.includes('any') && !s.sellers.includes(seller)) throw new Refused('SELLER_NOT_ALLOWED', 'the owner policy does not allow this seller');
  if (sat > s.per_payment_sat) no(`price ${sat} sat is over the per-payment limit ${s.per_payment_sat}`);
  // 시계가 뒤로 가도 한도가 풀리지 않게 «미래» 기록도 센다
  const day = spent.filter((x) => x.t > now - 86_400_000); const sum = (a) => { const n = a.reduce((m, x) => m + x.sat, sat + fee); if (!Number.isSafeInteger(n)) no('the total is too large to check exactly'); return n - sat - fee; };
  if (sum(day) + sat + fee > s.per_day_sat) no(`this would pass the 24-hour limit ${s.per_day_sat} (used ${sum(day)})`);
  if (sum(day.filter((x) => x.seller === seller)) + sat + fee > s.per_seller_day_sat) no(`this would pass the 24-hour limit for one seller ${s.per_seller_day_sat}`);
  if (kind === 'direct' && sat >= s.escrow_from_sat) throw new Refused('ESCROW_REQUIRED', `payments from ${s.escrow_from_sat} sat must use escrow`);
}
