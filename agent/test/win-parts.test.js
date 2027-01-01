// Windows 판에서 새로 쓰는 공용 부품(잠금·요청 통로·토큰). 리눅스에서 돌면 공통 부분만, Wine/Windows 의 node.exe 로 돌면 전부 검사한다
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { closeSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { callSocket, endpoint, holdLock, IS_WIN, lockHolder, newEndpoints, publishEndpoints, serveSocket, sleep } from '../util.js';

const dir = () => { const d = mkdtempSync(join(tmpdir(), 'winparts-')); mkdirSync(join(d, 'run')); return d; };
const UTIL = pathToFileURL(new URL('../util.js', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')).href;

test('lock: only one holder per home; free again once closed', { skip: !IS_WIN && 'linux uses flock' }, async () => {
  const h = dir();
  assert.equal(lockHolder(h), false);
  const a = await holdLock(h); assert.ok(Number.isInteger(a));
  assert.equal(await holdLock(h), null, 'a second start is refused (even inside the same process)');
  assert.equal(lockHolder(h), true);
  closeSync(a);
  assert.equal(lockHolder(h), false);
  const b = await holdLock(h); assert.ok(Number.isInteger(b)); closeSync(b);
});

test('lock: a holder that is killed releases the lock by itself', { skip: !IS_WIN && 'linux uses flock' }, async () => {
  const h = dir();
  const code = `import(${JSON.stringify(UTIL)}).then(async (u) => { if ((await u.holdLock(${JSON.stringify(h)})) === null) process.exit(3); setTimeout(() => process.kill(process.pid, 'SIGKILL'), 3000); });`;
  const c = spawn(process.execPath, ['-e', code], { stdio: 'ignore' });
  let held = false; for (let i = 0; i < 50 && !held; i++) { await sleep(100); held = lockHolder(h); }
  assert.equal(held, true, 'the child holds it');
  assert.equal(await holdLock(h), null);
  const how = await new Promise((r) => { c.on('exit', (code2, sig) => r(sig ?? code2)); });
  assert.notEqual(how, 3);
  assert.equal(lockHolder(h), false, 'released by the OS when the holder died');
  const s = await holdLock(h); assert.ok(Number.isInteger(s)); closeSync(s);
});

test('lock: a quick look by another program does not make a real start fail', { skip: !IS_WIN && 'linux uses flock' }, async () => {
  const h = dir(); let stop = false;
  const peek = (async () => { while (!stop) { lockHolder(h); await sleep(1); } })();
  try { for (let i = 0; i < 20; i++) { const fd = await holdLock(h); assert.ok(Number.isInteger(fd)); closeSync(fd); } } finally { stop = true; await peek; }
});

test('lock: different homes do not block each other', { skip: !IS_WIN && 'linux uses flock' }, async () => {
  const a = await holdLock(dir()); const b = await holdLock(dir());
  assert.ok(Number.isInteger(a) && Number.isInteger(b)); closeSync(a); closeSync(b);
});

test('endpoints: linux keeps fixed socket paths, windows uses fresh random pipes with tokens; both answer', async () => {
  const h = dir(); const e = newEndpoints(h, ['owner', 'agent']);
  if (IS_WIN) {
    assert.match(e.owner.path, /^\\\\\.\\pipe\\coin-agent-[0-9a-f]{32}-owner$/);
    assert.match(e.owner.token, /^[0-9a-f]{64}$/);
    assert.notEqual(e.owner.token, e.agent.token, 'each pipe has its own token');
    assert.notEqual(newEndpoints(h, ['owner']).owner.path, e.owner.path, 'a new start gets a new pipe name');
    assert.throws(() => endpoint(h, 'owner'), /not running/, 'no pipe list yet = not running');
  } else assert.deepEqual(e.owner, { path: join(h, 'run', 'owner.sock'), token: null });
  const srv = await serveSocket(e.owner.path, { ping: async () => 'pong' }, 0o600, e.owner.token); publishEndpoints(h, e);
  try { assert.deepEqual(endpoint(h, 'owner'), e.owner); assert.equal(await callSocket(endpoint(h, 'owner'), 'ping'), 'pong'); } finally { srv.close(); }
});

test('token: a request without the right token is refused', async () => {
  const h = dir(); const path = IS_WIN ? newEndpoints(h, ['t']).t.path : join(h, 'run', 't.sock'); const token = 'a'.repeat(64);
  const srv = await serveSocket(path, { ping: async () => 'pong' }, 0o600, token);
  try {
    await assert.rejects(callSocket(path, 'ping'), { code: 'UNAUTHORIZED' });
    await assert.rejects(callSocket({ path, token: 'b'.repeat(64) }, 'ping'), { code: 'UNAUTHORIZED' });
    await assert.rejects(callSocket({ path, token: 'a'.repeat(63) }, 'ping'), { code: 'UNAUTHORIZED' });
    assert.equal(await callSocket({ path, token }, 'ping'), 'pong');
  } finally { srv.close(); }
});

test('endpoints: a tampered pipe list is refused', { skip: !IS_WIN && 'windows only' }, () => {
  const h = dir();
  writeFileSync(join(h, 'run', 'pipes.json'), JSON.stringify({ owner: { path: String.raw`\\evil\pipe\x`, token: 'a'.repeat(64) } }));
  assert.throws(() => endpoint(h, 'owner'), /damaged/);
  writeFileSync(join(h, 'run', 'pipes.json'), JSON.stringify({ owner: { path: String.raw`\\.\pipe\coin-agent-${'0'.repeat(32)}-owner`, token: 'short' } }));
  assert.throws(() => endpoint(h, 'owner'), /damaged/);
});

test('folder lock-down: only this account, SYSTEM and Administrators, by SID; a bad SID refuses', async () => {
  const { ownerOnlyArgs } = await import(UTIL);
  const a = ownerOnlyArgs('C:\\Users\\me\\q', 'S-1-5-21-111-222-333-1001');
  assert.deepEqual(a, ['C:\\Users\\me\\q', '/inheritance:r', '/grant:r', '*S-1-5-21-111-222-333-1001:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '/q']);
  assert.ok(ownerOnlyArgs('d', 'S-1-12-1-1-2-3-4'));
  for (const bad of ['', 'S-1-1-0', 'S-1-5-32-545', 'S-1-5-21-1 & calc', 'S-1-5-21-1:(F)']) assert.throws(() => ownerOnlyArgs('d', bad), /SID/);
});

test('folder lock-down: the account SID is read from whoami as a table or as CSV; zero or two SIDs refuse', async () => {
  const { sidFromWhoami } = await import(UTIL);
  assert.equal(sidFromWhoami('"desktop-1\\me","S-1-5-21-1-2-3-1001"\r\n'), 'S-1-5-21-1-2-3-1001');
  assert.equal(sidFromWhoami('User Name         SID\n================= ===================\nPC\\root S-1-5-21-0-0-0-1000\n'), 'S-1-5-21-0-0-0-1000');
  assert.equal(sidFromWhoami('nothing here'), '');
  assert.equal(sidFromWhoami('S-1-5-21-1-2-3-4 S-1-5-21-5-6-7-8'), '');
});
