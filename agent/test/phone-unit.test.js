// 휴대폰 관리의 부품 시험: 봉투(화면과 같은 모듈)·QR·허가서의 phone 상한. 실제 연결 시험은 live.test.js 끝에 있다.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { phoneB64u, phoneChannel, phoneCheckCode, phoneOpen, phoneRandom, phoneSeal, phoneTokenHash, phoneUnb64u } from '../../aic/sdk/phone-channel.js';
import { checkPolicy, phoneCeilings } from '../policy.js';
import { qrMatrix, qrText } from '../qr.js';
import { policy } from './unit.test.js';

test('envelopes: open only with the same key, direction and mailbox; any change is refused', async () => {
  const k = phoneRandom(32); const a = await phoneChannel(k, 'phone'); const b = await phoneChannel(k, 'phone'); const pair = await phoneChannel(k, 'pair'); const other = await phoneChannel(phoneRandom(32), 'phone');
  assert.equal(a.id, b.id); assert.equal(a.token, b.token); assert.notEqual(a.id, pair.id); assert.match(a.id, /^[0-9a-f]{64}$/); assert.notEqual(a.id, a.token);
  const msg = { n: 1, seen: 2, cmd: 'estop', args: {} };
  const s = await phoneSeal(a, 'up', msg); assert.deepEqual(await phoneOpen(b, 'up', s), msg);
  await assert.rejects(phoneOpen(b, 'down', s)); await assert.rejects(phoneOpen(pair, 'up', s)); await assert.rejects(phoneOpen(other, 'up', s));
  const [iv, ct] = s.split('.'); const flip = (x, i) => x.slice(0, i) + (x[i] === 'A' ? 'B' : 'A') + x.slice(i + 1);
  for (const bad of [`${flip(iv, 3)}.${ct}`, `${iv}.${flip(ct, 5)}`, `${iv}.${ct.slice(0, -4)}`, `${iv}.${ct}AAAA`, 'x', '', `${iv}`]) await assert.rejects(phoneOpen(a, 'up', bad), bad.slice(0, 20));
  const small = await phoneSeal(a, 'up', { n: 1 }); const big = await phoneSeal(a, 'up', { n: 1, cmd: 'x'.repeat(400) }); assert.equal(small.length, big.length);   // 길이로 지시 종류가 드러나지 않게
  assert.notEqual(await phoneSeal(a, 'up', msg), s);                                                                                      // 같은 내용도 매번 다른 봉투
  assert.equal((await phoneTokenHash(a.token)).length, 64);
});

test('check code: same key and secret give the same six digits, a different key gives another', async () => {
  const k = phoneRandom(32); const s = phoneRandom(32); const c = await phoneCheckCode(k, s);
  assert.match(c, /^[0-9]{6}$/); assert.equal(await phoneCheckCode(k, s), c);
  let diff = 0; for (let i = 0; i < 20; i++) if (await phoneCheckCode(phoneRandom(32), s) !== c) diff++; assert.ok(diff >= 19);
  assert.deepEqual(phoneUnb64u(phoneB64u(k)), k);
});

test('QR: every length up to version 10 decodes to the same text; longer text is refused', { skip: !existsSync('/usr/bin/zbarimg') && 'zbarimg not installed' }, () => {
  const dir = mkdtempSync(join(tmpdir(), 'qr-'));
  for (let len = 1; len <= 213; len += 6) {
    const text = `https://aic.star365.site/coin/manage#p=${randomBytes(160).toString('base64url')}`.slice(0, len);
    const g = qrMatrix(text); const s = 4; const q = 4; const N = (g.length + 2 * q) * s; const rows = [];
    for (let y = 0; y < N; y++) { const r = Math.floor(y / s) - q; let row = ''; for (let x = 0; x < N; x++) { const c = Math.floor(x / s) - q; row += r >= 0 && c >= 0 && r < g.length && c < g.length && g[r][c] ? '1' : '0'; } rows.push(row); }
    const f = join(dir, `q${len}.pbm`); writeFileSync(f, `P1\n${N} ${N}\n${rows.join('\n')}\n`);
    assert.equal(execFileSync('/usr/bin/zbarimg', ['-q', '--raw', f]).toString().replace(/\n$/, ''), text, `length ${len}`);
  }
  assert.throws(() => qrMatrix('x'.repeat(300)), /too long/);
  assert.match(qrText('https://aic.star365.site/coin/manage#p=abc'), /▀/);
});

test('policy phone section: optional, all five numbers required when present, no unknown keys', () => {
  assert.deepEqual(phoneCeilings(checkPolicy(policy())), { max_per_payment_sat: 0, max_per_day_sat: 0, max_per_seller_day_sat: 0, approve_per_payment_sat: 0, approve_per_day_sat: 0 });
  const phone = { max_per_payment_sat: 2000, max_per_day_sat: 5000, max_per_seller_day_sat: 3000, approve_per_payment_sat: 4000, approve_per_day_sat: 8000 };
  assert.equal(phoneCeilings(checkPolicy(policy({ phone }))).approve_per_day_sat, 8000);
  for (const bad of [{ ...phone, max_per_day_sat: undefined }, { ...phone, extra: 1 }, { ...phone, max_per_payment_sat: -1 }, { ...phone, max_per_payment_sat: 1.5 }, { ...phone, max_per_payment_sat: '2000' }, null, []])
    assert.throws(() => checkPolicy(policy({ phone: bad })), JSON.stringify(bad));
});
