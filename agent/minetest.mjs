#!/usr/bin/env node
// 내 PC 채굴 시험 — 이 컴퓨터 안에서만 도는 시험 체인(lab, 처음부터 새로)을 실제 에이전트 묶음으로 캔다.
//   · 노드 둘(에이전트 노드 + 짝 노드)을 127.0.0.1 에만 묶는다 — 밖에서 들어올 수도, 밖으로 나갈 수도 없다(-connect·seed 끔)
//   · 채굴은 진짜 경로 그대로: 주인 서명 허가서 → 지갑 → 채굴기(안전 검사 guard 포함)
//   · 여기서 캔 코인은 이 PC 의 시험 체인에만 있다. 공개 시험망이 열리면 그쪽은 따로다.
// 사용: minetest.mjs [--home DIR] [--cpu 50] [--reset]   (Ctrl+C 로 멈춘다. 다시 켜면 이어서 캔다)
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { generateKeypair } from '../aic/sdk/aic.js';
import { newOwnerKey, signPolicy } from './policy.js';
import { callSocket, endpoint, IS_WIN, lockHolder, log, nodeRpc, ownerOnly, sleep, startPart, STOP_SIGNALS, writeAtomic } from './util.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const EXE = IS_WIN ? '.exe' : '';
const { values: o } = parseArgs({ options: { home: { type: 'string' }, cpu: { type: 'string', default: '50' }, reset: { type: 'boolean' }, minutes: { type: 'string' } } });
const base = resolve(o.home ?? (IS_WIN ? join(process.env.LOCALAPPDATA ?? homedir(), 'Quagentum', 'minetest') : join(homedir(), '.quagentum-minetest')));
const cpu = Number(o.cpu);
if (!Number.isInteger(cpu) || cpu < 5 || cpu > 100) { console.error('--cpu must be a whole number from 5 to 100 (percent of the CPU)'); process.exit(2); }
const minutes = o.minutes === undefined ? Infinity : Number(o.minutes);
if (!(minutes > 0)) { console.error('--minutes must be a number above 0'); process.exit(2); }   // NaN·0·음수 거부
const until = Date.now() + minutes * 60_000;
const home = join(base, 'agent'); const partner = join(base, 'partner');
const bin = process.env.QUAGENTUM_BIN ?? join(HERE, '..', 'build', 'bin');
const bitcoind = join(bin, `bitcoind${EXE}`);
if (!existsSync(bitcoind)) { console.error(`node program not found: ${bitcoind}`); process.exit(2); }
process.env.COIN_AGENT_PQ ??= join(bin, `quagentum-pq${EXE}`);

// 이 PC 에서 이미 쓰는 포트와 겹치지 않게 실제 설치(29332/29333)와 다른 번호를 쓴다
const PORT = { agentRpc: 29352, agentP2p: 29353, partnerRpc: 29362, partnerP2p: 29363 };
const LOCAL = ['-dnsseed=0', '-fixedseeds=0', '-maxtipage=315360000'];      // 처음부터 새 체인: 시작 블록이 오래돼도 동기화 중으로 보지 않게

// 돌고 있는 시험인가: 지갑 묶음(run.js)이 잠금을 쥐고 있다(Windows 배타 열기, 리눅스 flock)
const running = (h) => IS_WIN ? lockHolder(h) : existsSync(join(h, 'run', 'lock')) && spawnSync('flock', ['-n', join(h, 'run', 'lock'), 'true']).status !== 0;
if (o.reset && existsSync(base)) {
  if (!existsSync(join(base, '.quagentum-minetest'))) { console.error(`${base} is not a mining-test folder; not deleting it`); process.exit(2); }
  if (running(home)) { console.error('this mining test is running; stop it first (Ctrl+C in its window), then reset'); process.exit(75); }
  rmSync(base, { recursive: true, force: true }); log('old test removed');
}

// 보상 규칙이 바뀌면 옛 체인을 이어 캘 수 없다(발행량이 맞지 않는다). 표식 파일에 규칙을 적어 두고 다르면 시작하지 않는다
const MARK = 'mining test folder — safe to delete\nrules: emission-100m\n';
if (existsSync(join(home, 'config.json')) && (() => { try { return readFileSync(join(base, '.quagentum-minetest'), 'utf8') !== MARK; } catch { return true; } })()) {
  console.error(`this folder holds a test chain mined under the earlier reward rules: ${base}\nThe test coins have no value. Start over with:  ${IS_WIN ? 'mine-test.cmd' : 'minetest.mjs'} --reset`); process.exit(2);
}

// 1) 처음 한 번: 시험용 주인 열쇠·허가서·에이전트 열쇠. 시험 폴더 안에만 둔다(실제 설치의 주인 열쇠는 에이전트 컴퓨터에 두지 않는다)
if (!existsSync(join(home, 'config.json'))) {
  mkdirSync(home, { recursive: true, mode: 0o700 }); mkdirSync(partner, { recursive: true, mode: 0o700 });
  ownerOnly(base);                                                   // 열쇠를 쓰기 «전에» 이 계정만 보게(Windows)
  writeAtomic(join(base, '.quagentum-minetest'), MARK);
  const owner = newOwnerKey(); writeAtomic(join(base, 'test-owner.key'), `${owner.privateKey}\n`);
  const now = Math.floor(Date.now() / 1000);
  const policy = { type: 'coin-agent-policy/2', agent: 'pc-mining-test', version: 1, issued_at: now, expires_at: now + 365 * 86400,
    mining: { allowed: true, cpu_percent: cpu, memory: 'auto', max_temp_c: 85, max_other_load_percent: 50 },
    spending: { per_payment_sat: 0, per_day_sat: 0, per_seller_day_sat: 0, max_fee_sat: 1, escrow_from_sat: 0, sellers: [] },
    selling: { allowed: false } };
  writeAtomic(join(home, 'policy.jws'), `${signPolicy(owner.privateKey, policy)}\n`);
  writeAtomic(join(home, 'agent.key'), `${generateKeypair().privateKey}\n`);
  writeAtomic(join(home, 'config.json'), JSON.stringify({ chain: 'lab', rpcPort: PORT.agentRpc, p2pPort: PORT.agentP2p, aicUrl: 'https://aic.star365.site', agent: 'pc-mining-test', ownerPub: owner.publicKey,
    nodeBinary: bitcoind, nodeArgs: LOCAL, peers: [`127.0.0.1:${PORT.partnerP2p}`] }, null, 2));
  log(`new mining test in ${base} (CPU up to ${cpu}%)`);
}

// 2) 짝 노드(채굴기는 연결된 상대가 1 이상일 때만 캔다 — 실제 망과 같은 조건)
const kids = [];
const start = (name, cmd, args) => {
  const p = startPart(cmd, args, { ipc: name === 'agent' && IS_WIN });
  p.on('error', (e) => { log(`${name}: ${e.code ?? e.message}`); if (!p.pid && !stopping) finish(1); });   // 아예 못 켰으면 시험을 끝낸다
  kids.push({ name, p }); p.on('exit', (c, s) => { if (!stopping) { log(`${name} ended (${s ?? `exit ${c}`}); stopping the test`); finish(1); } });
  return p;
};
start('partner node', bitcoind, ['-chain=lab', `-datadir=${partner}`, `-rpcport=${PORT.partnerRpc}`, `-bind=127.0.0.1:${PORT.partnerP2p}`, '-listen=1', '-listenonion=0', '-natpmp=0',
  '-rxcaches=1', '-rxthreads=1', '-dbcache=8', '-maxmempool=10', '-par=1', '-printtoconsole=0', ...LOCAL, `-connect=127.0.0.1:${PORT.agentP2p}`]);
// 3) 에이전트 묶음(노드·지갑·채굴기) — 실제 설치의 «coin-agent run» 과 같은 프로그램
const agent = start('agent', process.execPath, [join(HERE, 'run.js'), home]);

const partnerRpc = nodeRpc({ port: PORT.partnerRpc, cookieFile: join(partner, 'lab', '.cookie'), timeoutMs: 10_000 });
const walletRpc = nodeRpc({ port: PORT.agentRpc, cookieFile: join(home, 'node', 'lab', '.cookie'), wallet: 'main', timeoutMs: 10_000 });
let stopping = false;
async function finish(code = 0) {
  if (stopping) return; stopping = true; log('stopping — the miner first, then the wallet, then the nodes (up to 3 minutes)');
  const done = (p) => new Promise((r) => { if (p.exitCode !== null || p.signalCode) r(); else p.on('exit', r); });
  const alive = agent.exitCode === null && !agent.signalCode;
  // 이미 끝난 에이전트에 보내면 EPIPE — 콜백이 받게 해 프로그램이 죽지 않게 한다(«coin-agent stop» 뒤 Wine 에서 확인)
  if (!alive) { /* run.js 가 이미 정리했다 */ } else if (IS_WIN) { if (agent.connected) agent.send('stop', (e) => { if (e) log('agent did not take the stop message:', e.code ?? e.message); }); else agent.kill(); } else agent.kill('SIGTERM');      // run.js 가 지갑→노드 순으로 정리한다
  const k1 = setTimeout(() => agent.kill('SIGKILL'), 180_000); await done(agent); clearTimeout(k1);
  const pp = kids[0].p; await partnerRpc('stop').catch((e) => log('partner node did not take the stop request (it may already be stopping):', e.message));
  const k2 = setTimeout(() => pp.kill('SIGKILL'), 120_000); await done(pp); clearTimeout(k2);
  log('stopped. Start again to continue mining the same test chain.'); process.exit(code);
}
for (const s of STOP_SIGNALS) process.on(s, () => finish(0));

// 4) 30초마다 한 줄: 높이·상대 수·채굴 상태·찾은 블록·코인(다 익은 것 / 익는 중)

let last = '';
while (!stopping) {
  await sleep(IS_WIN ? 30_000 : Number(process.env.MINETEST_EVERY_MS ?? 30_000));
  if (stopping) break;
  try {
    const s = await callSocket(endpoint(home, 'owner'), 'status', {}, 20_000);
    const b = await walletRpc('getbalances').catch(() => null);
    const m = s.mining;
    const line = `height ${s.height} · peers ${s.peers} · ${m.mining_now ? `mining ${m.hashes_per_second ?? '?'} H/s` : `waiting (${m.waiting_for ?? m.paused_by ?? 'starting'})`} · blocks found ${m.blocks_found}`
      + (b ? ` · coins ${b.mine.trusted} ready, ${b.mine.immature} maturing` : '');
    if (line !== last) log(line); last = line;
  } catch (e) { log('waiting for the wallet:', e.message); }
  if (Date.now() > until) await finish(0);
}
