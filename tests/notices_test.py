#!/usr/bin/env python3
"""라이선스 고지(tools/notices.py) 시험 — 노드 없이. 실행: python3 -I tests/notices_test.py
정상 묶음 통과 · 원문 하나씩 빼면 그 이름으로 거부 · 짧게 잘린 원문 거부 · 고지 전에 만든 옛 묶음은 실패(음성 대조)."""
import pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import notices

SRC = ROOT / 'node'
BSD = (SRC / 'src/leveldb/LICENSE').read_text()      # 시험용 «꺼낸 원문» 대역(BSD 원문, 길이 충분)
fails = 0


def ok(cond, what):
    global fails
    print('PASS' if cond else 'FAIL', what, flush=True)
    fails += not cond


with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / 'ev.txt').write_text(BSD); (t / 'wp.txt').write_text(BSD)
    for target in ('linux', 'windows'):
        b = t / target
        (b / 'node').mkdir(parents=True); (b / 'node/LICENSE').write_text(BSD)
        if target == 'windows':
            (b / 'python').mkdir(); (b / 'python/LICENSE.txt').write_text(BSD)
        notices.write(target, b, SRC, {'libevent': str(t / 'ev.txt'), 'winpthreads': str(t / 'wp.txt')})
        ok(notices.check(target, b) == [], f'{target}: 정상 묶음 통과 ({len(notices.wanted(target))} 구성 요소)')
        lic = (b / 'LICENSE').read_text()
        ok('The Quagentum developers' in lic and 'MIT License' in lic, f'{target}: 우리 라이선스 MIT')
        ok(b'Redistribution and use' in (b / 'LICENSES/randomx.txt').read_bytes(), f'{target}: RandomX BSD 원문')
        n = 0
        for c in notices.wanted(target):
            f = b / notices.where(c); keep = f.read_bytes(); f.unlink()
            bad = notices.check(target, b); n += any(c[1] in x for x in bad); f.write_bytes(keep)
        ok(n == len(notices.wanted(target)), f'{target}: 원문 하나씩 빼면 매번 그 이름으로 거부 ({n}/{len(notices.wanted(target))})')
        f = b / 'LICENSES/libevent.txt'; keep = f.read_text(); f.write_text('BSD')
        ok(any('libevent' in x for x in notices.check(target, b)), f'{target}: 잘린 원문 거부'); f.write_text(keep)
        try:
            notices.write(target, t / 'x', SRC, {}); ok(False, f'{target}: 꺼낸 원문 없이 write 거부')
        except SystemExit as e:
            ok('libevent' in str(e), f'{target}: 꺼낸 원문 없이 write 거부')
    # 음성 대조: 라이선스 고지를 넣기 전에 만든 묶음
    old = sorted((ROOT / 'dist').glob('quagentum-0.1.0-test.*-linux-x86_64.tar.gz'))
    if old:
        r = subprocess.run([sys.executable, '-I', ROOT / 'tools/notices.py', 'check', '--target', 'linux', old[0]], capture_output=True, text=True)
        ok(r.returncode == 1, f'음성 대조: 고지 전 묶음 {old[0].name} 실패 — {r.stdout.strip()}')
    else:
        print('SKIP 음성 대조: dist 에 옛 묶음 없음')

print('전체', 'PASS' if not fails else f'FAIL {fails}')
sys.exit(1 if fails else 0)
