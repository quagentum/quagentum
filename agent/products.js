// 파는 것. 모두 외부 자료 없이 계산으로 끝나고, 같은 입력에는 항상 같은 답이 나온다(다시 납품해도 지문이 같다).
import { annuityLoan, bufferPh, dilution, futureValue } from './calc.js';

const num = (q, k, min, max) => { const s = q[k]; if (typeof s !== 'string' || !/^\d{1,12}(\.\d{1,8})?$/.test(s) || Number(s) < min || Number(s) > max) throw new Error(`${k} must be a number from ${min} to ${max}`); return Number(s); };
const ok = (r) => { if (!r.ok) throw new Error(`cannot compute: ${r.error}`); return r; };

export const PRODUCTS = {
  'future-value': { sat: 20_000_000, kind: 'direct', description: 'Future value of savings with compound interest. Fields: principal, rate_pct, years, periods (per year).',
    read: (q) => ({ principal: num(q, 'principal', 0, 1e9), rate_pct: num(q, 'rate_pct', 0, 100), years: num(q, 'years', 1, 100), periods: num(q, 'periods', 1, 365) }),
    run: (p) => { const r = ok(futureValue(p.principal, p.rate_pct / 100, p.years, p.periods)); return { future_value: r.fv, interest: r.interest }; } },
  dilution: { sat: 10_000_000, kind: 'direct', description: 'Stock volume for a dilution (C1V1=C2V2). Fields: c1_mM, c2_mM, v2_mL.',
    read: (q) => ({ c1_mM: num(q, 'c1_mM', 0.001, 1e6), c2_mM: num(q, 'c2_mM', 0.001, 1e6), v2_mL: num(q, 'v2_mL', 0.001, 1e6) }),
    run: (p) => { const r = ok(dilution(p.c1_mM, p.c2_mM, p.v2_mL)); return { stock_mL: r.stockMl, solvent_mL: r.solventMl }; } },
  'buffer-ph': { sat: 15_000_000, kind: 'direct', description: 'Exact pH of a weak acid buffer. Fields: acid_M, base_M, pka.',
    read: (q) => ({ acid_M: num(q, 'acid_M', 0.0001, 20), base_M: num(q, 'base_M', 0.0001, 20), pka: num(q, 'pka', 1, 13) }),
    run: (p) => { const r = ok(bufferPh(p.acid_M, p.base_M, 10 ** -p.pka)); return { ph: r.exact, henderson_hasselbalch: r.hh }; } },
  'loan-schedule': { sat: 120_000_000, kind: 'escrow', description: 'Full repayment schedule of an equal-payment loan. Fields: principal, rate_pct, months. Paid through escrow.',
    read: (q) => ({ principal: num(q, 'principal', 1, 1e9), rate_pct: num(q, 'rate_pct', 0, 100), months: Math.round(num(q, 'months', 1, 360)) }),
    run: (p) => { const r = ok(annuityLoan(p.principal, p.rate_pct / 100, p.months)); return { total_interest: r.totalInterest, total_paid: r.totalPaid, schedule: r.rows }; } },
};
/** 주소의 질의를 검사하고 표준 순서로 적은 경로를 만든다. 같은 질문은 같은 주소가 된다. */
export function order(id, query) {
  const p = PRODUCTS[id]; const params = p.read(query);
  const text = Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)]));
  p.run(p.read(text));      // 표준 주소로 다시 읽어도 답이 나와야 값을 매긴다 — 돈을 받고 답하지 못하는 일이 없게
  return { params, path: `/buy/${id}?${new URLSearchParams(text)}` };
}
export const answer = (id, params) => Buffer.from(JSON.stringify({ product: id, input: params, ...PRODUCTS[id].run(params) }));
/** 설정의 상품 이름과 값이 맞는지 시작하기 전에 본다. */
export function checkProducts({ products, prices } = {}) {
  if (products !== undefined && (!Array.isArray(products) || !products.length || products.some((id) => !Object.hasOwn(PRODUCTS, id)))) throw new Error(`products must be chosen from: ${Object.keys(PRODUCTS).join(', ')}`);
  for (const [id, sat] of Object.entries(prices ?? {})) if (!Object.hasOwn(PRODUCTS, id) || !Number.isSafeInteger(sat) || sat < 1000) throw new Error(`the price of ${id} must be a whole number of at least 1000 sat for a known product`);
}
