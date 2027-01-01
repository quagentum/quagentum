// 에이전트가 실제로 불러오는 파일 전부(정적 import 를 끝까지 따라감). 배포 묶음에 넣을 목록 — 코인랩 루트 기준 경로.
// node 내장 모듈과 패키지 이름은 건너뛴다. 동적 import(문자열 리터럴)도 잡는다.
import fs from 'node:fs'; import path from 'node:path';
const root = path.resolve(import.meta.dirname, '..'), seen = new Set();
const re = /(?:^|[\s;])(?:import|export)\s[^'"]*?from\s*['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]\s*\)|^import\s*['"]([^'"]+)['"]/gm;
function walk(f) {
  if (seen.has(f)) return; seen.add(f);
  for (const m of fs.readFileSync(f, 'utf8').matchAll(re)) {
    const s = m[1] || m[2] || m[3]; if (!s.startsWith('.')) continue;
    const t = path.resolve(path.dirname(f), s);
    // 묶음은 저장소 안 파일만 담는다 — 밖을 가리키는 import 는 목록을 만들지 않고 멈춘다
    const rel = path.relative(root, t); if (rel.startsWith('..') || path.isAbsolute(rel) || fs.realpathSync(t) !== t) throw Error(`${path.relative(root, f)} → 저장소 밖이거나 링크인 파일 ${s}`);
    if (!fs.existsSync(t)) throw Error(`${path.relative(root, f)} → 없는 파일 ${s}`);
    walk(t);
  }
}
for (const f of fs.readdirSync(path.join(root, 'agent'))) if (f.endsWith('.js')) walk(path.join(root, 'agent', f));
console.log([...seen].map(f => path.relative(root, f)).filter(f => !f.startsWith('agent/')).sort().join('\n'));
