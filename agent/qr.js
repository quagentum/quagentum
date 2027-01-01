// 터미널용 QR 코드(바이트 모드, 오류 정정 M, 1~10판). 외부 패키지 없이 만든다 — 에이전트 컴퓨터에 무엇이 깔려 있는지 모르므로.
// 판독 시험: test/unit.test.js 가 zbarimg 로 실제로 읽히는지 본다.

// [오류 정정 바이트/블록, 1군 블록 수, 1군 데이터 바이트, 2군 블록 수, 2군 데이터 바이트]
const M = [null, [10, 1, 16, 0, 0], [16, 1, 28, 0, 0], [26, 1, 44, 0, 0], [18, 2, 32, 0, 0], [24, 2, 43, 0, 0], [16, 4, 27, 0, 0], [18, 4, 31, 0, 0], [22, 2, 38, 2, 39], [22, 3, 36, 2, 37], [26, 4, 43, 1, 44]];
const ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];
const EXP = new Array(512); const LOG = new Array(256);
for (let i = 0, x = 1; i < 255; i++) { EXP[i] = x; LOG[x] = i; x <<= 1; if (x & 0x100) x ^= 0x11d; }
for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
const mul = (a, b) => (a && b ? EXP[LOG[a] + LOG[b]] : 0);

function rsEcc(data, n) {
  let g = [1];
  for (let i = 0; i < n; i++) { const next = new Array(g.length + 1).fill(0); for (let j = 0; j < g.length; j++) { next[j] ^= g[j]; next[j + 1] ^= mul(g[j], EXP[i]); } g = next; }
  const r = new Array(n).fill(0);
  for (const d of data) { const f = d ^ r.shift(); r.push(0); for (let j = 0; j < n; j++) r[j] ^= mul(g[j + 1], f); }
  return r;
}
const bch = (value, poly, bits) => { let v = value << bits; const top = 31 - Math.clz32(poly); while (v && 31 - Math.clz32(v) >= top) v ^= poly << (31 - Math.clz32(v) - top); return (value << bits) | v; };

export function qrMatrix(text) {
  const bytes = [...Buffer.from(text, 'utf8')];
  let ver = 1;
  for (; ver <= 10; ver++) { const [, b1, d1, b2, d2] = M[ver]; if ((b1 * d1 + b2 * d2) * 8 >= 4 + (ver < 10 ? 8 : 16) + bytes.length * 8) break; }
  if (ver > 10) throw new Error('the text is too long for the QR code');
  const [ecn, b1, d1, b2, d2] = M[ver]; const cap = b1 * d1 + b2 * d2;
  const bits = []; const put = (v, n) => { for (let i = n - 1; i >= 0; i--) bits.push((v >>> i) & 1); };
  put(4, 4); put(bytes.length, ver < 10 ? 8 : 16); for (const b of bytes) put(b, 8);
  put(0, Math.min(4, cap * 8 - bits.length)); while (bits.length % 8) bits.push(0);
  const data = []; for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(''), 2));
  for (let i = 0; data.length < cap; i++) data.push(i % 2 ? 0x11 : 0xec);
  const blocks = []; let at = 0;
  for (let i = 0; i < b1 + b2; i++) { const len = i < b1 ? d1 : d2; const d = data.slice(at, at + len); at += len; blocks.push({ d, e: rsEcc(d, ecn) }); }
  const out = [];
  for (let i = 0; i < Math.max(d1, d2); i++) for (const b of blocks) if (i < b.d.length) out.push(b.d[i]);
  for (let i = 0; i < ecn; i++) for (const b of blocks) out.push(b.e[i]);

  const size = 17 + 4 * ver; const m = Array.from({ length: size }, () => new Array(size).fill(null)); const fixed = Array.from({ length: size }, () => new Array(size).fill(false));
  const set = (r, c, v) => { m[r][c] = v; fixed[r][c] = true; };
  const finder = (r, c) => { for (let i = -1; i <= 7; i++) for (let j = -1; j <= 7; j++) { const y = r + i; const x = c + j; if (y < 0 || x < 0 || y >= size || x >= size) continue; const on = i >= 0 && i <= 6 && j >= 0 && j <= 6 && (i === 0 || i === 6 || j === 0 || j === 6 || (i >= 2 && i <= 4 && j >= 2 && j <= 4)); set(y, x, on); } };
  finder(0, 0); finder(0, size - 7); finder(size - 7, 0);
  for (let i = 8; i < size - 8; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  const A = ALIGN[ver]; const last = A[A.length - 1];
  for (const r of A) for (const c of A) { if ((r === 6 && (c === 6 || c === last)) || (r === last && c === 6)) continue; /* 찾기 무늬와 겹치는 세 곳만 뺀다 */ for (let i = -2; i <= 2; i++) for (let j = -2; j <= 2; j++) set(r + i, c + j, Math.max(Math.abs(i), Math.abs(j)) !== 1); }
  set(size - 8, 8, true);                                                     // 늘 어두운 점
  for (let i = 0; i < 9; i++) { if (!fixed[8][i]) set(8, i, false); if (!fixed[i][8]) set(i, 8, false); }
  for (let i = 0; i < 8; i++) { set(8, size - 1 - i, false); set(size - 1 - i, 8, false); }
  if (ver >= 7) for (let i = 0; i < 18; i++) { set(Math.floor(i / 3), size - 11 + (i % 3), false); set(size - 11 + (i % 3), Math.floor(i / 3), false); }

  const stream = out.flatMap((b) => [7, 6, 5, 4, 3, 2, 1, 0].map((k) => (b >>> k) & 1));
  let k = 0;
  for (let c = size - 1, up = true; c > 0; c -= 2, up = !up) {
    if (c === 6) c--;
    for (let n = 0; n < size; n++) { const r = up ? size - 1 - n : n; for (const x of [c, c - 1]) if (!fixed[r][x]) m[r][x] = Boolean(stream[k++]); }
  }
  const MASKS = [(r, c) => (r + c) % 2 === 0, (r) => r % 2 === 0, (r, c) => c % 3 === 0, (r, c) => (r + c) % 3 === 0, (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
    (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0, (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0, (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0];
  const build = (mask) => {
    const g = m.map((row, r) => row.map((v, c) => (fixed[r][c] ? v : v !== MASKS[mask](r, c))));
    const f = bch((0 << 3) | mask, 0x537, 10) ^ 0x5412;                       // 오류 정정 M = 00
    const fb = (i) => ((f >>> i) & 1) === 1;
    for (let i = 0; i <= 5; i++) g[8][i] = fb(14 - i);
    g[8][7] = fb(8); g[8][8] = fb(7); g[7][8] = fb(6);
    for (let i = 9; i <= 14; i++) g[14 - i][8] = fb(14 - i);
    for (let i = 0; i <= 7; i++) g[size - 1 - i][8] = fb(14 - i);
    for (let i = 8; i <= 14; i++) g[8][size - 15 + i] = fb(14 - i);
    if (ver >= 7) { const v = bch(ver, 0x1f25, 12); for (let i = 0; i < 18; i++) { const b = ((v >>> i) & 1) === 1; g[Math.floor(i / 3)][size - 11 + (i % 3)] = b; g[size - 11 + (i % 3)][Math.floor(i / 3)] = b; } }
    return g;
  };
  const penalty = (g) => {
    let p = 0;
    for (const line of [...g, ...g[0].map((_, c) => g.map((row) => row[c]))]) { let run = 1; for (let i = 1; i <= line.length; i++) { if (i < line.length && line[i] === line[i - 1]) run++; else { if (run >= 5) p += run - 2; run = 1; } } }
    for (let r = 0; r < size - 1; r++) for (let c = 0; c < size - 1; c++) if (g[r][c] === g[r][c + 1] && g[r][c] === g[r + 1][c] && g[r][c] === g[r + 1][c + 1]) p += 3;
    const dark = g.flat().filter(Boolean).length; p += Math.floor(Math.abs(dark * 20 - size * size * 10) / (size * size)) * 10;
    return p;
  };
  let best = null;
  for (let i = 0; i < 8; i++) { const g = build(i); const p = penalty(g); if (!best || p < best.p) best = { g, p }; }
  return best.g;
}

/** 어떤 터미널 배경에서도 읽히도록 흰 바탕·검은 점을 색으로 직접 지정한다. 한 글자가 위아래 두 칸이다. */
export function qrText(text) {
  const g = qrMatrix(text); const q = 4; const n = g.length + 2 * q;
  const at = (r, c) => r >= q && c >= q && r < n - q && c < n - q && g[r - q][c - q];
  const lines = [];
  for (let r = 0; r < n; r += 2) {
    let s = '';
    for (let c = 0; c < n; c++) { const top = at(r, c); const bottom = r + 1 < n && at(r + 1, c); s += `\x1b[${top ? 30 : 97};${bottom ? 40 : 107}m▀`; }
    lines.push(`${s}\x1b[0m`);
  }
  return lines.join('\n');
}
