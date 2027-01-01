#!/usr/bin/env node
// 공개 시험망(qgtmtest) 채굴 — 이 PC 에서 에이전트 묶음(노드·지갑·채굴기)을 공개 시험망에 붙여 캔다.
//   · 상대는 DNS 시드로 찾는다(수동 -addnode 없음). 이 PC 의 노드는 127.0.0.1 에서만 받는다 — 밖에서 들어오지 않는다
//   · 채굴은 진짜 경로 그대로: 주인 서명 허가서 → 지갑 → 채굴기(안전 검사 guard 포함)
//   · 시험망 코인은 값이 없다. 주인 열쇠는 이 폴더에 둔다(시험망 한정 — 실제 설치는 coin-agent setup 으로, 주인 열쇠를 에이전트 컴퓨터에 두지 않는다)
// 사용: minepublic.mjs [--home DIR] [--cpu 50] [--minutes N]   (Ctrl+C 로 멈춘다. 다시 켜면 같은 지갑으로 이어서 캔다)
import { existsSync, mkdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { generateKeypair } from '../aic/sdk/aic.js';
import { newOwnerKey, signPolicy } from './policy.js';
import { callSocket, endpoint, IS_WIN, log, nodeRpc, ownerOnly, sleep, startPart, STOP_SIGNALS, writeAtomic } from './util.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const EXE = IS_WIN ? '.exe' : '';
const CHAIN = 'qgtmtest';
const { values: o } = parseArgs({ options: { home: { type: 'string' }, cpu: { type: 'string', default: '50' }, minutes: { type: 'string' } } });
const home = resolve(o.home ?? (IS_WIN ? join(process.env.LOCALAPPDATA ?? homedir(), 'Quagentum', 'public-test') : join(homedir(), '.quagentum-public-test')));
const cpu = Number(o.cpu);
if (!Number.isInteger(cpu) || cpu < 5 || cpu > 100) { console.error('--cpu must be a whole number from 5 to 100 (percent of the CPU)'); process.exit(2); }
const minutes = o.minutes === undefined ? Infinity : Number(o.minutes);
if (!(minutes > 0)) { console.error('--minutes must be a number above 0'); process.exit(2); }
const until = Date.now() + minutes * 60_000;
const bin = process.env.QUAGENTUM_BIN ?? join(HERE, '..', 'build', 'bin');
const bitcoind = join(bin, `bitcoind${EXE}`);
if (!existsSync(bitcoind)) { console.error(`node program not found: ${bitcoind}`); process.exit(2); }
process.env.COIN_AGENT_PQ ??= join(bin, `quagentum-pq${EXE}`);

// 1) 처음 한 번: 주인 열쇠·허가서(채굴만 허용, 지출·판매 0)·에이전트 열쇠·설정
if (!existsSync(join(home, 'config.json'))) {
  mkdirSync(home, { recursive: true, mode: 0o700 }); ownerOnly(home);   // 열쇠를 쓰기 «전에» 이 계정만 보게(Windows)
  const owner = newOwnerKey(); writeAtomic(join(home, 'owner.key'), `${owner.privateKey}\n`);
  const now = Math.floor(Date.now() / 1000);
  const policy = { type: 'coin-agent-policy/2', agent: 'public-test-pc', version: 1, issued_at: now, expires_at: now + 365 * 86400,
    mining: { allowed: true, cpu_percent: cpu, memory: 'auto', max_temp_c: 85, max_other_load_percent: 50 },
    spending: { per_payment_sat: 0, per_day_sat: 0, per_seller_day_sat: 0, max_fee_sat: 1, escrow_from_sat: 0, sellers: [] },
    selling: { allowed: false } };
  writeAtomic(join(home, 'policy.jws'), `${signPolicy(owner.privateKey, policy)}\n`);
  writeAtomic(join(home, 'agent.key'), `${generateKeypair().privateKey}\n`);
  // 포트는 공개 시험망 기본값(29245/29244). 노드는 127.0.0.1 에만 묶는다 — 나가는 연결로만 망에 붙는다
  writeAtomic(join(home, 'config.json'), JSON.stringify({ chain: CHAIN, rpcPort: 29244, p2pPort: 29245, aicUrl: 'https://aic.star365.site', agent: 'public-test-pc', ownerPub: owner.publicKey,
    nodeBinary: bitcoind }, null, 2));
  log(`new public test network wallet in ${home} (CPU up to ${cpu}%)`);
}

// 2) 에이전트 묶음 — 실제 설치의 «coin-agent run» 과 같은 프로그램
let stopping = false;
const agent = startPart(process.execPath, [join(HERE, 'run.js'), home], { ipc: IS_WIN });
agent.on('error', (e) => { log(`agent: ${e.code ?? e.message}`); if (!agent.pid) process.exit(1); });
agent.on('exit', (c, s) => { if (!stopping) { log(`agent ended (${s ?? `exit ${c}`})`); process.exit(1); } });
const walletRpc = nodeRpc({ port: 29244, cookieFile: join(home, 'node', CHAIN, '.cookie'), wallet: 'main', timeoutMs: 10_000 });

async function finish(code = 0) {
  if (stopping) return; stopping = true; log('stopping — the miner first, then the wallet, then the node (up to 3 minutes)');
  const done = new Promise((r) => { if (agent.exitCode !== null || agent.signalCode) r(); else agent.on('exit', r); });
  if (agent.exitCode === null && !agent.signalCode) {
    if (IS_WIN) { if (agent.connected) agent.send('stop', (e) => { if (e) log('agent did not take the stop message:', e.code ?? e.message); }); else agent.kill(); } else agent.kill('SIGTERM');
  }
  const k = setTimeout(() => agent.kill('SIGKILL'), 180_000); await done; clearTimeout(k);
  log('stopped. Start again to continue with the same wallet.'); process.exit(code);
}
for (const s of STOP_SIGNALS) process.on(s, () => finish(0));

// 3) 30초마다 한 줄: 높이·상대 수·채굴 상태·찾은 블록·코인
let last = '';
while (!stopping) {
  await sleep(Number(process.env.MINETEST_EVERY_MS ?? 30_000));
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
