// 거래 콘텐츠 원칙(AIC-PROTOCOL §1.1): 식별할 수 있는 인간의 정보는 거래에서 «삭제» 한다.
// 이 파일이 규칙의 단일 출처다 — 서버(납품 관문·조건·memo)와 판매자 키트(원천에서 지우기)가 같은 규칙을 쓴다.
//
// 결정적 규칙만 쓴다(LLM 없음). 규칙마다 확신도가 있다:
//   high  — 오탐이 거의 없다(이메일·형식이 맞는 전화·Luhn+카드사 접두 카드·하이픈 주민번호·이름이 분명한 키). 켜자마자 막는다.
//   fuzzy — 오탐이 있을 수 있다(주소 패턴·좌표·공인 IP·모호한 키 age/address/sex·맥락 있는 생년월일·붙여 쓴 13자리). 먼저 «측정» 하고 오탐 0 을 확인한 뒤 막는다.
// ⚠️ 한계(숨기지 않는다): 문장 속 «사람 이름» 은 규칙으로 완벽히 못 잡는다. 이름은 키 이름·판매자 선언·감사로 보완한다.
//
// 오탐을 피하는 규칙: ① URL 쿼리의 시각(since=YYYY-MM-DDT…)을 생년월일로 보면 안 된다(맥락어가 있을 때만)
//   ② 루프백/사설 IP(127.0.0.1, 10.x, 192.168.x)는 사람의 식별자가 아니다 ③ 64자리 hex 해시 속 숫자열을 전화/카드로 보면 안 된다(경계 검사).

const NO_ALNUM_BEFORE = '(?<![0-9A-Za-z])';
const NO_ALNUM_AFTER = '(?![0-9A-Za-z])';

const luhn = (digits) => {
  let n = 0;
  for (let i = 0; i < digits.length; i++) {
    let v = digits.charCodeAt(digits.length - 1 - i) - 48;
    if (i % 2) { v *= 2; if (v > 9) v -= 9; }
    n += v;
  }
  return n % 10 === 0;
};
const CARD_PREFIX = /^(4|5[1-5]|2(2[2-9][1-9]|[3-6]\d\d|7[01]\d|720)|3[47]|35|62|65|6011|9)/;   // Visa·MC·Amex·JCB·UnionPay·Discover·국내 BC(9)

const validDate = (y, m, d) => {
  if (m < 1 || m > 12 || d < 1) return false;
  return d <= [31, (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0)) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
};

function isPublicIPv4(s) {
  const p = s.split('.').map(Number);
  if (p.length !== 4 || p.some((x) => !Number.isInteger(x) || x < 0 || x > 255)) return false;
  const [a, b] = p;
  if (a === 0 || a === 10 || a === 127 || a >= 224) return false;                 // 0/8 · 사설 · 루프백 · 멀티캐스트/예약
  if (a === 169 && b === 254) return false;                                      // 링크 로컬
  if (a === 172 && b >= 16 && b <= 31) return false;
  if (a === 192 && b === 168) return false;
  if (a === 100 && b >= 64 && b <= 127) return false;                            // CGNAT
  if ((a === 192 && b === 0) || (a === 198 && (b === 18 || b === 19 || b === 51)) || (a === 203 && b === 0)) return false;   // 문서용
  return true;
}

// type, confidence, find(text) → [{index, length}]
const rules = [
  ['email', 'high', (t) => findEmails(t)],
  ['phone', 'high', (t) => [
    ...matches(t, new RegExp(`${NO_ALNUM_BEFORE}01[016789][-. ]?\\d{3,4}[-. ]?\\d{4}${NO_ALNUM_AFTER}`, 'g')),                          // 국내 휴대폰
    ...matches(t, new RegExp(`${NO_ALNUM_BEFORE}0(?:2|[3-6][1-5])[-. )]\\s?\\d{3,4}[-. ]\\d{4}${NO_ALNUM_AFTER}`, 'g')),                // 국내 유선(구분자 필수)
    ...matches(t, /(?<![0-9A-Za-z])\+\d{1,3}[-. ]?\(?\d{1,4}\)?(?:[-. ]?\d{2,4}){2,4}(?![0-9A-Za-z])/g).filter((m) => m.text.replace(/\D/g, '').length >= 8 && m.text.replace(/\D/g, '').length <= 15),   // 국제(+ 필수)
  ]],
  ['card', 'high', (t) => matches(t, new RegExp(`${NO_ALNUM_BEFORE}(?:\\d[ -]?){12,18}\\d${NO_ALNUM_AFTER}`, 'g')).filter((m) => {
    const d = m.text.replace(/\D/g, '');
    return d.length >= 13 && d.length <= 19 && CARD_PREFIX.test(d) && luhn(d);
  })],
  ['rrn', 'high', (t) => matches(t, new RegExp(`${NO_ALNUM_BEFORE}(\\d{2})(\\d{2})(\\d{2})-([1-8])\\d{6}${NO_ALNUM_AFTER}`, 'g')).filter((m) => validYYMMDD(m.text.slice(0, 6)))],   // 하이픈 형식
  ['rrn', 'fuzzy', (t) => matches(t, new RegExp(`${NO_ALNUM_BEFORE}\\d{6}[1-8]\\d{6}${NO_ALNUM_AFTER}`, 'g')).filter((m) => validYYMMDD(m.text.slice(0, 6)))],            // 붙여 쓴 13자리(ID 와 구분 어려움)
  ['birth', 'fuzzy', (t) => matches(t, /(?:생년월일|생일|birth(?:day|\s?date)?|dob|date of birth)\W{0,6}((?:19|20)\d{2}[-./년 ]\s?\d{1,2}[-./월 ]\s?\d{1,2})/gi)],
  ['address_ko', 'fuzzy', (t) => matches(t, /(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)[가-힣]{0,6}\s?[가-힣]{1,6}[시군구]\s?[가-힣0-9]{1,12}(?:로|길)\s?\d{1,4}(?:-\d{1,3})?/g)],
  ['coordinates', 'fuzzy', (t) => matches(t, /(?<![\d.])-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}(?![\d.])/g).filter((m) => !/^-?0\.\d+\s*,\s*-?0\.\d+$/.test(m.text))],   // 0.12,0.56 같은 비율 쌍은 좌표가 아니다
  ['ip', 'fuzzy', (t) => matches(t, /(?<![\d.vV])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])/g).filter((m) => isPublicIPv4(m.text))],
];

// 이메일은 정규식이 아니라 «@ 에서 양옆으로 한정된 길이만 확장» 한다 — [..]+@ 정규식은 'aaaa…' 20만 자에서 2차 시간(ReDoS)으로 느려진다.
const isLocal = (c) => (c >= 48 && c <= 57) || (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c === 46 || c === 95 || c === 37 || c === 43 || c === 45;
const isDomain = (c) => (c >= 48 && c <= 57) || (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c === 46 || c === 45;
function findEmails(t) {
  const out = [];
  for (let at = t.indexOf('@'); at !== -1; at = t.indexOf('@', at + 1)) {
    let s = at; while (s > 0 && at - s < 64 && isLocal(t.charCodeAt(s - 1))) s--;
    if (s === at) continue;
    let e = at + 1; while (e < t.length && e - at <= 255 && isDomain(t.charCodeAt(e))) e++;
    const dom = t.slice(at + 1, e).replace(/[.-]+$/, '');
    if (!/^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$/.test(dom)) continue;
    out.push({ index: s, length: at + 1 + dom.length - s, text: t.slice(s, at + 1 + dom.length) });
  }
  return out;
}

function validYYMMDD(s) {
  const yy = +s.slice(0, 2); const m = +s.slice(2, 4); const d = +s.slice(4, 6);
  return validDate(yy < 30 ? 2000 + yy : 1900 + yy, m, d);       // 윤년 판정용 세기 추정(주민번호는 성별 자리로 세기를 가리지만 날짜 유효성만 본다)
}
function matches(text, re) {
  const out = []; let m;
  re.lastIndex = 0;
  while ((m = re.exec(text)) !== null) { out.push({ index: m.index, length: m[0].length, text: m[0] }); if (m[0].length === 0) re.lastIndex++; }
  return out;
}

// 구조 데이터의 «키 이름» — 이름 없이도 사람을 서술하는 속성. 모호한 키(age=캐시 연령, address=블록체인 주소)는 fuzzy.
const KEYS_HIGH = new Set(['first_name', 'firstname', 'last_name', 'lastname', 'full_name', 'fullname', 'surname', 'given_name', 'family_name',
  'patient_name', 'customer_name', 'member_name', 'user_name', 'username', 'real_name', 'ssn', 'rrn', 'resident_registration_number',
  'birthday', 'birth_date', 'date_of_birth', 'dob', 'gender', 'phone', 'phone_number', 'mobile', 'mobile_number', 'email', 'email_address',
  'passport_number', 'national_id', 'home_address', 'street_address']);
const KEYS_FUZZY = new Set(['age', 'sex', 'address', 'birth', 'nationality', 'ethnicity', 'religion', 'marital_status', 'occupation']);
const normKey = (k) => String(k).replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().replace(/[\s-]+/g, '_');

export const MAX_SCAN_BYTES = 1_000_000;

/** 문자열 하나를 검사한다. 반환: [{type, confidence, index, length}] (값은 돌려주지 않는다 — 로그에 남기지 않도록) */
export function scanText(text) {
  if (typeof text !== 'string' || text.length === 0) return [];
  const t = text.length > MAX_SCAN_BYTES ? text.slice(0, MAX_SCAN_BYTES) : text;
  const out = [];
  for (const [type, confidence, find] of rules) for (const m of find(t)) out.push({ type, confidence, index: m.index, length: m.length });
  return out;
}

/**
 * JSON 값 전체를 검사한다(문자열 값 + 선택적으로 키 이름). 반환 [{type, confidence, path}] — 경로만, 값은 없다.
 * opts.keys=false 면 키 이름은 보지 않는다(JSON Schema 처럼 키가 «필드 정의» 인 조건 문서).
 */
export function scanValue(value, { keys = true, maxDepth = 12 } = {}) {
  const out = []; let budget = MAX_SCAN_BYTES;
  const walk = (v, path, depth) => {
    if (depth > maxDepth || budget <= 0) return;
    if (typeof v === 'string') { budget -= v.length; for (const f of scanText(v)) out.push({ type: f.type, confidence: f.confidence, path }); return; }
    if (Array.isArray(v)) { v.forEach((x, i) => walk(x, `${path}[${i}]`, depth + 1)); return; }
    if (v && typeof v === 'object') {
      for (const [k, x] of Object.entries(v)) {
        if (keys) {
          const nk = normKey(k);
          if (KEYS_HIGH.has(nk)) out.push({ type: 'person_attribute_key', confidence: 'high', path: `${path}.${k}` });
          else if (KEYS_FUZZY.has(nk)) out.push({ type: 'person_attribute_key', confidence: 'fuzzy', path: `${path}.${k}` });
        }
        walk(x, `${path}.${k}`, depth + 1);
      }
    }
  };
  walk(value, '$', 0);
  return out;
}

/** 확신도별 유형 요약: { high: ['email', …], fuzzy: [...] } (중복 제거) */
export function summarize(findings) {
  const s = { high: new Set(), fuzzy: new Set() };
  for (const f of findings) s[f.confidence].add(f.type);
  return { high: [...s.high].sort(), fuzzy: [...s.fuzzy].sort() };
}

/** 문자열에서 찾은 식별자를 «지운다»: `[redacted:유형]` 으로 치환(겹치면 먼저 시작한 것). opts.fuzzy=false 면 high 만. */
export function redactText(text, { fuzzy = true } = {}) {
  if (typeof text !== 'string') return text;
  const fs = scanText(text).filter((f) => fuzzy || f.confidence === 'high').sort((a, b) => a.index - b.index || b.length - a.length);
  let out = ''; let pos = 0;
  for (const f of fs) {
    if (f.index < pos) continue;
    out += text.slice(pos, f.index) + `[redacted:${f.type}]`; pos = f.index + f.length;
  }
  return out + text.slice(pos);
}

/**
 * JSON 값에서 지운다: 문자열은 치환, 사람 속성 키는 «속성째 삭제»(값이 있는 필드 자체가 개인 서술이다).
 * 반환 { value, removed: n } — 원본은 바꾸지 않는다.
 */
export function redactValue(value, { fuzzy = true, keys = true, maxDepth = 12 } = {}) {
  let removed = 0;
  const walk = (v, depth) => {
    if (depth > maxDepth) return v;
    if (typeof v === 'string') { const r = redactText(v, { fuzzy }); if (r !== v) removed++; return r; }
    if (Array.isArray(v)) return v.map((x) => walk(x, depth + 1));
    if (v && typeof v === 'object') {
      const o = {};
      for (const [k, x] of Object.entries(v)) {
        if (keys) { const nk = normKey(k); if (KEYS_HIGH.has(nk) || (fuzzy && KEYS_FUZZY.has(nk))) { removed++; continue; } }
        o[k] = walk(x, depth + 1);
      }
      return o;
    }
    return v;
  };
  return { value: walk(value, 0), removed };
}
