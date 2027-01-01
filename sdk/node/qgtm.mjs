// Quagentum(QGTM) 개발자 SDK — Node.js(22+). 의존성 없음.
// 같은 서버의 노드에 쿠키 인증으로 붙어 주소 만들기·주소 검사·송금·입금 확인을 한다.
// 금액은 언제나 BigInt 사토시(1 QGTM = 100,000,000n). Number 를 받지 않는다 — 1억 개 × 8자리는 2^53 을 넘는다.
//
//   import { Qgtm } from './qgtm.mjs';
//   const q = new Qgtm({ port: 29332, cookie: '/data/lab/.cookie', wallet: 'main' });
//   const addr = await q.newAddress();
//   const txid = await q.send(addr, 150_000_000n);
//   const { deposits, lastBlock } = await q.deposits({ minConf: 6 });
import { request } from 'node:http';
import { readFileSync } from 'node:fs';

export const SAT = 100_000_000n;
export class QgtmError extends Error { constructor(msg, code) { super(msg); this.code = code; } }

export function toCoin(sat) {
  if (typeof sat !== 'bigint' || sat <= 0n) throw new TypeError('amount must be a positive BigInt of satoshi');
  return `${sat / SAT}.${String(sat % SAT).padStart(8, '0')}`;
}
export function toSat(coin) {
  const m = /^(-?)(\d+)(?:\.(\d{1,8}))?$/.exec(String(coin));
  if (!m) throw new RangeError(`not an amount with at most 8 decimals: ${coin}`);
  const v = BigInt(m[2]) * SAT + BigInt((m[3] ?? '').padEnd(8, '0'));
  return m[1] ? -v : v;
}
// 소수는 원문 그대로 문자열로 받는다(부동소수 반올림 없음)
const parse = (text) => JSON.parse(text, (k, v, c) => (typeof v === 'number' && c?.source?.includes('.') ? c.source : v));

export class Qgtm {
  constructor({ port, cookie, wallet = '', host = '127.0.0.1', timeoutMs = 60_000 }) {
    if (!['127.0.0.1', 'localhost', '::1'].includes(host)) throw new Error('the node must be on this machine (127.0.0.1)');
    Object.assign(this, { port, cookie, host, timeoutMs, path: wallet ? `/wallet/${encodeURIComponent(wallet)}` : '/' });
  }

  rpc(method, params = [], { wallet = true } = {}) {
    const body = JSON.stringify({ id: 1, method, params });
    const auth = Buffer.from(readFileSync(this.cookie, 'utf8').trim()).toString('base64');
    return new Promise((resolve, reject) => {
      const req = request({ host: this.host, port: this.port, method: 'POST', path: wallet ? this.path : '/', timeout: this.timeoutMs,
        headers: { authorization: `Basic ${auth}`, 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) } }, (res) => {
        let t = ''; res.setEncoding('utf8'); res.on('data', (d) => { t += d; });
        res.on('end', () => {
          let j; try { j = parse(t); } catch { reject(new QgtmError(`unreadable node answer: HTTP ${res.statusCode}`)); return; }
          if (j.error) reject(new QgtmError(String(j.error.message ?? ''), j.error.code));
          else if (j.id !== 1 || !Object.hasOwn(j, 'result')) reject(new QgtmError('answer does not match the request'));
          else resolve(j.result);
        });
      });
      req.on('timeout', () => req.destroy(new QgtmError('node timeout')));
      req.on('error', reject);
      req.end(body);
    });
  }

  newAddress(label = '') { return this.rpc('getnewaddress', [label]); }

  async isValidAddress(addr) {
    if (typeof addr !== 'string' || !addr || addr.length > 200) return false;
    return Boolean((await this.rpc('validateaddress', [addr], { wallet: false })).isvalid);
  }

  async send(addr, amountSat, { feeRateSatVb, comment = '' } = {}) {
    if (!(await this.isValidAddress(addr))) throw new RangeError('not an address of this chain');
    const p = [addr, toCoin(amountSat), comment, '', false, true];
    if (feeRateSatVb !== undefined) {
      if (!Number.isInteger(feeRateSatVb) || feeRateSatVb < 1 || feeRateSatVb > 1000) throw new RangeError('fee rate must be an integer 1..1000 sat/vB');
      p.push(null, 'unset', null, feeRateSatVb);
    }
    return this.rpc('sendtoaddress', p);
  }

  async feeEstimate(blocks = 6) {
    const r = await this.rpc('estimatesmartfee', [blocks], { wallet: false });
    if (r.feerate === undefined) return null;                    // 노드가 아직 모른다 — 짐작해서 채우지 않는다
    const perKvB = toSat(r.feerate);
    return Number((perKvB + 999n) / 1000n);
  }

  // 지갑이 아직 모르는 거래는 null — 받는 지갑은 대기열 거래를 조금 늦게 안다. 0(«보였지만 블록 전») 과 다르다.
  async balanceSat(minConf = 1) {
    return toSat(minConf <= 1 ? (await this.rpc('getbalances')).mine.trusted : await this.rpc('getbalance', ['*', minConf]));
  }

  async confirmations(txid) {
    try { return (await this.rpc('gettransaction', [txid])).confirmations; } catch (e) { if (e instanceof QgtmError && e.code === -5) return null; throw e; }
  }

  async deposits({ minConf = 1, sinceBlock = '' } = {}) {
    const r = await this.rpc('listsinceblock', [sinceBlock, Math.max(1, minConf), false, true]);
    const deposits = r.transactions.filter((t) => t.category === 'receive' && t.confirmations >= minConf)
      .map((t) => ({ txid: t.txid, vout: t.vout, address: t.address, amountSat: toSat(t.amount), confirmations: t.confirmations }));
    return { deposits, lastBlock: r.lastblock };
  }
}
