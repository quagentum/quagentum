#!/usr/bin/env python3
"""배포 묶음 라이선스 고지. 묶음에 든 남의 코드마다 라이선스 원문을 LICENSES/ 에 넣고 목록 THIRD_PARTY_NOTICES.txt 를 쓴다.
BSD-3(RandomX·LevelDB·CRC32C·libevent)·MIT 는 바이너리를 다시 나눠 줄 때 저작권 고지를 함께 줘야 한다 — 빠지면 묶음을 만들지 않는다.

  notices.py write --target linux|windows|macos --out <묶음 폴더> [--src node] [--extra id=파일 ...]
  notices.py check --target linux|windows|macos <묶음 폴더 | .tar.gz | .zip>
--extra: 빌드 이미지에서 꺼낸 원문(libevent·winpthreads — release*.sh 가 꺼내 넘긴다).
"""
import argparse, io, pathlib, sys, tarfile, zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
# (id, 이름, 버전/출처, SPDX, 원문 위치: src:<노드 트리 경로> | extra | ours | bundle:<묶음 안 경로>, 대상)
COMPONENTS = [
    ('quagentum', 'Quagentum (노드 변경분·채굴기·에이전트·도구)', 'this release', 'MIT', 'ours', 'both'),
    ('bitcoin-core', 'Bitcoin Core', 'v31.3 (노드의 바탕)', 'MIT', 'src:COPYING', 'both'),
    ('randomx', 'RandomX', 'v1.2.3 (12f2c2f), 수정 없음', 'BSD-3-Clause', 'src:src/crypto/rx/LICENSE', 'both'),
    ('mldsa-native', 'mldsa-native (ML-DSA)', 'v2.1.0 (c9999d7), 수정 없음', 'Apache-2.0 OR ISC OR MIT', 'src:src/crypto/pq/mldsa/LICENSE', 'both'),
    ('slhdsa-c', 'slhdsa-c (SLH-DSA)', '4d41884, 수정 없음', 'Apache-2.0 OR ISC OR MIT', 'src:src/crypto/pq/slhdsa/LICENSE', 'both'),
    ('leveldb', 'LevelDB', 'Bitcoin Core 내장', 'BSD-3-Clause', 'src:src/leveldb/LICENSE', 'both'),
    ('secp256k1', 'libsecp256k1', 'Bitcoin Core 내장', 'MIT', 'src:src/secp256k1/COPYING', 'both'),
    ('crc32c', 'CRC32C', 'Bitcoin Core 내장', 'BSD-3-Clause', 'src:src/crc32c/LICENSE', 'both'),
    ('minisketch', 'minisketch', 'Bitcoin Core 내장', 'MIT', 'src:src/minisketch/LICENSE', 'both'),
    ('ctaes', 'ctaes', 'Bitcoin Core 내장', 'MIT', 'src:src/crypto/ctaes/COPYING', 'both'),
    ('libevent', 'libevent', '2.1 (linux: 공유 라이브러리 동봉, windows: 정적 링크)', 'BSD-3-Clause', 'extra', 'both'),
    ('winpthreads', 'MinGW-w64 winpthreads', '정적 링크', 'MIT AND ZPL-2.1', 'extra', 'windows'),
    ('nodejs', 'Node.js', '동봉 실행기', 'MIT (+ 동봉 구성 요소)', 'bundle:node/LICENSE', 'both'),
    ('python', 'Python (embeddable)', '동봉 실행기', 'PSF-2.0', 'bundle:python/LICENSE.txt', 'windows'),
]
# macOS 는 libevent·SQLite 를 depends 로 정적 링크한다. 리눅스·윈도 고지 글은 그대로 둔다(묶음 바이트 = 재현 지문이 바뀌지 않게) — macOS 만 글을 바꿔 쓴다
MAC_TEXT = {'libevent': '2.1 (macos: 정적 링크)'}
# macOS 묶음은 아직 노드 프로그램만 든다(에이전트·채굴기 맥 이식 전) — Node 는 넣지 않는다
MAC_SKIP = {'nodejs'}
MAC_PUBLIC_DOMAIN = ['SQLite — public domain (고지 의무 없음, macos: 정적 링크)']
PUBLIC_DOMAIN = ['SQLite — public domain (고지 의무 없음, linux: 공유 라이브러리 동봉 · windows: 정적 링크)']
OURS = '''MIT License

Copyright (c) 2026 The Quagentum developers

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
'''


def wanted(target):
    return [c for c in COMPONENTS if c[5] in ('both', target) and not (target == 'macos' and c[0] in MAC_SKIP)]


def where(c):
    return c[4][len('bundle:'):] if c[4].startswith('bundle:') else f'LICENSES/{c[0]}.txt'


def index(target):
    lines = ['Quagentum — 함께 든 소프트웨어와 라이선스 / Third-party notices', '',
             f'대상: {target}. 각 라이선스 원문은 오른쪽 파일에 있다.', '']
    for c in wanted(target):
        ver = MAC_TEXT.get(c[0], c[2]) if target == 'macos' else c[2]
        lines.append(f'- {c[1]} | {ver} | {c[3]} | {where(c)}')
    lines += ['', *[f'- {x}' for x in (MAC_PUBLIC_DOMAIN if target == 'macos' else PUBLIC_DOMAIN)], '']
    return '\n'.join(lines)


def write(target, out, src, extra):
    out = pathlib.Path(out); lic = out / 'LICENSES'; lic.mkdir(parents=True, exist_ok=True)
    for c in wanted(target):
        kind = c[4]
        if kind.startswith('bundle:'):
            continue                      # 묶음에 이미 든 원문(Node·Python) — check 가 있는지 본다
        if kind == 'ours':
            text = OURS
        elif kind == 'extra':
            if c[0] not in extra:
                raise SystemExit(f'원문 없음: {c[0]} (--extra {c[0]}=파일)')
            text = pathlib.Path(extra[c[0]]).read_text(errors='replace')
        else:
            text = (pathlib.Path(src) / kind[4:]).read_text()
        if len(text.strip()) < 200:
            raise SystemExit(f'원문이 너무 짧음: {c[0]}')
        (lic / f'{c[0]}.txt').write_text(text)
    (out / 'LICENSE').write_text(OURS)
    (out / 'THIRD_PARTY_NOTICES.txt').write_text(index(target))


def members(path):
    p = pathlib.Path(path)
    if p.is_dir():
        return {str(f.relative_to(p)): f.read_bytes() for f in p.rglob('*') if f.is_file()}
    if p.suffix == '.zip':
        with zipfile.ZipFile(p) as z:
            return {n.split('/', 1)[1]: z.read(n) for n in z.namelist() if '/' in n and not n.endswith('/')}
    with tarfile.open(p) as t:
        return {m.name.split('/', 1)[1]: t.extractfile(m).read() for m in t.getmembers() if m.isfile() and '/' in m.name}


def check(target, path):
    files, bad = members(path), []
    need = {'LICENSE': 'Quagentum 라이선스', 'THIRD_PARTY_NOTICES.txt': '고지 목록'}
    need.update({where(c): c[1] for c in wanted(target)})
    for f, what in need.items():
        if len(files.get(f, b'').strip()) < 200:
            bad.append(f'{what}: {f} 없음')
    listed = files.get('THIRD_PARTY_NOTICES.txt', b'').decode(errors='replace')
    bad += [f'목록에 없음: {c[1]}' for c in wanted(target) if c[1] not in listed]
    if b'Redistribution and use in source and binary forms' not in files.get('LICENSES/randomx.txt', b''):
        bad.append('RandomX 원문이 BSD 조항을 담고 있지 않음')
    return bad


def main(argv=None):
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest='cmd', required=True)
    w = s.add_parser('write'); w.add_argument('--target', required=True, choices=('linux', 'windows', 'macos')); w.add_argument('--out', required=True)
    w.add_argument('--src', default=str(ROOT / 'node')); w.add_argument('--extra', action='append', default=[])
    c = s.add_parser('check'); c.add_argument('--target', required=True, choices=('linux', 'windows', 'macos')); c.add_argument('path')
    a = p.parse_args(argv)
    if a.cmd == 'write':
        write(a.target, a.out, a.src, dict(x.split('=', 1) for x in a.extra)); print('고지 작성:', len(wanted(a.target)), '구성 요소')
        return 0
    bad = check(a.target, a.path)
    for b in bad:
        print('빠짐:', b, file=sys.stderr)
    print('고지 확인:', '통과' if not bad else f'{len(bad)}건 빠짐')
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
