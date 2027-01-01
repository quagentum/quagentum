#!/bin/bash
# 원본 단위 시험 전체 + 우리 시험(lab_tests)
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} BUILD=${LAB_BUILD:-build-q}
tools/ensure_image.sh quagentum-build:1
mkdir -p "$BUILD/Testing"; docker run --rm --name quagentum-unit --network none --cpus 2 --memory 1800m --memory-swap 2600m --cpu-shares 256 --user 10777:10777 -e HOME=/tmp \
 -v "$PWD/$SRC:/src:ro" -v "$PWD/$BUILD:/build:ro" --tmpfs /tmp:size=2g,exec,uid=10777 --tmpfs /build/Testing:size=50m,uid=10777 quagentum-build:1 bash -c 'cd /tmp && ctest --test-dir /build -j2 --output-on-failure --timeout 1800'
