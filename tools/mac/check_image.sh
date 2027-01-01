#!/bin/bash
# 맥 빌드 이미지 준비 + 잠금 대조 — tools/mac/check_image.sh <이미지:태그>
# 빌드(build_mac.sh)와 묶음(release_mac.sh) 둘 다 쓴다: 어느 단계든 docker/mac-toolchain.lock 과 다른 도구로는 진행하지 않는다.
# 실패를 삼키지 않는다 — 이미지를 못 만들거나 못 불러오면 그 오류로 멈춘다.
set -euo pipefail; cd "$(dirname "$0")/../.."
IMG=${1:?이미지:태그}
tools/ensure_image.sh "$IMG"
got=$(docker run --rm --network none "$IMG" dpkg-query -W -f '${Package}:${Architecture}=${Version}\n' | sort)
[ -n "$got" ] || { echo "✗ 이미지 $IMG 의 패키지 목록을 읽지 못했다" >&2; exit 1; }
diff -q <(printf '%s\n' "$got") docker/mac-toolchain.lock >/dev/null \
 || { echo "✗ 이미지 $IMG 의 패키지가 docker/mac-toolchain.lock 과 다르다 — docker build --no-cache -t $IMG -f docker/Dockerfile.mac docker 로 다시 만든다" >&2; exit 1; }
