#!/bin/bash
# ARM64(aarch64) 교차 빌드. 결과 build-arm/bin/{bitcoind,bitcoin-cli,test_bitcoin} — 실행은 qemu-aarch64 (tests/arm_test.sh).
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} OUT=build-arm; mkdir -p "$OUT" ccache-arm
SRC=$(realpath -m "$SRC") OUT=$(realpath -m "$OUT")   # 절대·상대 경로 모두(상대는 저장소 루트 기준)
[[ "${JOBS:-1}" =~ ^[0-9]{1,2}$ ]] || { echo "JOBS 는 숫자" >&2; exit 1; }
[ "$(df --output=pcent / | tail -1 | tr -dc 0-9)" -lt 90 ] || { echo "디스크 90% 이상 — 중단"; exit 1; }
tools/ensure_image.sh quagentum-arm:1   # 없으면 보관본에서 불러오거나 docker/ 설계도로 만든다
docker run --rm --name quagentum-arm-build --network none --cpus "${CPUS:-2}" --memory "${MEM:-1200m}" --memory-swap "${SWAP:-3g}" --cpu-shares 256 \
 -v "$SRC:/src:ro" -v "$OUT:/build" -v "$PWD/ccache-arm:/ccache" quagentum-arm:1 bash -c '
set -e; git config --global --add safe.directory /src
[ -f /build/build.ninja ] || cmake -S /src -B /build -G Ninja -DCMAKE_TOOLCHAIN_FILE=/opt/aarch64.cmake -DBoost_DIR=/usr/lib/x86_64-linux-gnu/cmake/Boost-1.83.0 -Dboost_headers_DIR=/usr/lib/x86_64-linux-gnu/cmake/boost_headers-1.83.0 -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF \
  -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF -DWITH_ZMQ=OFF -DBUILD_GUI=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache >/dev/null
cmake --build /build -j'"${JOBS:-1}"' --target bitcoind bitcoin-cli test_bitcoin
file /build/bin/bitcoind /build/bin/test_bitcoin | sed "s/, BuildID.*//"'
