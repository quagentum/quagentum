import { execFileSync, spawn } from 'node:child_process';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { closeSync, constants as fsConstants, fsyncSync, openSync, readFileSync, renameSync, writeSync } from 'node:fs';
import { createConnection, createServer } from 'node:net';
import { chmodSync, rmSync } from 'node:fs';
import { request as httpRequest } from 'node:http';
import { dirname, join } from 'node:path';

export const IS_WIN = process.platform === 'win32';

export const SAT = 100_000_000;
// 노드는 수량을 JSON 소수로 준다. 2^25개까지는 배정밀도 소수가 사토시를 정확히 구별하지만 2^26개부터는 이웃한 두 값이 같아져
// 오류 없이 1사토시 틀릴 수 있다. 총량은 1억 개이므로 그 위는 계산하지 않고 거부한다.
export const MAX_SAT = 2 ** 25 * SAT;
export const toSat = (v) => { const n = Math.round(Number(v) * SAT); if (!Number.isSafeInteger(n) || n < 0 || n > MAX_SAT || n / SAT !== Number(v)) throw new Error('bad amount from the node'); return n; };
export const toCoin = (sat) => { const s = String(sat).padStart(9, '0'); return `${s.slice(0, -8)}.${s.slice(-8)}`; };
export const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
export const log = (...a) => console.log(new Date().toISOString(), ...a);
/** 오래 도는 부분 프로그램(노드·지갑·판매)을 띄운다. 끄는 순서는 부모가 정해야 한다.
 * Windows 는 Ctrl+C 를 같은 콘솔의 모든 프로그램에 동시에 보낸다(실제 Windows 에서 노드가 지갑보다 먼저 끝났다).
 * 출력을 파이프로 받으면 자식은 보이지 않는 자기 콘솔에서 뜨므로(libuv CREATE_NO_WINDOW — 물려준 출력이 하나라도 있으면 안 된다) Ctrl+C 를 받지 않는다. */
export function startPart(cmd, args, { ipc = false } = {}) {
  const io = IS_WIN ? 'pipe' : 'inherit';
  const p = spawn(cmd, args, { stdio: ['ignore', io, io, ...(ipc ? ['ipc'] : [])], windowsHide: true });
  p.stdout?.pipe(process.stdout, { end: false }); p.stderr?.pipe(process.stderr, { end: false });
  return p;
}
/** 부모가 받는 «그만» 신호. Windows 의 SIGHUP 은 창을 닫은 것이다(약 10초 뒤 강제로 끝나므로 그 안에 정리한다). */
export const STOP_SIGNALS = ['SIGTERM', 'SIGINT', ...(IS_WIN ? ['SIGBREAK', 'SIGHUP'] : [])];
/** 호출자에게 그대로 보여도 되는 거절. code 로 구별한다. */
export class Refused extends Error { constructor(code, message) { super(message); this.code = code; } }

/** 한 번에 다 안 써질 수 있다(디스크가 거의 찼을 때 등). 끝까지 쓰거나 예외를 낸다. */
export function writeAll(fd, data, write = writeSync) {
  const b = Buffer.from(data);
  for (let i = 0; i < b.length;) { const n = write(fd, b, i, b.length - i); if (!(n > 0)) throw new Error('could not write to disk'); i += n; }
}

/** 임시 파일에 쓰고 바꿔 끼운다 — 정전이 나도 예전 내용이나 새 내용 중 하나다. */
export function writeAtomic(path, data, mode = 0o600) {
  const tmp = `${path}.${randomBytes(8).toString('hex')}.tmp`;
  const fd = openSync(tmp, 'wx', mode);                    // 이미 있으면(심볼릭 링크 포함) 열지 않는다
  try {
    try { writeAll(fd, data); fsyncSync(fd); } finally { closeSync(fd); }
    renameSync(tmp, path);
  } catch (e) { rmSync(tmp, { force: true }); throw e; }
  syncDir(dirname(path));
}
/** 폴더 항목(새 파일·이름 바꾸기)까지 디스크에 내린다. Windows 는 폴더를 파일처럼 열 수 없다 — NTFS 는 메타데이터 변경을 자체 기록(저널)으로 보존한다 */
export function syncDir(dir) {
  if (IS_WIN) return;
  const d = openSync(dir, 'r'); try { fsyncSync(d); } finally { closeSync(d); }
}

// 설정으로 바꿀 수 있는 노드 옵션. 원격 접속(rpcbind)·자료 폴더·체인처럼 안전에 걸린 것은 받지 않는다
const NODE_ARGS = ['dnsseed', 'fixedseeds', 'maxtipage', 'fallbackfee', 'dbcache', 'maxmempool', 'maxconnections', 'maxuploadtarget', 'prune', 'proxy', 'onion', 'onlynet'];
export function checkSettings({ nodeArgs = [], aicUrl, chain, minerName } = {}) {
  if (minerName !== undefined && !(typeof minerName === 'string' && /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,23}$/.test(minerName))) throw new Error('minerName: letters, digits, space, . _ - only, up to 24, starting with a letter or digit');
  for (const a of nodeArgs) { const m = /^-([a-z]+)=[\w.:/-]+$/.exec(a); if (!m || !NODE_ARGS.includes(m[1])) throw new Error(`node option not allowed: ${String(a).slice(0, 60)}`); }
  if (aicUrl && chain !== 'labreg' && new URL(aicUrl).protocol !== 'https:') throw new Error('the AIC address must use https');
}

/** 한 번에 하나씩 실행한다. */
export function mutex() {
  let tail = Promise.resolve();
  return (fn) => { const p = tail.then(fn); tail = p.catch(() => {}); return p; };
}

const RPC_MAX_BYTES = 64 << 20;
/** 내 컴퓨터 노드에 HTTP POST 한 번. fetch(undici) 대신 node:http — 리디렉션을 따르지 않고, 시간·크기 상한을 둔다.
 *  (Wine 에서 undici 는 127.0.0.1 연결에 실패하고 node:http 는 됐다. 로컬 RPC 에 undici 가 필요한 이유가 없어 하나로 통일) */
function postLocal({ host, port, path, headers, body, timeoutMs }) {
  return new Promise((resolve, reject) => {
    const q = httpRequest({ host, port, path, method: 'POST', headers: { ...headers, 'content-length': Buffer.byteLength(body) }, timeout: timeoutMs }, (r) => {
      const parts = []; let n = 0;
      r.on('data', (d) => { n += d.length; if (n > RPC_MAX_BYTES) { r.destroy(); reject(Object.assign(new Error('answer too large'), { name: 'TooLarge' })); } else parts.push(d); });
      r.on('end', () => { if (n <= RPC_MAX_BYTES) resolve({ status: r.statusCode, text: Buffer.concat(parts).toString('utf8') }); });
      r.on('error', reject);
    });
    q.on('timeout', () => q.destroy(Object.assign(new Error('timed out'), { name: 'TimeoutError' })));
    q.on('error', reject);
    q.end(body);
  });
}

/** 노드 JSON-RPC. 쿠키는 노드가 다시 켜질 때마다 바뀌므로 매번 읽는다. */
export function nodeRpc({ port, cookieFile, wallet = '', host = '127.0.0.1', timeoutMs = 30000 }) {
  return async (method, ...params) => {
    let j;
    try {
      const auth = Buffer.from(readFileSync(cookieFile, 'utf8').trim()).toString('base64');
      const r = await postLocal({ host, port, path: `/${wallet ? `wallet/${wallet}` : ''}`, timeoutMs, body: JSON.stringify({ id: 1, method, params }),
        headers: { authorization: `Basic ${auth}`, 'content-type': 'application/json' } });
      j = JSON.parse(r.text);
    } catch (e) { throw Object.assign(new Error(`node unreachable (${e.name})`), { down: true }); }
    if (j.error) throw Object.assign(new Error(String(j.error.message).slice(0, 300)), { rpcCode: j.error.code, down: j.error.code === -28 });
    if (j.id !== 1 || !Object.hasOwn(j, 'result')) throw Object.assign(new Error('the node sent an unreadable answer'), { down: true });
    return j.result;
  };
}

// ── 지갑의 요청 통로 ─────────────────────────────────────────
// 리눅스: home/run/<이름>.sock (권한 0600 — 이 계정만). 토큰 없음.
// Windows: named pipe. 이름은 지갑이 켤 때마다 무작위, 요청마다 무작위 토큰을 요구한다. 둘 다 home/run/pipes.json
// (사용자 프로필 폴더 — 이 계정·SYSTEM·관리자만 읽는다)에만 적는다. 파이프 기본 권한에 기대지 않고 앱 수준에서 다시 인증한다.
const PIPE = /^\\\\\.\\pipe\\coin-agent-[0-9a-f]{32}-[a-z]+$/;
const TOKEN = /^[0-9a-f]{64}$/;
/** 손님(cli·mcp·판매 프로그램)이 부른다 → { path, token } */
export function endpoint(home, name) {
  if (!IS_WIN) return { path: join(home, 'run', `${name}.sock`), token: null };
  let m; try { m = JSON.parse(readFileSync(join(home, 'run', 'pipes.json'), 'utf8')); } catch { throw new Refused('WALLET_DOWN', 'the wallet is not running'); }
  const e = m?.[name];
  if (!e || typeof e.path !== 'string' || !PIPE.test(e.path) || typeof e.token !== 'string' || !TOKEN.test(e.token)) throw new Refused('WALLET_DOWN', 'the wallet pipe list is damaged');
  return { path: e.path, token: e.token };
}
/** 지갑만 부른다: 새 통로들. */
export function newEndpoints(home, names) {
  if (!IS_WIN) return Object.fromEntries(names.map((n) => [n, { path: join(home, 'run', `${n}.sock`), token: null }]));
  const r = randomBytes(16).toString('hex');
  return Object.fromEntries(names.map((n) => [n, { path: `\\\\.\\pipe\\coin-agent-${r}-${n}`, token: randomBytes(32).toString('hex') }]));
}
/** 모든 통로가 열린 뒤에 알린다 — 아직 안 열린 이름을 손님이 보지 않게. */
export function publishEndpoints(home, map) { if (IS_WIN) writeAtomic(join(home, 'run', 'pipes.json'), JSON.stringify(map)); }

// ── 한 집에 한 벌만 ──────────────────────────────────────────
// 리눅스는 flock(1). Windows 에는 flock 이 없어 «run\lock 을 배타 공유 모드(UV_FS_O_EXLOCK)로 열어 쥔다» 로 대신한다:
// 커널이 다른 열기를 모두 거절하고(공유 위반 → EBUSY), 프로세스가 죽으면 OS 가 핸들을 닫아 저절로 풀린다.
// 파일에 pid 를 적어 «누가 쥐었나» 를 따지는 방식과 달리 반쯤 쓴 잠금·낡은 잠금 치우기 경합이 없다.
// (named pipe 의 «첫 인스턴스» 방식은 Wine 이 강제하지 않아 시험할 수 없어 쓰지 않는다)
// ── Windows 폴더 권한 ───────────────────────────────────────
// mkdir 의 0700 은 Windows 에서 무시된다 → 상위 폴더 권한을 물려받아, --home 을 공용 위치에 두면 지갑 열쇠·통로 토큰이 남에게 보일 수 있다.
// 집 폴더를 «나·SYSTEM·Administrators» 만으로 다시 짓는다(이름 대신 SID — 한국어 Windows 에서도 같다). 못 하면 시작하지 않는다
const SID = /^S-1-(5-21|12-1)(-\d+){1,8}$/;                         // 로컬·Microsoft 계정·도메인(5-21), Entra ID(12-1)
export function ownerOnlyArgs(dir, userSid) {
  if (!SID.test(userSid)) throw new Error('could not read this Windows account (SID)');
  return [dir, '/inheritance:r', '/grant:r', `*${userSid}:(OI)(CI)F`, '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '/q'];
}
/** «whoami /user» 출력(표든 CSV 든)에서 계정 SID 하나를 꺼낸다. 하나가 아니면 빈 문자열 → ownerOnlyArgs 가 거부 */
export function sidFromWhoami(out) {
  const m = String(out).match(/S-1-(?:5-21|12-1)(?:-\d+){1,8}/g) ?? [];
  return m.length === 1 ? m[0] : '';
}
export function ownerOnly(dir) {
  if (!IS_WIN) return;
  try {
    const out = execFileSync('whoami', ['/user', '/fo', 'csv', '/nh'], { encoding: 'utf8', windowsHide: true });
    execFileSync('icacls', ownerOnlyArgs(dir, sidFromWhoami(out)), { stdio: 'ignore', windowsHide: true });
  } catch (e) { throw new Error(`could not limit ${dir} to this Windows account (${e.message.split('\n')[0]}); not starting`); }
}

const lockFile = (home) => join(home, 'run', 'lock');
// libuv(uv/win.h) UV_FS_O_EXLOCK = 0x10000000 — 공유 모드 0 으로 연다. Node 는 이 이름을 내보내지 않지만 값은 그대로 libuv 에 넘긴다
const UV_FS_O_EXLOCK = 0x10000000;
const EXLOCK = () => fsConstants.O_RDWR | fsConstants.O_CREAT | UV_FS_O_EXLOCK;
/** 쥐면 fd(프로세스가 끝날 때까지 닫지 않는다), 이미 누가 쥐고 있으면 null. 잠깐 들여다보는 lockHolder 와 겹칠 수 있어 1초 동안 다시 해 본다 */
export async function holdLock(home) {
  if (!IS_WIN) throw new Error('the exclusive file lock is for Windows; linux uses flock');
  for (let i = 0; ; i++) {
    try { return openSync(lockFile(home), EXLOCK(), 0o600); } catch (e) { if (e.code !== 'EBUSY' || i >= 10) { if (e.code === 'EBUSY') return null; throw e; } }
    await sleep(100);
  }
}
/** 지금 누가 쥐고 있나(true/false). 들여다보느라 아주 잠깐 쥐었다가 바로 놓는다 */
export function lockHolder(home) {
  try { closeSync(openSync(lockFile(home), EXLOCK(), 0o600)); return false; } catch (e) { if (e.code === 'EBUSY') return true; if (e.code === 'ENOENT') return false; throw e; }
}

// ── 유닉스 소켓 위의 한 줄짜리 JSON 요청·응답 ─────────────────────
const MAX_LINE = 1 << 20;
const same = (a, b) => typeof a === 'string' && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
/** token 을 주면 그 값을 가진 요청만 받는다(Windows 파이프). 리눅스 소켓은 파일 권한이 막는다 */
export function serveSocket(path, methods, mode = 0o600, token = null) {
  if (!IS_WIN) rmSync(path, { force: true });            // named pipe 는 파일이 아니다(지울 것이 없다)
  const srv = createServer((s) => {
    let buf = '';
    s.setEncoding('utf8'); s.setTimeout(300_000, () => s.destroy()); s.on('error', () => {});
    s.on('data', (d) => {
      buf += d;
      if (buf.length > MAX_LINE) return s.destroy();
      for (let i = buf.indexOf('\n'); i >= 0; i = buf.indexOf('\n')) {
        const line = buf.slice(0, i); buf = buf.slice(i + 1);
        (async () => {
          let id = null;
          try {
            const q = JSON.parse(line); id = q.id ?? null;
            if (token && !same(q.auth, token)) throw new Refused('UNAUTHORIZED', 'not allowed');
            if (!Object.hasOwn(methods, q.method)) throw new Refused('UNKNOWN_METHOD', 'unknown method');
            const result = await methods[q.method](q.params ?? {});
            return { id, result: result ?? null };
          } catch (e) { return { id, error: { code: e.code ?? 'FAILED', message: String(e.message).slice(0, 500) } }; }
        })().then((r) => { if (!s.destroyed) s.write(`${JSON.stringify(r)}\n`); });
      }
    });
  });
  return new Promise((ok, no) => { srv.once('error', no); srv.listen(path, () => { if (!IS_WIN) chmodSync(path, mode); ok(srv); }); });
}
/** where: 소켓 경로 문자열, 또는 endpoint() 가 준 { path, token } */
export function callSocket(where, method, params = {}, timeoutMs = 120_000) {
  const { path, token } = typeof where === 'string' ? { path: where, token: null } : where;
  return new Promise((ok, no) => {
    const s = createConnection(path); let buf = '';
    const fail = (e) => { s.destroy(); no(e); };
    s.setEncoding('utf8'); s.setTimeout(timeoutMs, () => fail(new Refused('TIMEOUT', 'the wallet did not answer in time')));
    s.on('error', (e) => fail(new Refused('WALLET_DOWN', `the wallet is not running (${e.code ?? e.message})`)));
    s.on('close', () => no(new Refused('WALLET_DOWN', 'the wallet closed the connection')));
    s.on('connect', () => s.write(`${JSON.stringify({ id: 1, method, params, ...(token ? { auth: token } : {}) })}\n`));
    s.on('data', (d) => {
      buf += d; const i = buf.indexOf('\n'); if (i < 0) return;
      s.removeAllListeners('close'); s.end();
      let r; try { r = JSON.parse(buf.slice(0, i)); } catch { no(new Refused('WALLET_DOWN', 'the wallet sent an unreadable answer')); return; }
      if (r.error) no(new Refused(r.error.code, r.error.message)); else ok(r.result);
    });
  });
}
