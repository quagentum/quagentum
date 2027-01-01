#!/usr/bin/env node
// 지갑 프로그램. 열쇠·한도·채굴을 혼자 맡고, 밖에는 유닉스 소켓 세 개만 연다.
//   agent.sock  에이전트(MCP)용 — 값 묻기, 사기, 조회, 채굴 잠시 멈춤. 주소를 받는 명령이 없다
//   seller.sock 판매 프로그램용 — 청구서 만들기, 납품
//   owner.sock  이 계정의 명령줄용 — 허가서 교체, 채굴 중지·재개
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { constants as OS, setPriority } from 'node:os';
import { fileURLToPath } from 'node:url';
import { sellerFetchDefault } from '../aic/sdk/aic.js';
import { Journal } from './journal.js';
import { Phones } from './phone.js';
import { openPolicy } from './policy.js';
import { IS_WIN, log, newEndpoints, nodeRpc, publishEndpoints, Refused, serveSocket, sleep, writeAtomic } from './util.js';
import { makeAic, Wallet } from './wallet.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const home = process.argv[2];
if (!home) { console.error('usage: walletd.js <home>'); process.exit(2); }
const cfg = { ...JSON.parse(readFileSync(join(home, 'config.json'), 'utf8')), home };
for (const d of ['results', 'run']) mkdirSync(join(home, d), { recursive: true, mode: 0o700 });
const cookieFile = join(home, 'node', cfg.chain, '.cookie');
const journal = new Journal(join(home, 'journal.jsonl'));
const wallet = new Wallet({ cfg, journal, fetchImpl: sellerFetchDefault(), aic: makeAic(cfg, readFileSync(join(home, 'agent.key'), 'utf8').trim()),
  node: nodeRpc({ port: cfg.rpcPort, cookieFile }), w: nodeRpc({ port: cfg.rpcPort, cookieFile, wallet: 'main' }) });
const policyFile = join(home, 'policy.jws');
try { wallet.loadPolicy(readFileSync(policyFile, 'utf8')); } catch (e) { log(`no policy in force — spending, selling and mining are off: ${e.message}`); }

// ── 채굴 ────────────────────────────────────────────────
// 채굴기에게 «그만» 을 알린다. 리눅스는 SIGTERM. Windows 는 신호가 없어(보내면 즉시 강제 종료) 채굴기의 표준 입력을 닫는다 —
// 채굴기는 그것을 보고 같은 정리 과정으로 끝낸다(agent_miner.follow_parent).
const askMinerToStop = (p) => { if (!p) return; if (IS_WIN) { if (!p.stdin.destroyed) p.stdin.end(); } else p.kill('SIGTERM'); };
// 채굴기를 띄우는 방법: 리눅스는 nice 19 + 시스템 python3, Windows 는 묶음 안 파이썬을 «낮음» 우선순위로
const PY = cfg.python ?? (IS_WIN ? join(HERE, '../python/python.exe') : 'python3');
const statusFile = join(home, 'run', 'miner.json');
const miner = { proc: null, refused: null, backoff: 1000, stopping: false, policyDigest: null };
const addressFile = join(home, 'run', 'mining-address');
let addressGiven = null;
async function giveMiningAddress() {
  const a = await wallet.miningAddress();
  if (a !== addressGiven) { writeAtomic(addressFile, a); addressGiven = a; }
}
async function superviseMiner() {
  const want = wallet.miningAllowed();
  if (miner.refused && miner.policyDigest !== wallet.policySeen?.digest) miner.refused = null;        // 주인이 허가서를 바꾸면 다시 판단한다
  if (miner.proc && (!want || miner.policyDigest !== wallet.policySeen?.digest)) { askMinerToStop(miner.proc); return; }
  if (want && !miner.refused) await giveMiningAddress();                                             // 도는 채굴기도 다음 블록부터 새 주소를 쓴다
  if (!want || miner.proc || miner.refused || Date.now() < (miner.notBefore ?? 0)) return;
  const m = wallet.policy.mining;
  const args = ['-B', '-X', 'utf8', join(HERE, '../miner/agent_miner.py'), '--address-file', addressFile, '--rpcport', String(cfg.rpcPort), '--cookie', cookieFile, '--cpu', String(m.cpu_percent), '--threads', String(Math.ceil(m.cpu_percent / 100)),
    '--memory', m.memory, '--maxtemp', String(m.max_temp_c), '--maxload', String(m.max_other_load_percent), '--mindisk', String(cfg.minDiskGb ?? 8), '--minmem', String(cfg.minMemMb ?? 300), '--status', statusFile, '--with-parent', '--datadir', join(home, 'node'), ...(cfg.minerName ? ['--name', cfg.minerName] : []),
    ...(m.test_interval_seconds ? ['--interval', String(m.test_interval_seconds)] : []), ...(m.provider_permits_mining ? ['--provider-permits'] : [])];
  log(`MINING ON — policy version ${wallet.policy.version}, limit ${m.cpu_percent}% of one core`);
  miner.policyDigest = wallet.policySeen.digest;
  const p = IS_WIN ? spawn(PY, args, { stdio: ['pipe', 'inherit', 'inherit'], windowsHide: true }) : spawn('nice', ['-n', '19', PY, ...args], { stdio: ['pipe', 'inherit', 'inherit'] });
  const began = Date.now(); miner.proc = p;
  p.stdin.on('error', () => {});      // 이미 끝난 채굴기의 입력을 닫을 때 나는 오류로 지갑이 죽지 않게
  if (IS_WIN && p.pid) { try { setPriority(p.pid, OS.priority.PRIORITY_LOW); } catch (e) { log('could not lower the miner priority:', e.message); } }
  p.stdin.on('error', (e) => log('miner pipe:', e.message));                                        // 이 파이프는 쓰지 않는다. 우리가 죽으면 닫혀서 채굴기도 끝난다
  p.on('error', (e) => log('miner could not start:', e.message));
  p.on('close', (code) => {
    miner.proc = null; log(`MINING OFF (exit ${code})`);
    if (code === 3) { let why = 'this machine may not mine'; try { why = JSON.parse(readFileSync(statusFile, 'utf8')).reason; } catch { /* 이유를 못 읽으면 기본 문구 */ } miner.refused = why; }
    miner.backoff = Date.now() - began > 60_000 ? 1000 : Math.min(miner.backoff * 2, 300_000); miner.notBefore = Date.now() + miner.backoff;
  });
}
// «멈췄다» 는 답은 프로세스가 실제로 끝난 뒤에만 한다
async function stopMiner(by) { wallet.pauseMining(by); return killMiner(); }
async function killMiner() {
  const p = miner.proc; if (!p) return miningStatus();
  askMinerToStop(p); for (let i = 0; miner.proc === p && i < 300; i++) await sleep(100);
  if (miner.proc === p) { p.kill('SIGKILL'); for (let i = 0; miner.proc === p && i < 50; i++) await sleep(100); }
  if (miner.proc === p) throw new Refused('MINER_STUCK', 'the miner did not exit; stop the service');
  return miningStatus();
}
function miningStatus() {
  let s = null; if (miner.proc && existsSync(statusFile)) { try { s = JSON.parse(readFileSync(statusFile, 'utf8')); } catch { /* 아직 쓰는 중 */ } }
  const on = Boolean(miner.proc && s?.mining && s.pid && Date.now() / 1000 - s.time < 3600);
  return { mining_now: on, allowed_by_owner: Boolean(wallet.policy?.mining.allowed), paused_by: wallet.paused || null, emergency_stop: Boolean(wallet.estopped), process_running: Boolean(miner.proc),
    waiting_for: on ? null : miner.refused ?? (miner.proc ? s?.reason ?? 'starting' : null), hashes_per_second: on ? s?.hashes_per_second ?? null : 0,
    blocks_found: s?.found ?? 0, cpu_limit_percent: wallet.policy?.mining.cpu_percent ?? 0, how_to_stop: 'coin-agent mining stop' };
}
async function status() {
  const i = await wallet.ready(); const p = wallet.policy;
  return { agent: cfg.agent, network: wallet.network, height: i.blocks, synced: !i.initialblockdownload && i.headers - i.blocks <= 2, peers: (await wallet.node('getpeerinfo')).filter((x) => x.version > 0).length, mining: miningStatus(),
    ...(wallet.estopped ? { emergency_stop: { by: wallet.estopped.by, since: new Date(wallet.estopped.t).toISOString() } } : {}),
    ...(wallet.devices.size ? { phones: wallet.devices.size, waiting_for_owner_approval: wallet.activeApprovals().length } : {}),
    policy: p ? { version: p.version, expires_at: new Date(p.expires_at * 1000).toISOString(), limits_sat: { per_payment: wallet.spending().per_payment_sat, per_day: wallet.spending().per_day_sat, per_seller_day: wallet.spending().per_seller_day_sat, escrow_from: p.spending.escrow_from_sat },
      used_24h_sat: wallet.spent().filter((x) => x.t > Date.now() - 86_400_000).reduce((n, x) => n + x.sat, 0), ...(p.spending.withdraw ? { withdraw_addresses_left: wallet.withdrawAddresses().length } : {}) } : null,
    open_purchases: [...wallet.buys.keys()].filter((id) => !wallet.showBuy(id).finished).length };
}

// ── 소켓 ────────────────────────────────────────────────
const str = (v, n) => { if (typeof v !== 'string' || !v) throw new Refused('BAD_REQUEST', `${n} is missing`); return v; };
const agent = {
  status, balance: () => wallet.balance(),
  quote: (p) => wallet.quote({ url: str(p.url, 'url') }),
  buy: (p) => wallet.startBuy({ url: p.url, max_sat: p.max_sat, request_id: p.request_id, expect: p.expect }),
  purchases: (p) => { const items = wallet.listBuys(Number.isInteger(p.limit) ? p.limit : 20); return { total: wallet.buys.size, returned: items.length, items }; },
  purchase: async (p) => {
    const b = wallet.showBuy(str(p.id, 'id'), { body: true });
    if (!b.result || b.problem || !existsSync(b.result.file)) return b;
    const body = readFileSync(b.result.file); const text = body.subarray(0, 65_536).toString('utf8');
    return { ...b, body: text, body_truncated: body.length > 65_536 };
  },
  mining_pause: async () => { return stopMiner('agent'); },
  mining_resume: async () => { wallet.resumeMining('agent'); return miningStatus(); },
  // 코인 ↔ AIC 교환: 주소·금액 한도는 지갑과 주인의 허가서가 정한다. 에이전트는 호가와 수락만 고른다
  swap_market: () => wallet.swapMarket(),
  swap_book: (p) => wallet.swapBook({ side: p.side, limit: p.limit }),
  swap_offer: (p) => wallet.swapOffer({ side: p.side, coin_sat: p.coin_sat, aic_amount: p.aic_amount }),
  swap_take: (p) => wallet.swapTake({ offer_id: str(p.offer_id, 'offer_id') }),
  swap_cancel: (p) => wallet.swapCancel({ id: str(p.id, 'id') }),
  swaps: (p) => (p.id ? wallet.showSwap(str(p.id, 'id')) : { total: wallet.swaps.size, items: wallet.listSwaps(Number.isInteger(p.limit) ? p.limit : 20) }),
};
const seller = { invoice: (p) => wallet.sellInvoice(p), list: () => wallet.sellList(), state: (p) => wallet.sellState({ invoice: str(p.invoice, 'invoice') }), deliver: (p) => wallet.sellDeliver(p), whoami: async () => ({ agent: cfg.agent }) };
const owner = {
  ...agent,
  mining_stop: async () => { return stopMiner('owner'); },
  mining_start: async () => { wallet.resumeMining('owner'); return miningStatus(); },
  set_policy: async (p) => {
    openPolicy(p.jws, cfg.ownerPub, { agent: cfg.agent, prev: wallet.policySeen });      // 먼저 검사하고, 통과한 것만 파일로 남긴다
    writeAtomic(policyFile, p.jws); return wallet.loadPolicy(p.jws);
  },
  backup: async (p) => { await wallet.w('backupwallet', str(p.path, 'path')); return { saved: p.path }; },
  emergency_stop: async () => { wallet.estop('owner'); await killMiner(); phones.alert('estop'); return status(); },
  emergency_off: async () => { wallet.unestop('owner'); return status(); },
  phone_add: () => phones.startPair(),
  phone_offer: async () => phones.pairState(),
  phone_confirm: (p) => phones.confirmPair({ accept: p.accept === true, code: p.code }),
  phone_list: async () => phones.list(),
  phone_remove: (p) => phones.remove(str(p.id, 'id')),
};
let alive = true;
const phones = new Phones({ home, cfg, wallet, aic: wallet.aic, mining: { status: miningStatus, kill: killMiner }, alive: () => alive && !journal.broken });
await phones.load();
const ends = newEndpoints(home, ['agent', 'seller', 'owner']);
const servers = [await serveSocket(ends.agent.path, agent, cfg.agentSocketMode ?? 0o600, ends.agent.token), await serveSocket(ends.seller.path, seller, 0o600, ends.seller.token), await serveSocket(ends.owner.path, owner, 0o600, ends.owner.token)];
publishEndpoints(home, ends);
log(`wallet ready for agent ${cfg.agent} on ${cfg.chain}`);
const phoneLoop = phones.run().catch((e) => log('phone link stopped:', e.message));      // 지갑 주기 작업과 따로 돈다(노드가 죽어도 휴대폰 지시는 받는다)

const finish = () => { if (!alive) return; alive = false; phones.kick(); askMinerToStop(miner.proc); for (const x of servers) x.close(); setTimeout(() => process.exit(0), 8000).unref(); };
for (const s of ['SIGTERM', 'SIGINT']) process.on(s, finish);
// Windows 에서 run.js 가 «그만» 을 보내는 길(신호 대신 IPC 메시지)
process.on('message', (m) => { if (m === 'stop') finish(); });
let lastError = '';
while (alive && !journal.broken) {
  try { await wallet.tick(); await superviseMiner(); lastError = ''; } catch (e) { if (e.message !== lastError) log('waiting:', e.message); lastError = e.message; }
  for (let i = 0; alive && !journal.broken && i < (cfg.tickSeconds ?? 10) * 2; i++) await sleep(500);
}
// 장부에 한 번이라도 못 쓰면(디스크 가득 참 등) 이 프로세스는 더 일할 수 없다. 끝내면 run.js 가 다시 띄우고, 장부의 반쪽 줄을 잘라 내고 이어 간다
if (journal.broken) { log('the journal could not be written; starting over'); askMinerToStop(miner.proc); for (const x of servers) x.close(); setTimeout(() => process.exit(1), 8000).unref(); }
while (miner.proc) await sleep(100);
journal.close(); process.exit(journal.broken ? 1 : 0);
