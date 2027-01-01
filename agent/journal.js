// 지갑의 장부. 덧붙이기만 하고, 매 줄을 디스크에 내려쓴 뒤에야 다음 일을 한다.
// 줄마다 앞줄의 지문을 담아 중간이 바뀌면 시작을 거부한다. 쓰다가 전원이 나간 마지막 반쪽 줄만 잘라 낸다.
import { createHash } from 'node:crypto';
import { dirname } from 'node:path';
import { closeSync, existsSync, fchmodSync, fsyncSync, ftruncateSync, openSync, readFileSync } from 'node:fs';
import { syncDir, writeAll } from './util.js';

const h = (s) => createHash('sha256').update(s).digest('hex').slice(0, 32);

export class Journal {
  constructor(path) {
    this.path = path; this.prev = '0'.repeat(32); this.entries = [];
    const fresh = !existsSync(path);
    this.fd = openSync(path, 'a+', 0o600);
    fchmodSync(this.fd, 0o600);                              // 복사·복구로 권한이 느슨해졌어도 주인만 읽고 쓴다
    if (fresh) { fsyncSync(this.fd); syncDir(dirname(path)); return; }
    const raw = readFileSync(path, 'utf8'); let used = 0;
    for (let i = 0; i < raw.length;) {
      const j = raw.indexOf('\n', i);
      if (j < 0) { ftruncateSync(this.fd, Buffer.byteLength(raw.slice(0, used))); fsyncSync(this.fd); break; }
      const line = raw.slice(i, j); let e;
      try { e = JSON.parse(line); } catch { throw new Error(`journal is damaged at entry ${this.entries.length + 1}; refusing to start`); }
      if (e.prev !== this.prev) throw new Error(`journal was altered at entry ${this.entries.length + 1}; refusing to start`);
      this.prev = h(line); this.entries.push(e); i = j + 1; used = i;
    }
  }
  add(type, data = {}) {
    const e = { t: Date.now(), type, ...data, prev: this.prev };
    const line = JSON.stringify(e);
    if (this.broken) throw new Error('the journal could not be written earlier; restart needed');
    // 실패하면 예외 — 호출자는 돈을 움직이지 않는다. 반쪽 줄 뒤에 이어 쓰면 장부가 깨지므로 다시 켤 때까지(반쪽은 그때 잘린다) 더 쓰지 않는다
    try { writeAll(this.fd, `${line}\n`); fsyncSync(this.fd); } catch (e) { this.broken = true; throw e; }
    this.prev = h(line); this.entries.push(e);
    return e;
  }
  close() { closeSync(this.fd); }
}
