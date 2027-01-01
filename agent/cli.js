#!/usr/bin/env node
import { checkProducts } from './products.js';
import { spawn, spawnSync } from 'node:child_process';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, userInfo } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { createInterface } from 'node:readline/promises';
import { newOwnerKey, openPolicy, signPolicy } from './policy.js';
import { qrText } from './qr.js';
import { checkSettings, callSocket, endpoint, IS_WIN, lockHolder, ownerOnly, sleep, writeAtomic } from './util.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const HELP = `coin-agent — wallet, miner and shop for an AI agent

On the owner's own computer (the key must not stay on the agent machine):
  owner-key FILE                         make the owner key
  sign-policy POLICY.json --key FILE --out FILE
                                         sign the limits and the mining consent

On the agent machine:
  setup --owner ID --policy FILE --aic URL --agent ID --agent-key FILE [--config FILE]
                                         one command: prepare, install the service, start
  run                                    run in the foreground (no service)
  status                                 what is running, is it mining, limits used
  mining stop | start                    the owner's switch (the agent cannot undo a stop)
  emergency-stop [off]                   stop new payments, sales, withdrawals and mining at once
  phone add | list | remove ID           manage the owner's phones (pair with a QR code)
  set-policy FILE                        replace the limits (a higher version signed by the owner)
  backup FILE                            save the wallet
  stop | start                           stop or start the service
  uninstall [--delete-coins-and-keys]    remove the service; the wallet stays unless you ask

  --home DIR (default ~/.coin-agent), --no-service, --print-service`;
const fail = (m) => { console.error(m); process.exit(1); };
const { values: o, positionals: [cmd, ...rest] } = parseArgs({ allowPositionals: true, options: { home: { type: 'string' }, owner: { type: 'string' }, policy: { type: 'string' }, aic: { type: 'string' }, agent: { type: 'string' }, 'agent-key': { type: 'string' },
  config: { type: 'string' }, key: { type: 'string' }, out: { type: 'string' }, 'no-service': { type: 'boolean' }, 'print-service': { type: 'boolean' }, 'delete-coins-and-keys': { type: 'boolean' }, help: { type: 'boolean' } } });
const home = resolve(o.home ?? join(homedir(), '.coin-agent'));
const UNIT = 'coin-agent.service'; const unitDir = join(homedir(), '.config/systemd/user');
const ctl = (...a) => spawnSync('systemctl', ['--user', ...a], { stdio: 'inherit' }).status === 0;
const own = (m, p) => callSocket(endpoint(home, 'owner'), m, p);
const show = (x) => console.log(JSON.stringify(x, null, 2));
const ask = async (q2) => { const r = createInterface({ input: process.stdin, output: process.stdout }); try { return await r.question(q2); } finally { r.close(); } };
const need = (v, n) => v ?? fail(`missing ${n}\n\n${HELP}`);
const q = (s) => `"${s.replace(/(["\\])/g, '\\$1').replace(/%/g, '%%').replace(/\$/g, '$$$$')}"`;
const unit = () => `[Unit]
Description=AI agent coin wallet, node and miner (mines only when the owner's signed policy allows it)
After=network-online.target

[Service]
ExecStart=${q(process.execPath)} ${q(join(HERE, 'run.js'))} ${q(home)}
Restart=on-failure
RestartSec=10
TimeoutStopSec=150
# 정지 신호는 run.js 하나에만 — run.js 가 지갑(채굴기)을 먼저, 노드를 나중에 끈다(systemd 기본값은 모든 프로세스에 한꺼번에 보낸다)
KillMode=mixed
Nice=10
NoNewPrivileges=yes

[Install]
WantedBy=default.target
`;

const commands = {
  'owner-key': () => {
    const f = need(rest[0], 'FILE'); if (existsSync(f)) fail(`${f} exists; not overwriting a key`);
    const k = newOwnerKey(); writeFileSync(f, `${k.privateKey}\n`, { mode: 0o600, flag: 'wx' });
    console.log(`owner id: ${k.publicKey}\nKeep ${f} off the agent machine. Whoever has it can raise the limits.`);
  },
  'sign-policy': () => {
    const p = JSON.parse(readFileSync(need(rest[0], 'POLICY.json'), 'utf8'));
    writeFileSync(need(o.out, '--out'), `${signPolicy(readFileSync(need(o.key, '--key'), 'utf8').trim(), p)}\n`); console.log(`signed policy version ${p.version} for ${p.agent}`);
  },
  setup: async () => {
    const ownerPub = need(o.owner, '--owner'); const agent = need(o.agent, '--agent'); const jws = readFileSync(need(o.policy, '--policy'), 'utf8').trim();
    if (existsSync(join(home, 'config.json'))) fail(`${home} is already set up. To change the limits use set-policy.`);
    const { policy } = openPolicy(jws, ownerPub, { agent });                       // 서명이 맞지 않으면 아무것도 만들지 않는다
    const aicUrl = new URL(need(o.aic, '--aic')).origin; const key = readFileSync(need(o['agent-key'], '--agent-key'), 'utf8').trim();
    if (!key) fail('the agent key file is empty');
    const extra = o.config ? JSON.parse(readFileSync(o.config, 'utf8')) : {};
    for (const k of ['agent', 'ownerPub', 'aicUrl']) if (Object.hasOwn(extra, k)) fail(`${k} comes from the command line, not from --config`);
    checkProducts(extra); checkSettings({ chain: 'lab', ...extra, aicUrl });
    mkdirSync(home, { recursive: true, mode: 0o700 }); ownerOnly(home);   // Windows: 열쇠를 쓰기 전에 이 계정만
    writeAtomic(join(home, 'agent.key'), `${key}\n`); writeAtomic(join(home, 'policy.jws'), `${jws}\n`);
    writeAtomic(join(home, 'config.json'), JSON.stringify({ chain: 'lab', rpcPort: 29332, p2pPort: 29333, aicUrl, agent, ownerPub, ...extra }, null, 2));
    console.log(`home: ${home}\nmining: ${policy.mining.allowed ? `ALLOWED by the owner, up to ${policy.mining.cpu_percent}% of one core` : 'off'}\nMCP: ${process.execPath} ${join(HERE, 'mcp.js')} ${IS_WIN ? home : join(home, 'run/agent.sock')}`);
    if (!o['no-service']) await commands.start();
  },
  start: async () => {
    if (IS_WIN) return winStart();
    if (spawnSync('systemctl', ['--user', 'show-environment'], { stdio: 'ignore' }).status !== 0) fail(`no systemd user session here. Run it in the foreground instead:\n  ${process.execPath} ${join(HERE, 'cli.js')} run --home ${home}`);
    mkdirSync(unitDir, { recursive: true }); writeFileSync(join(unitDir, UNIT), unit());
    if (!(ctl('daemon-reload') && ctl('enable', '--now', UNIT))) fail('the service did not start');
    if (spawnSync('loginctl', ['show-user', userInfo().username, '-p', 'Linger'], { encoding: 'utf8' }).stdout?.trim() !== 'Linger=yes') console.log('It stops when you log out. To keep it running: loginctl enable-linger');
  },
  stop: async () => { if (IS_WIN) return winStop(); if (!ctl('disable', '--now', UNIT)) fail('the service could not be stopped'); },
  run: async () => { process.argv[2] = home; await import('./run.js'); },
  status: async () => show(await own('status')),
  mining: async () => { if (!['stop', 'start'].includes(rest[0])) fail('mining stop | start'); show(await own(`mining_${rest[0]}`)); },
  'set-policy': async () => show(await own('set_policy', { jws: readFileSync(need(rest[0], 'FILE'), 'utf8').trim() })),
  'emergency-stop': async () => show(await own(rest[0] === 'off' ? 'emergency_off' : 'emergency_stop')),
  phone: async () => {
    if (rest[0] === 'list') return show(await own('phone_list'));
    if (rest[0] === 'remove') return show(await own('phone_remove', { id: need(rest[1], 'ID') }));
    if (rest[0] !== 'add') fail('phone add | list | remove ID');
    const r = await own('phone_add');
    console.log('\nOn the phone, scan this code (or open the link). It works once, for 10 minutes. Do not share it.\n');
    console.log(qrText(r.url)); console.log(`\n${r.url}\n`);
    for (let s = await own('phone_offer'); ; s = await own('phone_offer')) {
      if (s.state === 'none') fail('the code expired; run phone add again');
      if (s.state === 'offered') {
        const yes = await ask(`Phone "${s.name}" shows check number ${s.check_code}. Is it the same on the phone? [y/N] `);
        return show(await own('phone_confirm', { accept: /^y(es)?$/i.test(yes.trim()), code: s.check_code }));
      }
      await new Promise((r2) => { setTimeout(r2, 1500); });
    }
  },
  backup: async () => { const f = resolve(need(rest[0], 'FILE')); if (existsSync(f)) fail(`${f} exists`); show(await own('backup', { path: f })); },
  uninstall: async () => {
    if (IS_WIN && lockHolder(home)) fail('it is still running; run "coin-agent stop" first');
    if (!IS_WIN && existsSync(join(unitDir, UNIT))) { ctl('disable', '--now', UNIT); rmSync(join(unitDir, UNIT)); ctl('daemon-reload'); }
    if (!IS_WIN && spawnSync('flock', ['-n', join(home, 'run', 'lock'), 'true']).status === 1 && existsSync(join(home, 'run', 'lock'))) fail('it is still running in the foreground; stop it first');
    if (!o['delete-coins-and-keys']) { console.log(`service removed. The wallet and keys are still in ${home}.`); return; }
    if (!existsSync(join(home, 'config.json'))) fail(`${home} is not a coin-agent home; nothing deleted`);      // 엉뚱한 폴더를 지우지 않는다
    rmSync(home, { recursive: true }); console.log(`service, wallet and keys removed from ${home}.`);
  },
};
// ── Windows: 서비스 대신 이 사용자 계정의 숨은 백그라운드 프로세스 ─────────────
// 관리자 권한을 쓰지 않는다. 로그인할 때 자동으로 켜는 일은 하지 않는다(주인이 직접 start 한다) — 기록은 run\agent.log
async function winStart() {
  if (lockHolder(home)) { console.log('already running'); return; }
  mkdirSync(join(home, 'run'), { recursive: true });
  const out = openSync(join(home, 'run', 'agent.log'), 'a');
  const p = spawn(process.execPath, [join(HERE, 'run.js'), home], { detached: true, windowsHide: true, stdio: ['ignore', out, out] });
  p.unref(); closeSync(out);
  for (let i = 0; i < 40 && !lockHolder(home); i++) await sleep(250);
  if (!lockHolder(home)) fail(`it did not start; see ${join(home, 'run', 'agent.log')}`);
  console.log(`started in the background. Log: ${join(home, 'run', 'agent.log')}\nTo stop it: coin-agent stop`);
}
async function winStop() {
  if (!lockHolder(home)) { console.log('not running'); return; }
  // 부탁에 지금 도는 실행의 번호를 적는다 — 번호가 없거나 낡았으면 그쪽이 무시한다. 막 켜져 번호가 바뀌면 다시 적는다
  const idFile = join(home, 'run', 'run-id'); const ask = join(home, 'run', 'stop.request');
  const readId = () => { try { const v = readFileSync(idFile, 'utf8').trim(); return /^[0-9a-f]{32}$/.test(v) ? v : null; } catch { return null; } };
  let sent = null;
  console.log('stopping (the miner, the wallet and then the node; up to 3 minutes)…');
  for (let i = 0; i < 720 && lockHolder(home); i++) {
    const id = readId();
    if (id && id !== sent) { writeAtomic(ask, id); sent = id; }
    await sleep(250);
  }
  if (lockHolder(home)) fail('it has not stopped yet; check the log and try again');
  console.log('stopped');
}

if (o['print-service']) { process.stdout.write(unit()); process.exit(0); }
if (o.help || !Object.hasOwn(commands, cmd ?? '')) { console.log(HELP); process.exit(o.help ? 0 : 1); }
try { await commands[cmd](); } catch (e) { fail(`${e.code ? `${e.code}: ` : ''}${e.message}`); }
