"""결정적 zip(재현 빌드): 같은 폴더면 같은 바이트 — 이름순, 시각=SOURCE_DATE_EPOCH(UTC), 권한 0644 고정.
tools/release_win.sh 가 고정 빌드 이미지 안의 python3(zlib) 로 실행한다 — 만드는 컴퓨터의 zlib 판에 해시가 좌우되지 않게.
사용: python3 -I zip_det.py <stage> <name> <out.zip>   (환경변수 SOURCE_DATE_EPOCH 필수)"""
import os, sys, time, zipfile

stage, name, out = sys.argv[1:]
sde = int(os.environ['SOURCE_DATE_EPOCH'])
dt = time.gmtime(max(sde, 315532800))[:6]   # zip 시각은 1980 이후만 담는다
files = []
for d, _, fs in os.walk(os.path.join(stage, name)):
    files += [os.path.join(d, f) for f in fs]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for f in sorted(files):
        rel = os.path.relpath(f, stage).replace(os.sep, '/')
        i = zipfile.ZipInfo(rel, date_time=dt); i.compress_type = zipfile.ZIP_DEFLATED; i.external_attr = 0o644 << 16
        with open(f, 'rb') as h: z.writestr(i, h.read())
print(f'{out}: {len(files)} files')
