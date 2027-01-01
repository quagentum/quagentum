#!/usr/bin/env python3
"""pqsig_verify 의 출발 입력: 유효한 서명. 없으면 무작위 입력이 길이 검사 근처에서만 맴돈다.  fuzz_seeds.py <폴더>"""
import hashlib, os, pathlib, sys
os.environ.setdefault('LAB_SRC', 'node'); os.environ.setdefault('LAB_BUILD', 'build-q')
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'tools'))
from pq import ask
h = lambda n, size=32: hashlib.shake_256(n.encode()).digest(size)
for n in range(4):
    for i, (kind, size) in enumerate((('ml', 32), ('slh', 48))):
        seed, msg = h(f'seed{n}', size), h(f'msg{n}')
        sig = ask('sign', kind, seed, h(f'rnd{n}'), msg); pk = ask('key', kind, seed)
        assert ask('verify', kind, pk, sig, msg)
        # FuzzedDataProvider 는 바이트를 앞에서, 정수를 뒤에서 읽는다: 메시지·열쇠·서명 | 길이 맞춤 | 방식
        pathlib.Path(sys.argv[1], f'seed-{kind}-{n}').write_bytes(msg + pk + sig + bytes([1, i]))
