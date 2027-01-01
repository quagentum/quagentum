#!/usr/bin/env python3
"""Apple SDK 폴더 내용 지문 — tools/mac/sdk_digest.py <SDK 폴더> [--check]

빌드에 실제로 붙이는 SDK 가 기대한 그 SDK 인지 폴더 내용으로 확인한다(이름·폴더가 있는지만 보면 내용이 달라도 통과한다).
지문 = 이름순으로 모든 항목의 (종류, 상대 경로, 내용 sha256 | 링크 대상) 을 한 줄씩 이어 sha256.
권한·소유자·시각은 넣지 않는다(뽑은 뒤 chmod 해도 같은 SDK 다). SDK 자체는 재배포 금지 — 지문만 적는다.
--check: EXPECTED 와 다르면 exit 1. 출력은 지문 한 줄.
"""
import hashlib, os, stat, sys

# Xcode 26.1.1(17B100) → contrib/macdeploy/gen-sdk.py → tar sha256 9600fa93… 를 풀어 계산한 값(빌드용 폴더·Xcode.app 에서 다시 뽑은 tar 를 새로 푼 폴더 둘이 같은 값)
EXPECTED = '165bdfb346fcfe76a0b5686b2f614097aab202fbddef29f956d542f04a7d8877'


def digest(root):
    h = hashlib.sha256()
    n = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(dirnames + filenames):
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, root)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                line = f'l {rel} {os.readlink(p)}'
            elif stat.S_ISDIR(st.st_mode):
                line = f'd {rel}'
            elif stat.S_ISREG(st.st_mode):
                fh = hashlib.sha256()
                with open(p, 'rb') as f:
                    for chunk in iter(lambda: f.read(1 << 20), b''):
                        fh.update(chunk)
                line = f'f {rel} {fh.hexdigest()}'
            else:
                raise SystemExit(f'SDK 에 특수 파일: {rel}')
            h.update(line.encode('utf-8', 'surrogateescape') + b'\n')
            n += 1
    if n == 0:
        raise SystemExit(f'SDK 폴더가 비었다: {root}')
    return h.hexdigest()


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--check']
    if len(args) != 1 or not os.path.isdir(args[0]):
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        sys.exit(2)
    d = digest(args[0])
    print(d)
    if '--check' in sys.argv[1:] and d != EXPECTED:
        print(f'✗ Apple SDK 내용이 기대와 다르다(지문 {d[:16]}…, 기대 {EXPECTED[:16]}…)', file=sys.stderr)
        sys.exit(1)
