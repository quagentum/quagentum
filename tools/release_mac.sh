#!/usr/bin/env bash
# macOS 묶음: dist/quagentum-<ver>-macos-<arch>.tar.gz (+ .sha256, .buildinfo)   — tools/release_mac.sh <x86_64|arm64>
# 지금은 노드 프로그램만 든다(에이전트·채굴기는 맥 이식 뒤: flock·안전 검사 guard 가 리눅스/윈도 전용).
# Apple SDK 는 묶음에 넣지 않는다(재배포 금지 — 빌드에만 쓴다). 묶음과 SHA256SUMS 만 만든다. 서명과 게시는 따로 한다(docs/CHANNELS.md).
set -euo pipefail
cd "$(dirname "$0")/.."
A=${1:-}; case "$A" in x86_64|arm64) ;; *) echo "사용법: tools/release_mac.sh <x86_64|arm64>" >&2; exit 2 ;; esac
MAC=${MAC:-build-mac-$A}   # tools/build_mac.sh 결과
VER=${VER:-0.1.0-test.$(git rev-parse --short HEAD)}
[[ "$VER" =~ ^[0-9A-Za-z.+-]{1,64}$ ]] || { echo "VER 에 쓸 수 없는 글자: $VER" >&2; exit 2; }   # 이름이 컨테이너 셸로 들어간다
NAME=quagentum-$VER-macos-$A
IMG=${IMG:-quagentum-mac:1}   # docker/Dockerfile.mac — tar·gzip 을 이 이미지에서(만드는 컴퓨터의 판에 해시가 좌우되지 않게)
DIST=$(realpath -m "${DIST:-dist}"); mkdir -p "$DIST"
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
R=$STAGE/$NAME; mkdir -p "$R"/{build/bin,lib}
tools/mac/check_image.sh "$IMG"   # 묶음 단계도 잠금과 같은 도구(tar·gzip·llvm-objdump)로만

# 빌드 단계를 믿지 않는다 — 넣을 바이너리를 같은 검사로 다시 확인하고, SDK 지문이 기대값인지도 다시 본다
tools/mac/verify_macho.sh "$A" "$MAC" "$IMG" || { echo "바이너리 확인 실패 (tools/build_mac.sh $A 로 다시 만든다)" >&2; exit 1; }
SDKD=$(cat "$MAC/sdk.digest" 2>/dev/null || true)
python3 -I -c 'import sys; sys.path.insert(0, "tools/mac"); import sdk_digest as d; sys.exit(0 if sys.argv[1] == d.EXPECTED else 1)' "$SDKD" \
  || { echo "빌드에 쓴 Apple SDK 지문이 없거나 기대값과 다르다: ${SDKD:-없음}" >&2; exit 1; }
cp "$MAC"/bin/{bitcoind,bitcoin-cli,quagentum-pq} "$R/build/bin/"; cp "$MAC/lib/libwork.so" "$R/lib/"
chmod 755 "$R"/build/bin/* "$R/lib/libwork.so"
cp tools/mac/README.txt "$R/README.txt"
L=$(find "$R" ! -type f ! -type d); [ -z "$L" ] || { echo "묶음에 링크·특수 파일: $L" >&2; exit 1; }
# 라이선스 고지: libevent 는 depends 가 받아 정적 링크한 그 원본에서
tar -xOzf "$MAC/dep/sources/libevent-2.1.12-stable.tar.gz" libevent-2.1.12-stable/LICENSE > "$STAGE/libevent.txt"
python3 -I tools/notices.py write --target macos --out "$R" --extra "libevent=$STAGE/libevent.txt"
python3 -I tools/notices.py check --target macos "$R" || { echo "라이선스 고지 빠짐" >&2; exit 1; }
# Apple SDK 파일이 섞여 들어가지 않았는지(재배포 금지) — 묶음엔 우리 바이너리 4개와 글 파일만 있어야 한다
X=$(cd "$R" && find . -type f | grep -vE '^\./(build/bin/(bitcoind|bitcoin-cli|quagentum-pq)|lib/libwork\.so|README\.txt|LICENSE|THIRD_PARTY_NOTICES\.txt|LICENSES/[a-z0-9-]+\.txt)$' || true)
[ -z "$X" ] || { echo "묶음에 예상 밖 파일: $X" >&2; exit 1; }
echo "$VER" > "$R/VERSION"
(cd "$R" && find . -type f ! -name MANIFEST.sha256 -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256)

# 묶음(재현 빌드): 이름순·소유자·권한·시각(저장소 커밋 시각) 고정, tar·gzip 은 고정 이미지 것
SDE=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct HEAD)}
[[ "$SDE" =~ ^[0-9]{1,12}$ ]] || { echo "SOURCE_DATE_EPOCH 는 숫자여야 한다: $SDE" >&2; exit 2; }
# 값은 셸 글로 끼워 넣지 않고 환경변수로 넘긴다
docker run --rm --network none -e SDE="$SDE" -e NAME="$NAME" -v "$STAGE:/s:ro" -v "$DIST:/d" "$IMG" \
  sh -c 'tar --sort=name --owner=0 --group=0 --numeric-owner --mode=u+rw,go+r,go-w --mtime="@$SDE" -C /s -cf - "$NAME" | gzip -9n > "/d/$NAME.tar.gz"'
python3 -I tools/notices.py check --target macos "$DIST/$NAME.tar.gz" || { rm -f "$DIST/$NAME.tar.gz"; exit 1; }
(cd "$DIST" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
{ echo "name=$NAME"; echo "target=macos-$A"; echo "repo_commit=$(git rev-parse HEAD)"; echo "node_source_commit=$(git -C "${LAB_SRC:-node}" rev-parse HEAD)"
  echo "source_date_epoch=$SDE"; echo "dockerfile_sha256=$(sha256sum docker/Dockerfile.mac | cut -d' ' -f1)"
  echo "toolchain_lock_sha256=$(sha256sum docker/mac-toolchain.lock | cut -d' ' -f1)"
  echo "apple_sdk=Xcode-26.1.1-17B100-extracted-SDK-with-libcxx-headers (Xcode 26.1.1 17B100, contrib/macdeploy/gen-sdk.py; tar sha256 9600fa93644df674ee916b5e2c8a6ba8dacf631996a65dc922d003b98b5ea3b1)"
  echo "apple_sdk_content_digest=$SDKD"   # 빌드 때 실제로 붙인 폴더를 tools/mac/sdk_digest.py 로 잰 값
  for f in bin/bitcoind bin/bitcoin-cli bin/quagentum-pq lib/libwork.so; do echo "input_sha256 $f=$(sha256sum "$MAC/$f" | cut -d' ' -f1)"; done
  echo "bundle_sha256=$(cut -d' ' -f1 "$DIST/$NAME.tar.gz.sha256")"; } > "$DIST/$NAME.buildinfo"
ls -la "$DIST/$NAME.tar.gz"; cat "$DIST/$NAME.tar.gz.sha256"
