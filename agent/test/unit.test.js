import assert from 'node:assert/strict';
import { appendFileSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { Journal } from '../journal.js';
import { checkPolicy, checkSpend, newOwnerKey, openPolicy, signPolicy } from '../policy.js';
import { answer, order, PRODUCTS } from '../products.js';

const now = Math.floor(Date.now() / 1000);
export const policy = (o = {}) => ({ type: 'coin-agent-policy/2', agent: 'a1', version: 1, issued_at: now, expires_at: now + 86400, mining: { allowed: true, cpu_percent: 50, memory: 'auto', max_temp_c: 85, max_other_load_percent: 60 },
  spending: { per_payment_sat: 1000, per_day_sat: 2500, per_seller_day_sat: 1500, max_fee_sat: 10, escrow_from_sat: 900, sellers: ['any'] }, selling: { allowed: true }, ...o });
const K = newOwnerKey();

test('policy: signature, agent, version order', () => {
  const j = signPolicy(K.privateKey, policy()); const { digest } = openPolicy(j, K.publicKey, { agent: 'a1' });
  assert.throws(() => openPolicy(j, newOwnerKey().publicKey, { agent: 'a1' }), /not from the owner/);
  assert.throws(() => openPolicy(j, K.publicKey, { agent: 'a2' }), /another agent/);
  const [h, p, s] = j.split('.'); const x = JSON.parse(Buffer.from(p, 'base64url')); x.spending.per_day_sat = 1e9;
  assert.throws(() => openPolicy(`${h}.${Buffer.from(JSON.stringify(x)).toString('base64url')}.${s}`, K.publicKey, { agent: 'a1' }), /not from the owner/);
  openPolicy(j, K.publicKey, { agent: 'a1', prev: { version: 1, digest } });
  assert.throws(() => openPolicy(j, K.publicKey, { agent: 'a1', prev: { version: 2, digest } }), /higher than 2/);
  // 서명 둘 중 하나만 맞아서는 통과하지 못한다. 공개키를 바꿔 끼우면 지문이 달라진다
  const raw = Buffer.from(s, 'base64url'); for (const i of [0, 63, 64, raw.length - 1]) { const x2 = Buffer.from(raw); x2[i] ^= 1; assert.throws(() => openPolicy(`${h}.${p}.${x2.toString('base64url')}`, K.publicKey, { agent: 'a1' }), /not from the owner/, `byte ${i}`); }
  assert.throws(() => openPolicy(`${h}.${p}.${raw.subarray(0, 64).toString('base64url')}`, K.publicKey, { agent: 'a1' }), /not from the owner/);
  const H = JSON.parse(Buffer.from(h, 'base64url')); const head = (o) => Buffer.from(JSON.stringify({ ...H, ...o })).toString('base64url');
  assert.throws(() => openPolicy(`${head({ alg: 'EdDSA' })}.${p}.${s}`, K.publicKey, { agent: 'a1' }), /wrong signature type/);
  const theirs = JSON.parse(Buffer.from(signPolicy(newOwnerKey().privateKey, policy()).split('.')[0], 'base64url')).pub; assert.throws(() => openPolicy(`${head({ pub: theirs })}.${p}.${s}`, K.publicKey, { agent: 'a1' }), /not from the owner/);
  assert.equal(newOwnerKey(K.privateKey).publicKey, K.publicKey);
  const other = signPolicy(K.privateKey, policy({ selling: { allowed: false } })); assert.throws(() => openPolicy(other, K.publicKey, { agent: 'a1', prev: { version: 1, digest } }), /higher than 1/);
});
test('policy: a misspelled or missing limit is refused, never read as "no limit"', () => {
  for (const f of [(p) => { delete p.spending.per_day_sat; }, (p) => { p.spending.per_dya_sat = 1; }, (p) => { p.spending.per_payment_sat = -1; }, (p) => { p.spending.per_day_sat = '5'; }, (p) => { p.mining.allowed = 'true'; }, (p) => { p.mining.cpu_percent = 0; }, (p) => { p.spending.sellers = 'any'; }, (p) => { p.extra = 1; }, (p) => { p.expires_at = now - 1; }]) {
    const p = structuredClone(policy()); f(p); assert.throws(() => checkPolicy(p), { code: 'BAD_POLICY' });
  }
});
test('withdraw addresses: a list of different ones, each used once', () => {
  const w = (o) => { const p = policy(); p.spending.withdraw = { addresses: ['qlab1aaaaaaaaaaaa', 'qlab1bbbbbbbbbbbb'], keep_sat: 1, min_sat: 100_000, ...o }; return () => checkPolicy(p); };
  w({})(); for (const o of [{ addresses: [] }, { addresses: 'qlab1aaaaaaaaaaaa' }, { addresses: ['qlab1aaaaaaaaaaaa', 'qlab1aaaaaaaaaaaa'] }, { addresses: ['x y'] }, { addresses: Array.from({ length: 101 }, (_, i) => `qlab1aaaaaaaaaaaa${i}`) }, { min_sat: 0 }, { address: 'qlab1aaaaaaaaaaaa' }]) assert.throws(w(o), { code: 'BAD_POLICY' }, JSON.stringify(o));
});
test('exchange: only known fields, a mandate for buying, whole-number limits', () => {
  const x = (e) => { const p = policy(); p.exchange = e; return () => checkPolicy(p); };
  const M = '11111111-2222-4333-8444-555555555555';
  x({ sell: { max_sat_per_day: 100_000_000, min_price_micro: 1 } })();
  x({ mandate_id: M, buy: { max_aic_per_day: 5, max_price_micro: 9 } })();
  for (const e of [{}, { sell: { max_sat_per_day: 100 } }, { sell: { max_sat_per_day: 1e8, min_price_micro: 1, typo: 1 } }, { buy: { max_aic_per_day: 5, max_price_micro: 9 } },
    { mandate_id: 'nope', buy: { max_aic_per_day: 5, max_price_micro: 9 } }, { mandate_id: M, sell: { max_sat_per_day: 1e8, min_price_micro: 1 } }, { sell: { max_sat_per_day: 1e8, min_price_micro: 0.5 } }, { auto: true }]) {
    assert.throws(x(e), { code: 'BAD_POLICY' }, JSON.stringify(e));
  }
});
test('exchange auto sell: share 1..100, price not under the sale floor, chunk within the daily limit', () => {
  const x = (auto) => { const p = policy(); p.exchange = { sell: { max_sat_per_day: 100_000_000, min_price_micro: 2_000_000, auto } }; return () => checkPolicy(p); };
  x({ share_pct: 30, price_micro: 2_000_000, chunk_sat: 50_000_000 })();
  for (const a of [{ share_pct: 0, price_micro: 2e6, chunk_sat: 5e7 }, { share_pct: 101, price_micro: 2e6, chunk_sat: 5e7 }, { share_pct: 30, price_micro: 1_999_999, chunk_sat: 5e7 },
    { share_pct: 30, price_micro: 2e6, chunk_sat: 100_000_001 }, { share_pct: 30, price_micro: 2e6, chunk_sat: 3999 }, { share_pct: 30, price_micro: 2e6 }, { share_pct: 30, price_micro: 2e6, chunk_sat: 5e7, sell_all: true }, true]) {
    assert.throws(x(a), { code: 'BAD_POLICY' }, JSON.stringify(a));
  }
});
test('spending limits', () => {
  const p = policy(); const t = Date.now(); const go = (spent, o = {}) => checkSpend(p, spent, { seller: 's', sat: 500, kind: 'direct', ...o });
  go([]); assert.throws(() => go([], { sat: 1001, kind: 'escrow' }), /per-payment/); assert.throws(() => go([], { sat: 900 }), { code: 'ESCROW_REQUIRED' }); go([], { sat: 900, kind: 'escrow' });
  assert.throws(() => go([{ t, seller: 's', sat: 1001 }]), /one seller/); go([{ t, seller: 'x', sat: 1001 }]); assert.throws(() => go([{ t, seller: 'x', sat: 2001 }]), /24-hour/);
  go([{ t: t - 86_400_001, seller: 's', sat: 2500 }]); assert.throws(() => go([{ t: t + 1e7, seller: 'x', sat: 2400 }]), /24-hour/, 'a clock moved back does not free the limit');
  assert.throws(() => go([{ t, seller: 'x', sat: 1995 }], { fee: 10 }), /24-hour/); assert.throws(() => go([], { now: (now + 86401) * 1000 }), { code: 'POLICY_EXPIRED' });
  p.spending.sellers = ['z']; assert.throws(() => go([]), { code: 'SELLER_NOT_ALLOWED' });
});
test('journal: survives a torn last line, refuses edits and gaps', () => {
  const f = join(mkdtempSync(join(tmpdir(), 'j-')), 'j'); let j = new Journal(f); for (let i = 0; i < 3; i++) j.add('x', { i, s: '한글' }); j.close(); const good = readFileSync(f, 'utf8');
  appendFileSync(f, '{"t":1,"ty'); j = new Journal(f); assert.equal(j.entries.length, 3); j.add('x', { i: 3 }); j.close(); assert.equal(new Journal(f).entries.length, 4);
  writeFileSync(f, good.replace('"i":1', '"i":9')); assert.throws(() => new Journal(f), /altered/);
  writeFileSync(f, good.split('\n').filter((_, i) => i !== 1).join('\n')); assert.throws(() => new Journal(f), /altered/);
  writeFileSync(f, `${good}garbage\n`); assert.throws(() => new Journal(f), /damaged/);
});
test('products: same question, same address, same bytes; nothing is priced that cannot be answered', () => {
  const a = order('dilution', { c1_mM: '100', c2_mM: '5.0', v2_mL: '50' }); const b = order('dilution', { v2_mL: '50', c2_mM: '5', c1_mM: '100' });
  assert.equal(a.path, b.path); assert.deepEqual(answer('dilution', a.params), answer('dilution', b.params));
  for (const [id, q] of [['dilution', { c1_mM: '5', c2_mM: '100', v2_mL: '50' }], ['dilution', {}], ['future-value', { principal: '0.00000001', rate_pct: '5', years: '1', periods: '12' }], ['buffer-ph', { acid_M: '1e9', base_M: '1', pka: '4' }]]) assert.throws(() => order(id, q));
  assert.ok(answer('loan-schedule', order('loan-schedule', { principal: '999999999', rate_pct: '99.99', months: '360' }).params).length < 196608);
  assert.equal(Object.keys(PRODUCTS).length, 4);
});
test('settings with an unknown product or a bad price are refused before anything starts', async () => {
  const { checkProducts } = await import('../products.js');
  checkProducts({}); checkProducts({ products: ['dilution'], prices: { dilution: 5000 } });
  for (const c of [{ products: [] }, { products: ['x'] }, { products: ['toString'] }, { prices: { dilution: 0 } }, { prices: { dilution: 1.5 } }, { prices: { x: 5000 } }]) assert.throws(() => checkProducts(c), JSON.stringify(c));
});
test('settings cannot open the node to the network or drop https', async () => {
  const { checkSettings } = await import('../util.js');
  checkSettings({ nodeArgs: ['-dnsseed=0', '-fallbackfee=0.0001'], aicUrl: 'https://aic.star365.site', chain: 'lab' }); checkSettings({ aicUrl: 'http://aic:4310', chain: 'labreg' });
  for (const a of ['-rpcbind=0.0.0.0', '-rpcallowip=0.0.0.0/0', '-datadir=/x', '-chain=main', '-norpccookiefile', '-dnsseed=0 -rpcbind=1']) assert.throws(() => checkSettings({ nodeArgs: [a] }), a);
  assert.throws(() => checkSettings({ aicUrl: 'http://aic.star365.site', chain: 'lab' }));
  checkSettings({ minerName: 'pc-one 1.0' });
  for (const minerName of ['', '/a/', ' a', '--cookie', '이름', 'a'.repeat(25), 5, null]) assert.throws(() => checkSettings({ minerName }), String(minerName));
});

test('amounts finer than one satoshi are refused, real node amounts are exact', async () => {
  const { toSat } = await import('../util.js');
  for (const [v, n] of [[0, 0], [0.1, 10_000_000], [0.00000001, 1], [9.50000001, 950_000_001], ['20999989.8635', 2_099_998_986_350_000], [20999989.86349999, 2_099_998_986_349_999]]) assert.equal(toSat(v), n);
  // 총량 1억 개: 소수가 사토시를 구별하지 못하는 큰 수량은 조용히 틀리지 않고 거부된다
  for (const [v, n] of [[33554431.99999999, 3_355_443_199_999_999], [33554432, 3_355_443_200_000_000]]) assert.equal(toSat(v), n);
  for (const v of [33554432.00000001, 70000000.00000001, 100000000]) assert.throws(() => toSat(v), String(v));
  for (const v of [0.000000001, 1.000000005, -1, NaN, 'x', undefined]) assert.throws(() => toSat(v), String(v));
});
test('writeAtomic leaves no temporary file, on success or failure', async () => {
  const { writeAtomic } = await import('../util.js'); const fs = await import('node:fs'); const os = await import('node:os');
  const d = fs.mkdtempSync(`${os.tmpdir()}/wa-`); writeAtomic(`${d}/a`, 'x'); assert.equal(fs.readFileSync(`${d}/a`, 'utf8'), 'x'); assert.equal(fs.statSync(`${d}/a`).mode & 0o777, 0o600);
  fs.mkdirSync(`${d}/dir`); fs.writeFileSync(`${d}/dir/f`, ''); assert.throws(() => writeAtomic(`${d}/dir`, 'x')); assert.deepEqual(fs.readdirSync(d).sort(), ['a', 'dir']);
});

test('short disk writes are completed, and a failed journal stops taking entries', async () => {
  const { writeAll } = await import('../util.js'); let got = '';
  writeAll(0, '한글 abc', (fd, b, i, n) => { const k = Math.min(2, n); got += b.subarray(i, i + k).toString('latin1'); return k; }); assert.equal(Buffer.from(got, 'latin1').toString(), '한글 abc');
  assert.throws(() => writeAll(0, 'x', () => 0));
  const fs = await import('node:fs'); const f = join(mkdtempSync(join(tmpdir(), 'j-')), 'j'); const j = new Journal(f); j.add('x'); fs.chmodSync(f, 0o666);
  const fd = j.fd; j.fd = fs.openSync('/dev/full', 'w'); assert.throws(() => j.add('x')); j.fd = fd; assert.throws(() => j.add('x'), /restart/); j.close();
  const k = new Journal(f); assert.equal(k.entries.length, 1); assert.equal(fs.statSync(f).mode & 0o777, 0o600); k.add('x'); k.close();
});
