// Node SDK 시험 — 실제 노드에 대고. 준비: labreg 노드를 RPC 포트 32001 로 켜고 그 데이터 폴더를 «$AIC_TEST_COIN_DIR/n1» 에 둔다
// (쿠키 n1/labreg/.cookie). 실행: AIC_TEST_COIN_DIR=<폴더> node --test sdk/node/test/live.test.mjs — 변수가 없으면 건너뛴다.
import assert from 'node:assert/strict';
import { join } from 'node:path';
import { before, describe, test } from 'node:test';
import { Qgtm, QgtmError, SAT, toCoin, toSat } from '../qgtm.mjs';

const D = process.env.AIC_TEST_COIN_DIR;
describe('qgtm node sdk against a real node', { skip: !D && 'set AIC_TEST_COIN_DIR (see the first lines of this file)' }, () => {
  const cookie = join(D ?? '', 'n1/labreg/.cookie'); const base = new Qgtm({ port: 32001, cookie });
  let pay; let shop;
  const mine = async (n) => base.rpc('generatetoaddress', [n, await pay.newAddress(), 1000000], { wallet: false });
  before(async () => {
    for (const w of ['sdkpay', 'sdkshop']) await base.rpc('createwallet', [w], { wallet: false }).catch((e) => { if (!/already exists/.test(e.message)) throw e; });
    pay = new Qgtm({ port: 32001, cookie, wallet: 'sdkpay' }); shop = new Qgtm({ port: 32001, cookie, wallet: 'sdkshop' });
    await mine(110);
  });

  test('amounts are BigInt satoshi only, decimals kept exact', () => {
    assert.equal(toCoin(150_000_000n), '1.50000000');
    assert.equal(toCoin(100_000_000n * SAT), '100000000.00000000');      // 1억 개 — Number 로는 사토시가 틀린다
    for (const bad of [0n, -1n, 1, 1.5, '1']) assert.throws(() => toCoin(bad));
    assert.equal(toSat('99999999.99999999'), 9_999_999_999_999_999n);
    assert.throws(() => toSat('0.000000001'));
  });

  test('addresses: new one valid, flipped / foreign / empty invalid', async () => {
    const a = await shop.newAddress();
    assert.equal(await shop.isValidAddress(a), true);
    for (const bad of [a.slice(0, -1) + (a.at(-1) === 'q' ? 'p' : 'q'), 'bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', '', 'x'.repeat(300), null]) assert.equal(await shop.isValidAddress(bad), false, String(bad));
  });

  test('send → deposit appears after 1 block with the exact amount, minConf hides it until deep enough', async () => {
    const addr = await shop.newAddress();
    const txid = await pay.send(addr, 150_000_001n);
    assert.ok([0, null].includes(await shop.confirmations(txid)));   // 받는 지갑이 아직 모를 수 있다
    assert.equal(await pay.confirmations(txid), 0);                    // 보낸 지갑은 곧바로 안다
    assert.ok(!(await shop.deposits()).deposits.some((d) => d.txid === txid));
    await mine(1);
    const d = (await shop.deposits()).deposits.find((x) => x.txid === txid);
    assert.deepEqual([d.amountSat, d.address, d.confirmations], [150_000_001n, addr, 1]);
    assert.ok(!(await shop.deposits({ minConf: 3 })).deposits.some((x) => x.txid === txid));
    await mine(2);
    assert.ok((await shop.deposits({ minConf: 3 })).deposits.some((x) => x.txid === txid));
  });

  test('a reorg removes the deposit, reconsider brings it back', async () => {
    const txid = await pay.send(await shop.newAddress(), 3n * SAT); await mine(1);
    const blk = await base.rpc('getbestblockhash', [], { wallet: false });
    await base.rpc('invalidateblock', [blk], { wallet: false });
    assert.ok((await shop.confirmations(txid)) <= 0);
    assert.ok(!(await shop.deposits()).deposits.some((d) => d.txid === txid));
    await base.rpc('reconsiderblock', [blk], { wallet: false });
    assert.equal(await shop.confirmations(txid), 1);
  });

  test('bad address is refused before sending; fee rate honoured and bounded', async () => {
    await assert.rejects(pay.send('bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', SAT), RangeError);
    const txid = await pay.send(await shop.newAddress(), SAT, { feeRateSatVb: 7 });
    const e = await base.rpc('getmempoolentry', [txid], { wallet: false });
    const rate = Number(toSat(e.fees.base)) / e.vsize; assert.ok(rate >= 6.9 && rate <= 7.6, String(rate));
    for (const bad of [0, 1001, 2.5]) await assert.rejects(pay.send(await shop.newAddress(), SAT, { feeRateSatVb: bad }), RangeError);
    await mine(1);
  });

  test('balance in BigInt satoshi; sending more than the balance fails with the node code and changes nothing', async () => {
    const before = await shop.balanceSat(); assert.equal(typeof before, 'bigint'); assert.ok(before > 0n);
    await assert.rejects(shop.send(await pay.newAddress(), before + SAT), (e) => e instanceof QgtmError && e.code === -6);
    assert.equal(await shop.balanceSat(), before);
  });

  test('the SDK never asks the node for secret keys (source scan)', async () => {
    const src = (await import('node:fs')).readFileSync(new URL('../qgtm.mjs', import.meta.url), 'utf8');
    for (const m of ['dumpprivkey', 'dumpwallet', 'exportpqseed', 'listdescriptors', 'walletpassphrase', 'console.']) assert.ok(!src.includes(m), m);
  });

  test('node errors carry the code; remote hosts refused; fee estimate null or integer', async () => {
    assert.equal(await shop.confirmations('00'.repeat(32)), null);
    await assert.rejects(shop.rpc('gettransaction', ['zz']), (e) => e instanceof QgtmError && typeof e.code === 'number');
    assert.throws(() => new Qgtm({ port: 1, cookie, host: '10.0.0.1' }));
    const f = await pay.feeEstimate(6); assert.ok(f === null || (Number.isInteger(f) && f >= 1));
  });
});
