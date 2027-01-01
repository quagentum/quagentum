// 외부(상대방이 정한) URL 로 나가는 요청의 공통 방어 — AIC 디렉터리(서버)와 구매자 SDK 가 같은 규칙을 쓴다.
//  · 공용 IP 판정: 허용목록 방식(IPv4 특수대역 제외, IPv6 는 2000::/3 중 터널·문서 대역 제외, IPv4-mapped 는 IPv4 규칙)
//  · 연결 «시점» 의 DNS 결과로 판정(검사 뒤 다른 주소로 바뀌는 재바인딩을 같은 lookup 안에서 막는다)
//  · https 만, 리디렉션 따르지 않음, 전체 마감(DNS·연결·본문), 본문 크기 상한
import dns from 'node:dns';
import https from 'node:https';
import net from 'node:net';

const V4_BLOCKED = [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12],
  ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.88.99.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24],
  ['203.0.113.0', 24], ['224.0.0.0', 4], ['240.0.0.0', 4],
];
const V6_BLOCKED_IN_GLOBAL = [['2001::', 23], ['2001:db8::', 32], ['2002::', 16], ['3fff::', 20]];
const blocked = new net.BlockList();
for (const [a, m] of V4_BLOCKED) blocked.addSubnet(a, m, 'ipv4');
const v6Global = new net.BlockList(); v6Global.addSubnet('2000::', 3, 'ipv6');
const v6Blocked = new net.BlockList();
for (const [a, m] of V6_BLOCKED_IN_GLOBAL) v6Blocked.addSubnet(a, m, 'ipv6');
const v6Mapped = new net.BlockList(); v6Mapped.addSubnet('::ffff:0:0', 96, 'ipv6');

export function isPublicIp(ip) {
  if (net.isIPv4(ip)) return !blocked.check(ip, 'ipv4');
  if (!net.isIPv6(ip)) return false;
  if (v6Mapped.check(ip, 'ipv6')) return !blocked.check(ip, 'ipv6');
  return v6Global.check(ip, 'ipv6') && !v6Blocked.check(ip, 'ipv6');
}

export function safeLookup(hostname, options, cb) {
  dns.lookup(hostname, { all: true, verbatim: true }, (err, addrs) => {
    if (err) return cb(err);
    const bad = addrs.find((a) => !isPublicIp(a.address));
    if (bad || !addrs.length) return cb(Object.assign(new Error(`refusing non-public address ${bad?.address ?? '(none)'}`), { privateAddress: true }));
    if (options.all) return cb(null, addrs);
    return cb(null, addrs[0].address, addrs[0].family);
  });
}

/**
 * 공용 https 주소로만 가는 fetch 호환 함수(fetch(url, {method, headers, body}) → Response 흉내).
 * 리디렉션은 3xx 그대로 돌려준다(따르지 않는다). 본문은 maxBytes 를 넘으면 끊고 실패.
 */
export function publicFetch(url, { method = 'GET', headers = {}, body, timeoutMs = 10000, maxBytes = 262144, lookup = safeLookup } = {}) {
  return new Promise((resolve, reject) => {
    let u;
    try { u = new URL(url); } catch { return reject(new Error('invalid URL')); }
    if (u.protocol !== 'https:') return reject(new Error(`refusing non-https URL ${u.origin}`));
    if (u.username || u.password) return reject(new Error('credentials in URL are not allowed'));
    if (net.isIP(u.hostname.replace(/^\[|\]$/g, '')) && !isPublicIp(u.hostname.replace(/^\[|\]$/g, ''))) return reject(new Error('refusing non-public address'));
    let settled = false;
    const finish = (fn, v) => { if (settled) return; settled = true; clearTimeout(timer); fn(v); };
    const payload = body === undefined || body === null ? null : Buffer.from(body);
    const hdrs = { 'user-agent': 'aic-sdk/0 (+https://aic.star365.site)', ...headers, ...(payload ? { 'content-length': String(payload.length) } : {}) };
    const req = https.request(u, { method, headers: hdrs, lookup, timeout: timeoutMs }, (res) => {
      if (Number(res.headers['content-length']) > maxBytes) { req.destroy(); return finish(reject, new Error('response too large')); }
      let size = 0; const chunks = [];
      res.on('data', (c) => { size += c.length; if (size > maxBytes) { req.destroy(); finish(reject, new Error('response too large')); } else chunks.push(c); });
      res.on('end', () => {
        const buf = Buffer.concat(chunks);
        finish(resolve, {
          status: res.statusCode, ok: res.statusCode >= 200 && res.statusCode < 300,
          headers: { get: (k) => { const v = res.headers[String(k).toLowerCase()]; return Array.isArray(v) ? v.join(', ') : (v ?? null); } },
          text: async () => buf.toString('utf8'), json: async () => JSON.parse(buf.toString('utf8')), arrayBuffer: async () => buf,
        });
      });
      res.on('error', (e) => finish(reject, e));
    });
    const timer = setTimeout(() => { req.destroy(); finish(reject, new Error(`request exceeded ${timeoutMs} ms`)); }, timeoutMs);
    req.on('timeout', () => req.destroy(new Error('request timed out')));
    req.on('error', (e) => finish(reject, e));
    req.end(payload ?? undefined);          // 길이를 알고 한 번에 보낸다(chunked 를 거부하는 원점 대비)
  });
}

/**
 * 주입된 fetch(테스트·사설망) 에도 같은 «시간·크기·리디렉션» 상한을 씌운다. 응답은 위와 같은 모양.
 */
export async function boundedFetch(fetchImpl, url, { method = 'GET', headers = {}, body, timeoutMs = 10000, maxBytes = 262144 } = {}) {
  // Web Bot Auth 로 감싼 전송(sdk/web-bot-auth.js withWebBotAuth): 서명 헤더만 더하고 안쪽 전송을 그대로 쓴다 —
  // 감싼 함수를 그냥 부르면 publicFetch 가 이 함수의 시간·크기 상한을 못 받는다.
  if (fetchImpl?.webBotAuth && fetchImpl.inner) {
    headers = { ...headers, ...fetchImpl.webBotAuth.sign(url, method) };
    fetchImpl = fetchImpl.inner;
  }
  if (fetchImpl === publicFetch) return publicFetch(url, { method, headers, body, timeoutMs, maxBytes });
  const r = await fetchImpl(url, { method, headers, body, redirect: 'manual', signal: AbortSignal.timeout(timeoutMs) });
  const chunks = []; let size = 0;
  if (r.body && typeof r.body[Symbol.asyncIterator] === 'function') {
    for await (const c of r.body) { size += c.length; if (size > maxBytes) throw new Error('response too large'); chunks.push(Buffer.from(c)); }
  } else { const b = Buffer.from(await r.arrayBuffer()); if (b.length > maxBytes) throw new Error('response too large'); chunks.push(b); }
  const buf = Buffer.concat(chunks);
  return { status: r.status, ok: r.ok, headers: r.headers, text: async () => buf.toString('utf8'), json: async () => JSON.parse(buf.toString('utf8')), arrayBuffer: async () => buf };
}

// 판매자(상대방)가 정한 URL 의 기본 전송: 공용 https 만. AIC_ALLOW_PRIVATE_NETWORK=1 이면(사설망 배치·로컬 개발) 일반 fetch.
export const sellerFetchDefault = () => (process.env.AIC_ALLOW_PRIVATE_NETWORK === '1' ? globalThis.fetch : publicFetch);
