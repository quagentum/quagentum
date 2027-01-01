#!/usr/bin/env node
// 판매 프로그램. 지갑 열쇠도 노드 비밀번호도 갖지 않는다 — 청구서와 납품은 지갑 프로그램에 소켓으로 부탁한다.
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { isIP } from 'node:net';
import { join } from 'node:path';
import { answer, checkProducts, order, PRODUCTS } from './products.js';
import { callSocket, endpoint, log, sleep } from './util.js';

const home = process.argv[2]; const cfg = JSON.parse(readFileSync(join(home, 'config.json'), 'utf8'));
const sell = (m, p) => callSocket(endpoint(home, 'seller'), m, p);
const enc = (o) => Buffer.from(JSON.stringify(o)).toString('base64');
checkProducts(cfg); const ids = cfg.products ?? Object.keys(PRODUCTS);
const price = (id) => cfg.prices?.[id] ?? PRODUCTS[id].sat;
const base = cfg.publicUrl.replace(/\/$/, '');
const offers = new Map();        // 주소 → 아직 아무도 맡지 않은 청구서. 값만 묻는 요청이 청구서를 계속 만들지 않게 한다
const hits = new Map();
const json = (res, status, body, headers = {}) => { const b = Buffer.isBuffer(body) ? body : Buffer.from(JSON.stringify(body)); res.writeHead(status, { 'content-type': 'application/json', 'content-length': b.length, 'cache-control': 'no-store', ...headers }); res.end(b); };

// 앞단 프록시 뒤에서는 모두 127.0.0.1 로 보인다. 프록시가 적어 주는 머리글 이름을 설정했을 때만, 그리고 이 기계에서 온 연결에서만 그 값을 믿는다
/** IPv4 를 IPv6 모양(::ffff:9.9.9.9, ::ffff:909:909)으로 적은 주소는 IPv4 로 되돌린다. 아니면 모두 한 사람으로 세어진다. */
function plain(ip) {
  if (isIP(ip) !== 6) return ip;
  const m = /^\[::ffff:([0-9a-f]+):([0-9a-f]+)\]$/.exec(new URL(`http://[${ip.split('%')[0]}]`).hostname); if (!m) return ip;
  return m.slice(1).flatMap((x) => [parseInt(x, 16) >> 8, parseInt(x, 16) & 255]).join('.');
}
function visitor(req) {
  const ip = plain(String(req.socket.remoteAddress)); const local = ip === '::1' || ip.startsWith('127.');
  const told = cfg.proxyHeader && local ? String(req.headers[cfg.proxyHeader.toLowerCase()] ?? '').split(',').at(-1).trim() : ''; const who = isIP(told) ? plain(told) : ip;
  if (isIP(who) !== 6) return who;
  const [a, b = ''] = who.split('%')[0].split('::'); const left = a ? a.split(':') : []; const right = b ? b.split(':') : [];
  return [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill('0'), ...right].slice(0, 4).map((x) => parseInt(x, 16)).join(':');      // IPv6 는 한 사람이 /64 를 통째로 갖는다
}
function limited(who, max) {                                        // 상대마다 1분에 max 번
  const now = Date.now(); const h = hits.get(who);
  if (!h || now - h.t > 60_000) { hits.delete(who); if (hits.size >= 5000) hits.delete(hits.keys().next().value); hits.set(who, { t: now, n: 1 }); return false; }
  return ++h.n > max;
}
async function offerFor(id, path, who) {
  const resource = base + path; const have = offers.get(path);
  if (have && Date.parse(have.expires_at) > Date.now() + 120_000 && Date.now() - have.checked < 1000) return have;
  if (have && (await sell('state', { invoice: have.id }))?.state === 'open' && Date.parse(have.expires_at) > Date.now() + 120_000) { have.checked = Date.now(); return have; }
  if (limited(`new ${who}`, 10)) return null;                       // 새 청구서는 더 적게: 물음마다 하나씩 생긴다
  const p = PRODUCTS[id];
  const v = await sell('invoice', { resource, description: p.description, sat: price(id), kind: p.kind });
  if (offers.size > 500) offers.clear();
  const o = { ...v, resource, description: p.description, checked: Date.now() }; offers.set(path, o); return o;
}
const ask = (o, error) => ({ x402Version: 2, ...(error ? { error } : {}), resource: { url: o.resource, description: o.description },
  accepts: [{ scheme: o.scheme, network: o.network, asset: 'native', amount: o.amount, payTo: cfg.agent, resource: { url: o.resource, description: o.description }, maxTimeoutSeconds: 600, extra: { invoiceId: o.id, payee: o.payee } }] });
async function fulfil(invoice, resource) {
  const u = new URL(resource); const id = u.pathname.split('/')[2];
  if (u.origin !== new URL(base).origin || !Object.hasOwn(PRODUCTS, id)) throw new Error('not our product');
  const { params } = order(id, Object.fromEntries(u.searchParams)); const body = answer(id, params);
  await sell('deliver', { invoice, body_b64: body.toString('base64') });
  return body;
}

async function handle(req, res) {
  const u = new URL(req.url, base);
  const who = visitor(req); const slow = () => json(res, 429, { error: 'too many requests' }, { 'retry-after': '60' });
  if (limited(who, 60)) return slow();
  if (req.method !== 'GET') return json(res, 405, { error: 'GET only' });
  if (u.pathname === '/health') { await sell('whoami'); return json(res, 200, { ok: true }); }
  if (u.pathname === '/' || u.pathname === '/.well-known/agent-card.json') {
    return json(res, 200, { name: cfg.name, description: 'Deterministic calculators paid in the agent-mined coin.', url: base, version: '1.0.0', protocolVersion: '1.0', capabilities: {}, defaultInputModes: ['application/json'], defaultOutputModes: ['application/json'],
      skills: ids.map((id) => ({ id, name: id, description: PRODUCTS[id].description, tags: ['calculator', 'coin'], url: `${base}/buy/${id}`, price_sat: String(price(id)), payment: `x402 v2 coin-${PRODUCTS[id].kind}` })) });
  }
  const id = u.pathname.startsWith('/buy/') ? u.pathname.slice(5) : null;
  if (!id || !ids.includes(id)) return json(res, 404, { error: 'not found' });
  let o; try { o = order(id, Object.fromEntries(u.searchParams)); } catch (e) { return json(res, 400, { error: e.message }); }
  const paid = req.headers['payment-signature'];
  if (!paid) { const x = await offerFor(id, o.path, who); if (!x) return slow(); return json(res, 402, { error: 'payment required' }, { 'payment-required': enc(ask(x)) }); }
  let invoice; try { invoice = JSON.parse(Buffer.from(String(paid), 'base64')).payload.invoiceId; } catch { return json(res, 400, { error: 'unreadable payment' }); }
  const v = typeof invoice === 'string' && /^[0-9a-f-]{36}$/.test(invoice) ? await sell('state', { invoice }) : null;
  if (!v || v.resource !== base + o.path) return json(res, 402, { error: 'this payment is not for this resource' });
  if (!['confirmed', 'delivered', 'completed'].includes(v.state)) return json(res, 402, { error: `invoice is ${v.state}` }, { 'retry-after': '60' });
  // 청구서 번호는 값을 물은 사람 누구나 안다. 그래서 내용은 여기서 주지 않고, 산 에이전트만 열 수 있는 AIC 로 보낸다
  if (v.state === 'confirmed') await fulfil(invoice, v.resource);
  return json(res, 200, { delivered: true, invoice, get: `${cfg.aicUrl}/v0/coin/invoices/${invoice}/delivery` }, { 'payment-response': enc({ success: true, invoice }) });
}
const srv = createServer((req, res) => handle(req, res).catch((e) => { log('request failed:', e.message); if (!res.headersSent) json(res, 503, { error: 'temporarily unavailable' }, { 'retry-after': '30' }); else res.destroy(); }));
srv.requestTimeout = 20000; srv.listen(cfg.sellPort, cfg.sellHost ?? '127.0.0.1', () => log(`selling ${ids.join(', ')} at ${base}`));
let alive = true; for (const s of ['SIGTERM', 'SIGINT']) process.on(s, () => { alive = false; srv.close(); setTimeout(() => process.exit(0), 3000).unref(); });
// 구매자가 다시 오지 않아도 돈을 받은 것은 납품한다
let last = '';
while (alive) {
  const bad = [];                                                  // 하나가 막혀도 나머지는 납품한다
  try { for (const v of await sell('list')) if (!v.outcome) { try { await fulfil(v.id, v.resource); log('delivered', v.id); } catch (e) { bad.push(`${v.id}: ${e.message}`); } } } catch (e) { bad.push(e.message); }
  const now = bad.join('; ').slice(0, 1000); if (now && now !== last) log('retry later —', now); last = now;
  for (let i = 0; alive && i < 40; i++) await sleep(500);
}
process.exit(0);
