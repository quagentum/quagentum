#!/usr/bin/env bash
# 재현 가능한 빌드 확인 — «같은 소스 → 같은 바이트»를 누구나 같은 방법으로 확인한다.
#
#   tools/repro_check.sh twice [linux|windows|macos-x86_64|macos-arm64]   # 처음부터 두 번 빌드해 바이너리 4개·묶음 해시를 비교(우리 쪽 확인)
#   tools/repro_check.sh against X.buildinfo     # 한 번 빌드해 공개된 기록(release*.sh 가 남긴 .buildinfo)과 비교(바깥 사람용)
#
# 둘 다: 빌드 이미지를 설계도(docker/Dockerfile.release·Dockerfile.win)로 «캐시 없이» 새로 만들고, 패키지 목록이 잠금 파일과 같은지 먼저 본다.
# 컴파일은 캐시(ccache) 없이, 인터넷 없이(--network none). 결과가 하나라도 다르면 exit 1 과 함께 다른 파일을 적는다.
# 무거운 작업이다(리눅스 빌드 1회 ≈ 20분, 윈도는 depends 까지 처음부터라 더 길다). 다른 무거운 시험과 동시에 돌리지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE=${1:-}
case "$MODE" in
  twice) T=${2:-linux} ;;
  against) BI=${2:?사용법: tools/repro_check.sh against <파일.buildinfo>}; [ -f "$BI" ] || { echo "없음: $BI" >&2; exit 2; }
           T=$(sed -n 's/^target=//p' "$BI"); T=${T:-linux}   # target 줄이 없는 기록은 리눅스(첫 판)
           # 기록과 소스부터 맞춘다 — 무거운 이미지 빌드 앞에서. 소스 커밋이 다르면 비교할 의미가 없다
           want() { sed -n "s/^$1=//p" "$BI"; }
           RC=$(want repo_commit) NC=$(want node_source_commit)
           [ -n "$RC" ] || { echo "✗ 기록에 repo_commit 이 없다 — 5e7e7c4 앞의 옛 기록(저장소 커밋 키 이름이 다르다)이면 대조하지 않는다" >&2; exit 2; }
           [ -n "$NC" ] || { echo "✗ 기록에 node_source_commit 이 없다" >&2; exit 2; }
           [ "$(git rev-parse HEAD)" = "$RC" ] || { echo "✗ 저장소 커밋이 기록과 다르다 — git checkout $RC 뒤 다시" >&2; exit 1; }
           [ "$(git -C "${LAB_SRC:-node}" rev-parse HEAD)" = "$NC" ] || { echo "✗ 노드 소스 커밋이 기록과 다르다 — 노드 소스를 $NC 로 맞춘 뒤 다시" >&2; exit 1; } ;;
  *) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;; esac
case "$T" in
  linux)   DF=docker/Dockerfile.release LOCK=docker/release-toolchain.lock IMG=quagentum-release:repro-check
           FILES="bin/bitcoind bin/bitcoin-cli bin/quagentum-pq lib/libwork.so" EXT=tar.gz ARCH=linux-x86_64 ;;
  windows) DF=docker/Dockerfile.win LOCK=docker/win-toolchain.lock IMG=quagentum-win:repro-check
           FILES="bin/bitcoind.exe bin/bitcoin-cli.exe bin/quagentum-pq.exe lib/work.dll" EXT=zip ARCH=windows-x86_64 ;;
  macos-x86_64|macos-arm64)   # Apple SDK 는 MAC_SDK_PATH 또는 .mac-sdk — 각자 Xcode 에서 뽑는다(재배포 금지, contrib/macdeploy/README.md)
           DF=docker/Dockerfile.mac LOCK=docker/mac-toolchain.lock IMG=quagentum-mac:repro-check MA=${T#macos-}
           FILES="bin/bitcoind bin/bitcoin-cli bin/quagentum-pq lib/libwork.so" EXT=tar.gz ARCH=$T ;;
  *) echo "대상은 linux·windows·macos-x86_64·macos-arm64: $T" >&2; exit 2 ;; esac
[ "$(df --output=pcent . | tail -1 | tr -dc 0-9)" -lt 90 ] || { echo "디스크 90% 이상 — 중단" >&2; exit 1; }
W=.repro/$(date +%Y%m%d-%H%M%S)-$T; mkdir -p "$W"; echo "작업 폴더: $W"
# 확인용 이미지는 매번 새로 만드는 일회용 — 끝나면 이미지와 그 빌드 캐시를 지운다(지우지 않으면 실행마다 약 1GB 씩 쌓인다).
# 캐시는 우리 설계도에만 있는 snapshot.ubuntu.com 단계 중 «되찾을 수 있는»(어떤 이미지도 쓰지 않는) 것만 지운다.
# `docker builder prune --filter id=` 는 이 캐시를 지우지 못하므로 `docker buildx prune` 을 쓴다.
cleanup() {
  docker rmi "$IMG" >/dev/null 2>&1 || true
  docker buildx du --verbose 2>/dev/null | awk '/^ID:/{id=$2} /^Reclaimable:/{r=$2} /^Description:/{d=$0} /^Size:/{if (r=="true" && d ~ /snapshot\.ubuntu\.com\/ubuntu\//) print id}' \
    | while read -r id; do docker buildx prune -f --filter "id=$id" >/dev/null 2>&1 || true; done
}
trap cleanup EXIT

echo "1) 빌드 이미지를 설계도로 새로 만든다(캐시 없이) — $DF"
docker build -q --no-cache -t "$IMG" -f "$DF" docker >/dev/null
docker run --rm --network none "$IMG" dpkg-query -W -f '${Package}:${Architecture}=${Version}\n' | sort > "$W/toolchain.lock"
diff -u "$LOCK" "$W/toolchain.lock" > "$W/toolchain.diff" \
  || { echo "✗ 새로 만든 이미지의 패키지가 잠금 파일과 다르다 — $W/toolchain.diff" >&2; exit 1; }
echo "   ✓ 패키지 $(wc -l < "$W/toolchain.lock")개 — 잠금 파일과 같다"

build() { # $1=이름 → $W/$1/{rel,dist}
  echo "2) 빌드 $1 — 캐시 없이 처음부터 ($(date +%T))"
  if [ "$T" = linux ]; then
    OUT="$W/$1/rel" IMG="$IMG" CCACHE=0 tools/build_release.sh > "$W/$1/build.log" 2>&1 || { echo "✗ 빌드 실패 — $W/$1/build.log" >&2; exit 1; }
    REL="$W/$1/rel" DIST="$W/$1/dist" IMG="$IMG" tools/release.sh > "$W/$1/release.log" 2>&1 || { echo "✗ 묶음 실패 — $W/$1/release.log" >&2; exit 1; }
  elif [ "$T" != windows ]; then   # macOS: depends 도 처음부터(새 폴더)
    OUT="$W/$1/rel" IMG="$IMG" CCACHE=0 tools/build_mac.sh "$MA" > "$W/$1/build.log" 2>&1 || { echo "✗ 빌드 실패 — $W/$1/build.log" >&2; exit 1; }
    MAC="$W/$1/rel" DIST="$W/$1/dist" IMG="$IMG" tools/release_mac.sh "$MA" > "$W/$1/release.log" 2>&1 || { echo "✗ 묶음 실패 — $W/$1/release.log" >&2; exit 1; }
  else  # depends(라이브러리)도 처음부터 — 새 폴더라 build_win.sh 가 다시 만든다
    OUT="$W/$1/rel" IMG="$IMG" CCACHE=0 tools/build_win.sh > "$W/$1/build.log" 2>&1 || { echo "✗ 빌드 실패 — $W/$1/build.log" >&2; exit 1; }
    WIN="$W/$1/rel" DIST="$W/$1/dist" IMG="$IMG" tools/release_win.sh > "$W/$1/release.log" 2>&1 || { echo "✗ 묶음 실패 — $W/$1/release.log" >&2; exit 1; }
  fi
  { for f in $FILES; do echo "$(sha256sum "$W/$1/rel/$f" | cut -d' ' -f1) $f"; done
    (cd "$W/$1/dist" && sha256sum quagentum-*."$EXT"); } > "$W/$1/SUMS"
}
mkdir -p "$W/a" "$W/b"
if [ "$MODE" = twice ]; then
  build a; build b
  if diff -u "$W/a/SUMS" "$W/b/SUMS" > "$W/sums.diff"; then echo "✓ 두 번 빌드($T) — 바이너리 4개·묶음 모두 같은 해시"; cat "$W/a/SUMS"; exit 0; fi
  echo "✗ 해시가 다르다 — $W/sums.diff" >&2; cat "$W/sums.diff" >&2; exit 1
fi
# against: 기록에 적힌 시각·판으로 맞춘다(소스 커밋은 맨 앞에서 이미 확인했다)
# 묶음 이름의 판·시각을 기록대로 — release*.sh 가 환경에서 읽는다(명령 앞 ${X:+X=…} 는 대입이 아니라 명령 이름이 되므로 export)
N=$(want name); VER=${N#quagentum-}; VER=${VER%-$ARCH}; SOURCE_DATE_EPOCH=$(want source_date_epoch); export VER SOURCE_DATE_EPOCH
build a; BAD=0
for f in $FILES; do g=$(sed -n "s#^input_sha256 $f=##p" "$BI"); h=$(awk -v f="$f" '$2==f{print $1}' "$W/a/SUMS")
  [ -n "$g" ] && [ "$g" = "$h" ] && echo "   ✓ $f" || { echo "   ✗ $f 기록 ${g:-(없음)} · 이번 $h"; BAD=1; }; done
g=$(want bundle_sha256); h=$(awk -v f="$N.$EXT" '$2==f{print $1}' "$W/a/SUMS")
[ -n "$g" ] && [ "$g" = "$h" ] && echo "   ✓ $N.$EXT" || { echo "   ✗ $N.$EXT 기록 ${g:-(없음)} · 이번 ${h:-(없음)}"; BAD=1; }
[ "$BAD" = 0 ] && echo "✓ 기록과 같은 바이트 — 이 묶음은 이 소스에서 나왔다" || { echo "✗ 기록과 다르다" >&2; exit 1; }
