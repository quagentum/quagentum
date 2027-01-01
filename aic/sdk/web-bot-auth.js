// Web Bot Auth — 자동화 트래픽용 HTTP 메시지 서명(RFC 9421) 프로파일.
// 명세: draft-ietf-webbotauth-httpsig-protocol-01 (cloudflare/web-bot-auth 가 따르는 판, 옛 draft-meunier-* 의 후속).
//  · 요청 서명: tag="web-bot-auth", keyid = RFC 7638/8037 JWK 지문, created·expires 필수, "@authority" 와
//    "signature-agent";key="<label>" 를 덮는다. Signature-Agent 는 사전형(dictionary) 헤더 — sig1="https://…" (§5.2.1).
//    옛 문자열형(Signature-Agent: "https://…")은 «검증자가 받아줄 수 있는» 하위 호환일 뿐, 서명자는 사전형을 보내야 한다(MUST).
//  · 키 디렉터리: JWKS, media type application/http-message-signatures-directory+json, 응답 자체를 키마다 하나씩
//    서명(부록 B.1): ("@authority";req "content-digest"), created·expires·keyid, tag="http-message-signatures-directory".
// 의존성 없음(node: 내장만) — 공개 클라이언트 묶음(/client/aic-client.tar.gz)에 들어간다.
//
// 🔑 키 재사용 주의(§6.5 «Key Reuse Considered Harmful»): AIC 에이전트 키(원장 요청 서명·돈 경로)를 여기에 쓰지 말 것.
//    판매자에게 보내는 서명은 별도 키로 만든다(generateKeypair() 로 하나 더). aic-mcp 는 같은 키면 시작을 거부한다.
import { createHash, createPrivateKey, createPublicKey, randomBytes, sign as csign } from 'node:crypto';

export const WBA_TAG = 'web-bot-auth';
export const DIRECTORY_TAG = 'http-message-signatures-directory';
export const DIRECTORY_PATH = '/.well-known/http-message-signatures-directory';
export const DIRECTORY_MEDIA_TYPE = 'application/http-message-signatures-directory+json';

const b64u = (b) => Buffer.from(b).toString('base64url');
const PKCS8_ED25519_PREFIX = Buffer.from('302e020100300506032b657004220420', 'hex');

/** RFC 8037 부록 A.3 — Ed25519 JWK 지문(필수 멤버 crv·kty·x 를 사전순·공백 없이 SHA-256) */
export const ed25519Thumbprint = (x) => b64u(createHash('sha256').update(`{"crv":"Ed25519","kty":"OKP","x":"${x}"}`).digest());

/**
 * 서명 키 정규화. 받는 형태: KeyObject · PKCS#8 DER base64url(SDK generateKeypair 의 privateKey) · 32바이트 시드 hex(64자)
 * → { priv, x, kid, publicJwk }
 */
export function wbaKey(input) {
  let priv;
  if (input && typeof input === 'object' && input.type === 'private') priv = input;
  else if (input && typeof input === 'object' && input.priv) return wbaKey(input.priv);
  else if (typeof input === 'string' && /^[0-9a-f]{64}$/i.test(input.trim())) {
    priv = createPrivateKey({ key: Buffer.concat([PKCS8_ED25519_PREFIX, Buffer.from(input.trim(), 'hex')]), format: 'der', type: 'pkcs8' });
  } else if (typeof input === 'string' && /^[A-Za-z0-9_-]+$/.test(input.trim())) {
    priv = createPrivateKey({ key: Buffer.from(input.trim(), 'base64url'), format: 'der', type: 'pkcs8' });
  } else throw new Error('web bot auth key: expected an Ed25519 KeyObject, PKCS#8 base64url or a 64-hex seed');
  if (priv.asymmetricKeyType !== 'ed25519') throw new Error('web bot auth key must be Ed25519');
  const x = createPublicKey(priv).export({ format: 'jwk' }).x;
  const kid = ed25519Thumbprint(x);
  return { priv, x, kid, publicJwk: { kty: 'OKP', crv: 'Ed25519', kid, x, use: 'sig' } };
}

// RFC 8941 sf-string 로 넣을 수 있는 https 절대 URL 만(따옴표·역슬래시·제어문자 없음)
function checkAgentUrl(v) {
  let u; try { u = new URL(v); } catch { throw new Error('signatureAgent must be an absolute URL'); }
  if (u.protocol !== 'https:') throw new Error('signatureAgent must be https (draft §5.2.1)');
  if (u.username || u.password || u.hash) throw new Error('signatureAgent must not carry credentials or a fragment');
  if (!/^[\x21\x23-\x5b\x5d-\x7e]+$/.test(v)) throw new Error('signatureAgent contains characters that cannot go in a structured-field string');
  return v;
}
const LABEL_RE = /^[a-z][a-z0-9_.-]{0,31}$/;

/**
 * 나가는 요청 하나의 Web Bot Auth 헤더를 만든다(서명 대상 = 이 요청 하나 — 정적 서명 재사용 금지, §6.9).
 * 덮는 구성요소: "@authority" "@method" "@path" "signature-agent";key=<label>
 *   (@authority·signature-agent 는 필수, @method·@path 는 §5.2 의 «범위를 좁히려면 SHOULD» — 가로챈 서명을 다른 경로·메서드에 못 쓰게)
 * 파라미터: created, expires(기본 60초 뒤), keyid(JWK 지문), alg="ed25519", nonce, tag="web-bot-auth"
 * @returns { signature, 'signature-input', 'signature-agent' } (소문자 헤더 이름)
 */
export function signRequest({ url, method = 'GET', key, signatureAgent, label = 'sig1', created, expires, ttlSeconds = 60, nonce }) {
  const k = wbaKey(key);
  if (!LABEL_RE.test(label)) throw new Error('invalid signature label');
  const agent = checkAgentUrl(signatureAgent);
  const u = new URL(url);
  // 서명 입력에 그대로 들어가는 값은 여기서 형식을 강제한다— 따옴표·제어문자·구분자로 Signature-Input 을 오염시키지 못하게.
  if (u.protocol !== 'https:' || u.username || u.password) throw new Error('signRequest: url must be https without credentials');
  if (!/^[A-Z]{1,16}$/.test(String(method).toUpperCase()) || !/^[A-Za-z]+$/.test(String(method))) throw new Error('signRequest: method must be an HTTP token (letters)');
  if (nonce !== undefined && !/^[A-Za-z0-9+/_=-]{16,256}$/.test(String(nonce))) throw new Error('signRequest: nonce must be 16–256 base64/base64url characters');
  const c = created ?? Math.floor(Date.now() / 1000);
  const e = expires ?? c + ttlSeconds;
  if (!(Number.isInteger(c) && Number.isInteger(e) && e > c)) throw new Error('created/expires must be integers with expires > created');
  if (e - c > 86400) throw new Error('expires must be at most 24 hours after created (draft §5.2)');
  const n = nonce ?? randomBytes(32).toString('base64');
  const agentHeader = `${label}="${agent}"`;
  const comps = `("@authority" "@method" "@path" "signature-agent";key="${label}")`;
  const params = `${comps};created=${c};expires=${e};keyid="${k.kid}";alg="ed25519";nonce="${n}";tag="${WBA_TAG}"`;
  const base = [
    `"@authority": ${u.host.toLowerCase()}`,
    `"@method": ${String(method).toUpperCase()}`,
    `"@path": ${u.pathname || '/'}`,
    `"signature-agent";key="${label}": "${agent}"`,
    `"@signature-params": ${params}`,
  ].join('\n');
  const sig = csign(null, Buffer.from(base), k.priv).toString('base64');
  return { signature: `${label}=:${sig}:`, 'signature-input': `${label}=${params}`, 'signature-agent': agentHeader };
}

/**
 * fetch 호환 함수를 감싸 «나가는 요청마다» Web Bot Auth 서명을 붙인다. 기본은 꺼짐 — 호출자가 감쌀 때만 서명한다.
 *  opts: { key, signatureAgent, ttlSeconds? }
 * netguard.boundedFetch 는 .webBotAuth/.inner 를 알아보고 안쪽 전송(publicFetch 의 시간·크기 상한 포함)을 그대로 쓴다.
 */
export function withWebBotAuth(fetchImpl, { key, signatureAgent, ttlSeconds = 60 } = {}) {
  if (typeof fetchImpl !== 'function') throw new Error('fetchImpl required');
  const k = wbaKey(key); checkAgentUrl(signatureAgent);
  const inner = fetchImpl.inner ?? fetchImpl;           // 이중 감싸기 방지
  const webBotAuth = { kid: k.kid, signatureAgent, sign: (url, method = 'GET') => signRequest({ url: String(url), method, key: k, signatureAgent, ttlSeconds }) };
  const wrapped = (url, init = {}) => inner(url, { ...init, headers: { ...(init.headers ?? {}), ...webBotAuth.sign(url, init.method ?? 'GET') } });
  return Object.assign(wrapped, { inner, webBotAuth });
}

/** 감싼 전송이면 안쪽(서명 없는) 전송을 — 판매자가 아닌 곳(AIC 디렉터리 등)에 서명을 뿌리지 않게 */
export const unsigned = (fetchImpl) => fetchImpl?.inner ?? fetchImpl;

/** RFC 9530 Content-Digest(sha-256) */
export const contentDigest = (body) => `sha-256=:${createHash('sha256').update(body).digest('base64')}:`;

/**
 * 서명된 키 디렉터리 응답(부록 B.1). 키마다 서명 하나 — 각 키의 소유 증명이자, @authority 를 덮어 다른 출처로 재게시를 막는다.
 *  keys: wbaKey 로 읽을 수 있는 값들(서버는 service-key 의 { priv, kid, x }), publicJwks: 본문에 낼 JWK(없으면 키에서 만든다)
 *  authority: 디렉터리를 «우리가» 서비스하는 호스트. 요청의 Host 를 그대로 쓰지 말 것 — 남의 이름으로 묶인 증명을 찍어 주게 된다.
 * @returns { body: Buffer, headers: { 'content-type', 'content-digest', 'signature-input', 'signature' } }
 */
export function signedDirectory({ keys, publicJwks, authority, created, expires }) {
  if (!Array.isArray(keys) || !keys.length) throw new Error('at least one key');
  if (typeof authority !== 'string' || !/^[a-z0-9.-]+(:\d{1,5})?$/.test(authority)) throw new Error('authority must be a lowercase host[:port]');
  if (!(Number.isInteger(created) && Number.isInteger(expires) && expires > created)) throw new Error('created/expires must be integers with expires > created');
  const ks = keys.map(wbaKey);
  const body = Buffer.from(JSON.stringify({ keys: publicJwks ?? ks.map((k) => k.publicJwk) }));
  const digest = contentDigest(body);
  const inputs = []; const sigs = [];
  ks.forEach((k, i) => {
    const label = ks.length === 1 ? 'binding' : `binding${i}`;
    const params = `("@authority";req "content-digest");created=${created};expires=${expires};keyid="${k.kid}";tag="${DIRECTORY_TAG}"`;
    const base = `"@authority";req: ${authority}\n"content-digest": ${digest}\n"@signature-params": ${params}`;
    inputs.push(`${label}=${params}`);
    sigs.push(`${label}=:${csign(null, Buffer.from(base), k.priv).toString('base64')}:`);
  });
  return { body, headers: { 'content-type': DIRECTORY_MEDIA_TYPE, 'content-digest': digest, 'signature-input': inputs.join(', '), signature: sigs.join(', ') } };
}
