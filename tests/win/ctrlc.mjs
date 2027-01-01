// 채굴 시험(minetest)을 같은 콘솔에서 띄우고, 준비되면 그 콘솔에 Ctrl+C 사건을 낸다(키를 누른 것과 같이 콘솔의 모든 프로그램에 간다).
// 사용: node.exe ctrlc.mjs <묶음 폴더> <시험 집>
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
const [bundle, home] = process.argv.slice(2);
process.on('SIGINT', () => {});
const t = spawn(process.execPath, [join(bundle, 'agent', 'minetest.mjs'), '--home', home, '--minutes', '5'], { stdio: 'inherit' });
t.on('close', (c) => process.exit(c ?? 1));
const ready = join(home, 'agent', 'run', 'pipes.json'); const began = Date.now();
const iv = setInterval(() => {
  if (!existsSync(ready) || Date.now() - began < 45_000) return; clearInterval(iv);
  spawn(join(bundle, 'python', 'python.exe'), ['-c', 'import ctypes;k=ctypes.windll.kernel32;k.SetConsoleCtrlHandler(None,1);k.GenerateConsoleCtrlEvent(0,0)'], { stdio: 'inherit' });
}, 1000);
