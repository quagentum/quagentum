// 휴대폰 ↔ 에이전트 봉투. 브라우저와 Node(22+)가 «같은 파일» 을 쓴다 — 관리 화면은 이 파일에서 export 만 지워 그대로 싣는다.
// AIC 는 봉투를 맡아 두기만 하고 열쇠가 없다. 열쇠는 32바이트 비밀 하나에서 이름표별로 나온다(HKDF-SHA256).
//  · 우편함 번호·출입 토큰: AIC 에 알려 주는 값(토큰은 지문만 저장된다)
//  · up(휴대폰→에이전트)·down(에이전트→휴대폰): AES-256-GCM, 방향과 우편함 번호를 AAD 로 묶는다 — 옮겨 놓으면 열리지 않는다
// 이 파일에는 import 를 두지 않는다(화면에 그대로 싣기 위해). 전역 crypto·TextEncoder·btoa 만 쓴다.

const PHONE_TE = new TextEncoder();
const PHONE_TD = new TextDecoder();
const PHONE_PAD = 512;

export const phoneB64u = (bytes) => { let s = ''; for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b); return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); };
export const phoneUnb64u = (s) => {
  if (typeof s !== 'string' || !/^[A-Za-z0-9_-]*$/.test(s)) throw new Error('not base64url');
  const bin = atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
};
export const phoneHex = (bytes) => Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('');
export const phoneRandom = (n = 32) => crypto.getRandomValues(new Uint8Array(n));

async function phoneDeriveBits(secret, label, bits = 256) {
  const base = await crypto.subtle.importKey('raw', secret, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: PHONE_TE.encode('aic-coin-phone/1'), info: PHONE_TE.encode(label) }, base, bits));
}
async function phoneAesKey(secret, label) {
  const raw = await phoneDeriveBits(secret, label);
  return crypto.subtle.importKey('raw', raw, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);       // 꺼낼 수 없는 열쇠
}

/**
 * 비밀 하나(32바이트)에서 우편함 하나를 만든다. kind: 'pair'(QR 의 일회용 비밀) | 'phone'(휴대폰 열쇠 K).
 * 돌려주는 열쇠는 꺼낼 수 없다. 휴대폰은 이 객체만 저장하고 비밀은 버린다.
 */
export async function phoneChannel(secret, kind = 'phone') {
  if (!(secret instanceof Uint8Array) || secret.length !== 32) throw new Error('the secret must be 32 bytes');
  const id = phoneHex(await phoneDeriveBits(secret, `${kind}/mailbox`));
  const token = phoneHex(await phoneDeriveBits(secret, `${kind}/token`));
  return { kind, id, token, up: await phoneAesKey(secret, `${kind}/up`), down: await phoneAesKey(secret, `${kind}/down`) };
}
/** AIC 가 저장하는 토큰 지문. 서버도 같은 계산을 한다(sha256 hex). */
export async function phoneTokenHash(token) { return phoneHex(await crypto.subtle.digest('SHA-256', PHONE_TE.encode(token))); }
/** 등록 확인 숫자 6자리: 휴대폰 열쇠와 QR 비밀을 함께 넣은 지문. 엿본 사람이 끼어들면 두 화면의 숫자가 다르다. */
export async function phoneCheckCode(k, pairSecret) {
  const d = new Uint8Array(await crypto.subtle.digest('SHA-256', new Uint8Array([...PHONE_TE.encode('aic-coin-phone/check/1'), ...k, ...pairSecret])));
  return String(((d[0] << 24) >>> 0) + (d[1] << 16) + (d[2] << 8) + d[3]).slice(-6).padStart(6, '0');
}

/** dir: 'up' | 'down'. 내용은 512바이트 단위로 채운다(길이로 무엇을 했는지 덜 드러나게). */
export async function phoneSeal(ch, dir, obj) {
  if (dir !== 'up' && dir !== 'down') throw new Error('bad direction');
  const text = PHONE_TE.encode(JSON.stringify(obj));
  const size = Math.ceil((text.length + 4) / PHONE_PAD) * PHONE_PAD;
  const plain = new Uint8Array(size); new DataView(plain.buffer).setUint32(0, text.length); plain.set(text, 4);
  const iv = phoneRandom(12);
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: PHONE_TE.encode(`aic-coin-phone/1|${dir}|${ch.id}`) }, ch[dir], plain);
  return `${phoneB64u(iv)}.${phoneB64u(ct)}`;
}
/** 열리지 않으면(위조·다른 우편함·반대 방향·손상) 예외. */
export async function phoneOpen(ch, dir, sealed) {
  if (dir !== 'up' && dir !== 'down') throw new Error('bad direction');
  const parts = String(sealed).split('.');
  if (parts.length !== 2 || sealed.length > 200_000) throw new Error('not a sealed message');
  const iv = phoneUnb64u(parts[0]); if (iv.length !== 12) throw new Error('not a sealed message');
  let plain;
  try { plain = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv, additionalData: PHONE_TE.encode(`aic-coin-phone/1|${dir}|${ch.id}`) }, ch[dir], phoneUnb64u(parts[1]))); } catch { throw new Error('the message did not open: it was not sealed with this key'); }
  const n = new DataView(plain.buffer).getUint32(0);
  if (n > plain.length - 4) throw new Error('not a sealed message');
  return JSON.parse(PHONE_TD.decode(plain.subarray(4, 4 + n)));
}
