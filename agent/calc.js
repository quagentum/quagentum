// 에이전트가 파는 계산 4가지. 외부 자료 없이 끝나고, 같은 입력에는 항상 같은 바이트가 나온다.
// 연산 순서를 바꾸지 않는다 — 부동소수점은 순서가 바뀌면 끝자리가 달라지고, 그러면 다시 납품한 결과의 지문이 달라진다.
// test/calc-parity.test.js 가 예전 계산과 바이트 단위로 같은지 본다.

const fin = (...xs) => xs.every(Number.isFinite);

/** 복리 미래가치: 원금 P, 연이율 rYear, years 년, 1년에 m 번. */
export function futureValue(P, rYear, years, m) {
  if (!fin(P, rYear, years, m) || P < 0 || years <= 0 || m < 1 || rYear <= -1) return { ok: false, error: 'positive' };
  const i = rYear / m, n = Math.round(years * m);
  const g = Math.pow(1 + i, n);
  const fv = P * g;   // P ≥ 0·g > 0 이라 −0 이 없다: 예전 계산의 «+ 적립 0» 과 같은 비트
  return { ok: true, fv, interest: fv - P };
}

/** 원리금 균등 상환표: 원금 P, 연이율 rYear, months 개월. */
export function annuityLoan(P, rYear, months) {
  if (!fin(P, rYear, months) || P <= 0 || rYear < 0 || months < 1 || months > 1200 || !Number.isInteger(months)) return { ok: false, error: 'positive' };
  const i = rYear / 12;
  const rows = [];
  let bal = P;
  const pmt = i === 0 ? P / months : P * i / (1 - Math.pow(1 + i, -months));
  for (let k = 1; k <= months; k++) {
    const interest = bal * i;
    const principal = k === months ? bal : pmt - interest;
    bal = k === months ? 0 : bal - principal;
    rows.push({ k, payment: principal + interest, principal, interest, balance: Math.max(0, bal) });
  }
  const totalInterest = rows.reduce((s, r) => s + r.interest, 0);
  return { ok: true, totalInterest, totalPaid: P + totalInterest, rows };
}

/** 희석(C1V1=C2V2): 원액 농도 c1·목표 농도 c2(같은 단위), 목표 부피 v2(mL) → 원액·용매 부피(mL). */
export function dilution(c1, c2, v2) {
  if (!(c1 > 0 && Number.isFinite(c1)) || !(c2 > 0 && Number.isFinite(c2)) || !(v2 > 0 && Number.isFinite(v2))) return { ok: false, error: 'positive' };
  // 단위 환산(mM → M ×1e-3, mL ×1)을 예전 계산과 같은 순서로 한다
  const C1 = c1 * 1e-3, C2 = c2 * 1e-3, V2 = v2 * 1;
  const V1 = C2 * V2 / C1;
  if (C2 > C1 * (1 + 1e-12)) return { ok: false, error: 'c2_gt_c1' };
  if (V1 > V2 * (1 + 1e-12)) return { ok: false, error: 'v1_gt_v2' };
  return { ok: true, stockMl: Number(V1.toPrecision(12)), solventMl: Number(Math.max(0, V2 - V1).toPrecision(12)) };
}

const KW = 1e-14;
// 전하 균형을 log[H+] 에 대해 이분법으로 푼다(200번, 결정적)
function solveH(C, ka, cb) {
  const f = (lh) => { const h = 10 ** lh; return h + cb - KW / h - (C > 0 ? C * ka / (ka + h) : 0); };
  let lo = -15.5, hi = 1.5;
  for (let i = 0; i < 200; i++) { const mid = (lo + hi) / 2; if (f(mid) > 0) hi = mid; else lo = mid; }
  return 10 ** ((lo + hi) / 2);
}

/** 약산 완충액 pH: 산 ca(M)·짝염기 cb(M)·Ka → 정확한 pH 와 Henderson–Hasselbalch 근사. */
export function bufferPh(ca, cb, ka) {
  if (!(Number.isFinite(ca) && ca > 0 && Number.isFinite(cb) && cb > 0 && ca <= 20 && cb <= 20)) return { ok: false, error: 'positive' };
  if (!(Number.isFinite(ka) && ka > 0 && ka < 1e3)) return { ok: false, error: 'ka' };
  const pKa = -Math.log10(ka);
  const h = solveH(ca + cb, ka, cb);
  return { ok: true, hh: pKa + Math.log10(cb / ca), exact: -Math.log10(h) };
}
