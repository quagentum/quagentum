#!/usr/bin/env bash
# Windows 묶음을 Wine 컨테이너에서 실제로 돌려 본다(망 없음). 사용: tests/win_wine_test.sh [windows.zip] [linux.tar.gz]
set -euo pipefail
cd "$(dirname "$0")/.."
WZ=${1:-$(ls -t dist/quagentum-*-windows-x86_64.zip | head -1)}
LZ=${2:-$(ls -t dist/quagentum-*-linux-x86_64.tar.gz | head -1)}
docker image inspect quagentum-wine:1 >/dev/null 2>&1 || docker build -q -t quagentum-wine:1 -f docker/Dockerfile.wine docker >/dev/null
echo "windows: $WZ"; echo "linux:   $LZ"
docker run --rm --name quagentum-wine-test --network none --cpus 2 --memory 3g --memory-swap 4g --cpu-shares 256 \
  -v "$PWD/$WZ:/in/bundle.zip:ro" -v "$PWD/$LZ:/in/linux.tar.gz:ro" -v "$PWD/tests/win/inside.sh:/in/inside.sh:ro" -v "$PWD/tests/win/ctrlc.mjs:/in/ctrlc.mjs:ro" \
  quagentum-wine:1 bash /in/inside.sh
