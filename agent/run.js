#!/usr/bin/env node
// 노드·지갑·판매 프로그램을 띄우고, 죽으면 다시 띄운다. 화면(표준 출력)에 무엇이 도는지 그대로 적는다.
import { spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, openSync, readFileSync, rmSync, writeSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { checkSettings, holdLock, IS_WIN, ownerOnly, log, nodeRpc, sleep, startPart, STOP_SIGNALS, writeAtomic } from './util.js';

const HERE = dirname(fileURLToPath(import.meta.url)); const home = process.argv[2];
const cfg = JSON.parse(readFileSync(join(home, 'config.json'), 'utf8'));
checkSettings(cfg);
for (const d of ['node', 'run', 'results']) mkdirSync(join(home, d), { recursive: true, mode: 0o700 });
ownerOnly(home);                                                    // Windows: 집 폴더를 이 계정만(리눅스는 아무 일 없음 — 0700 이 이미 지킨다)
// 같은 집에서 두 벌이 돌면 장부가 엉킨다. 잠금은 프로세스가 죽으면 저절로 풀린다(flock).
// Windows 에는 flock 이 없다 → run\lock 을 배타 공유 모드로 열어 쥔다(util.holdLock — 죽으면 OS 가 푼다)
if (IS_WIN) {
  if (!(await holdLock(home))) { console.error('already running for this home'); process.exit(75); }
} else {
  // 잠금은 이 프로세스가 연 파일(fd)에 건다 — flock(1) 은 넘겨받은 fd 3 에 잠금만 걸고 끝나고, 잠금은 이 프로세스가 fd 를 쥐는 동안 남는다.
  // «run.js → flock → run.js» 로 감싸면 systemd 가 정지 신호를 셋 모두에 한꺼번에 보내 flock 이 죽고 서비스가 «failed» 로 끝나며,
  // 지갑 → 노드 정지 순서도 지켜지지 않는다. 그래서 감싸지 않고 이 프로세스 안에서 잠근다.
  const fd = openSync(join(home, 'run', 'lock'), 'a', 0o600);
  const r = spawnSync('flock', ['-n', '-E', '75', '3'], { stdio: ['ignore', 'inherit', 'inherit', fd] });
  if (r.status === 75) { console.error('already running for this home'); process.exit(75); }
  if (r.status !== 0) { console.error(`could not take the lock (${r.error?.message ?? `flock exit ${r.status}`})`); process.exit(1); }
}
writeSync(openSync(join(home, 'run', 'main.pid'), 'w', 0o600), String(process.pid));

const EXE = IS_WIN ? '.exe' : '';
const bin = cfg.nodeBinary ?? join(HERE, `../build/bin/bitcoind${EXE}`);
if (cfg.nodeBinary) process.env.COIN_AGENT_PQ ??= join(dirname(bin), `quagentum-pq${EXE}`);      // 허가서 검사도 같은 빌드로
const PARTS = {
  node: [bin, [`-chain=${cfg.chain}`, `-datadir=${join(home, 'node')}`, `-rpcport=${cfg.rpcPort}`, `-bind=${cfg.p2pBind ?? '127.0.0.1'}:${cfg.p2pPort}`, '-listenonion=0', '-natpmp=0', '-rxcaches=1', '-rxthreads=1', '-dbcache=16', '-maxmempool=20', '-par=1', '-printtoconsole=0',
    ...(cfg.nodeArgs ?? []), ...(cfg.peers ?? []).map((p) => `-addnode=${p}`)], 120_000],
  wallet: [process.execPath, [join(HERE, 'walletd.js'), home], 15_000, true],
  ...(cfg.sellPort ? { seller: [process.execPath, [join(HERE, 'seller.js'), home], 5_000] } : {}),
};
let alive = true; const live = {};
const note = () => writeAtomic(join(home, 'run', 'pids.json'), JSON.stringify(Object.fromEntries(Object.entries(live).map(([k, p]) => [k, p.pid]))));
async function keep(name) {
  const [cmd, args] = PARTS[name]; let wait = 1000;
  while (alive) {
    const ipc = IS_WIN && PARTS[name][3];       // Windows: 지갑에게 «그만» 을 신호 대신 IPC 로 보낸다
    const t = Date.now(); const p = startPart(cmd, args, { ipc });
    live[name] = p; note(); log(`${name} started (pid ${p.pid ?? '-'})`);
    const why = await new Promise((r) => { p.on('close', (c, s) => r(s ?? `exit ${c}`)); p.on('error', (e) => r(e.message)); });
    delete live[name]; note(); if (!alive) return;
    wait = Date.now() - t > 60_000 ? 1000 : Math.min(wait * 2, 60_000);
    log(`${name} stopped (${why}); restarting in ${wait / 1000}s`);
    for (let i = 0; alive && i < wait; i += 250) await sleep(250);
  }
}
async function stop() {
  if (!alive) return; alive = false; log('stopping');
  for (const name of ['seller', 'wallet', 'node']) {                // 지갑이 채굴기를 멈추고 장부를 닫은 뒤에 노드를 끈다
    const p = live[name]; if (!p) continue;
    const done = new Promise((r) => { p.on('close', r); }); politeStop(name, p);
    const k = setTimeout(() => p.kill('SIGKILL'), PARTS[name][2]); await done; clearTimeout(k);
  }
}
// 정리하고 끝내라는 부탁. 리눅스는 SIGTERM. Windows 에는 다른 프로세스에 보낼 신호가 없어(보내면 즉시 강제 종료):
// 지갑은 IPC 메시지, 노드는 RPC stop(쿠키 인증), 판매 프로그램은 바로 끝낸다(상태를 갖지 않는다).
const rpc = nodeRpc({ port: cfg.rpcPort, cookieFile: join(home, 'node', cfg.chain, '.cookie'), timeoutMs: 10_000 });
function politeStop(name, p) {
  if (!IS_WIN) return p.kill('SIGTERM');
  // 콜백을 주면 보내기 실패(이미 끝난 상대 — EPIPE)가 'error' 사건이 아니라 여기로 온다(Wine 에서는 실패가 프로그램을 죽였다)
  if (name === 'wallet' && p.connected) return p.send('stop', (e) => { if (e) log('wallet did not take the stop message (it may already be gone):', e.code ?? e.message); });
  // 거절돼도 바로 죽이지 않는다 — 켜지는 중이라 아직 답하지 못할 수 있다. 시간 초과(아래)만 강제로 끝낸다
  if (name === 'node') return rpc('stop').catch((e) => log('node did not take the stop request (it may already be stopping):', e.message));
  return p.kill();
}
for (const s of STOP_SIGNALS) process.on(s, stop);
process.on('message', (m) => { if (m === 'stop') stop(); });      // 부모(minetest 등)가 Windows 에서 «그만» 을 보내는 길
// Windows 의 «coin-agent stop»: 이 계정의 집 폴더에 부탁 파일을 둔다(다른 사용자는 이 폴더에 쓸 수 없다)
if (IS_WIN) {
  // 부탁에는 이 실행의 번호(run-id, 잠금을 잡은 뒤에 쓴다)가 적혀 있어야 한다. 번호가 다르면 이전 실행에게 온 부탁이다.
  // 시각 비교는 경계가 모호하고, 시작 때 무조건 지우면 막 쓴 부탁을 잃는다
  const runId = randomBytes(16).toString('hex');
  writeAtomic(join(home, 'run', 'run-id'), runId);
  const ask = join(home, 'run', 'stop.request');
  const t = setInterval(() => {
    let want; try { want = readFileSync(ask, 'utf8').trim(); } catch { return; }
    // 번호가 다른 부탁은 지우지 않고 무시만 한다 — 읽은 뒤 지우는 사이에 «stop» 이 새로 적은 부탁을 지울 수 있다
    if (want !== runId) { if (!t.warned) { t.warned = true; log('an old stop request from an earlier run was ignored'); } return; }
    rmSync(ask, { force: true }); clearInterval(t); stop();
  }, 500);
}
if (!existsSync(bin)) { console.error(`node program not found: ${bin}`); process.exit(2); }
await Promise.all(Object.keys(PARTS).map(keep));
log('all stopped'); process.exit(0);
