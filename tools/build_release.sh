#!/bin/bash
# 배포 묶음용 바이너리: Ubuntu 22.04(glibc 2.35)에서 빌드해 22.04·Debian 12 이상에서 돌게 한다.
# 결과: build-rel/bin/{bitcoind,bitcoin-cli,quagentum-pq}, build-rel/lib/libwork.so. 인터넷 없이, CPU 우선순위 낮게.
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} OUT=${OUT:-build-rel} IMG=${IMG:-quagentum-release:2}
SRC=$(realpath -m "$SRC") OUT=$(realpath -m "$OUT")   # 절대·상대 경로 모두(상대는 저장소 루트 기준)
# 재현 가능한 빌드: 컴파일러·라이브러리는 docker/release-toolchain.lock 과 똑같아야 한다. 다르면 빌드하지 않는다
# (다른 도구로 만든 바이너리는 해시가 달라 «재현됨»을 말할 수 없다). 이미지는 docker/Dockerfile.release 로 만든다.
tools/ensure_image.sh "$IMG"   # 없으면 보관본에서 불러오거나 docker/ 설계도로 만든다
docker run --rm --network none "$IMG" dpkg-query -W -f '${Package}:${Architecture}=${Version}\n' | sort | diff -q - docker/release-toolchain.lock >/dev/null \
 || { echo "빌드 이미지 $IMG 의 패키지가 docker/release-toolchain.lock 과 다르다 — docker build -t $IMG -f docker/Dockerfile.release docker 로 다시 만든다" >&2; exit 1; }
# CCACHE=0: 재현 확인용 — 캐시 없이 처음부터(캐시는 결과를 바꾸지 않아야 하지만 «캐시 덕분에 같았다»는 의심을 남기지 않는다).
CC_MNT=(-v "$PWD/ccache-rel:/ccache") CC_FLAGS="-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache"
[ "${CCACHE:-1}" = 0 ] && { CC_MNT=(); CC_FLAGS=""; }
mkdir -p "$OUT/lib" ccache-rel
[ "$(df --output=pcent / | tail -1 | tr -dc 0-9)" -lt 90 ] || { echo "디스크 90% 이상 — 중단"; exit 1; }
docker run --rm --name quagentum-release --network none --cpus "${CPUS:-2}" --memory 2g --memory-swap 4g --cpu-shares 256 \
 -v "$SRC:/src:ro" -v "$OUT:/build" "${CC_MNT[@]}" -v "$PWD/miner:/m:ro" "$IMG" bash -c '
set -e; git config --global --add safe.directory /src
F="-static-libstdc++ -static-libgcc"
[ -f /build/build.ninja ] || cmake -S /src -B /build -G Ninja -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_EXE_LINKER_FLAGS="$F" -DCMAKE_SHARED_LINKER_FLAGS="$F" '"$CC_FLAGS"' >/dev/null
cmake --build /build -j'"${JOBS:-2}"' --target bitcoind bitcoin-cli quagentum-pq
cmake -S /src/src/crypto/rx -B /tmp/rx -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build /tmp/rx -j2 >/dev/null
$CXX -O2 -std=c++17 -fPIC -shared -I/src/src/crypto/rx/src /m/worklib.cpp /tmp/rx/librandomx.a -o /build/lib/libwork.so -pthread $F'
for f in "$OUT"/bin/bitcoind "$OUT"/bin/bitcoin-cli "$OUT"/bin/quagentum-pq "$OUT"/lib/libwork.so; do
  readelf -lW "$f" | awk '/GNU_STACK/{print $7}' | grep -qx RW || { echo "$f: 실행 가능한 스택(GNU_STACK)이 켜져 있다" >&2; exit 1; }
  printf '%s glibc<=%s libstdc++:%s\n' "$f" "$(objdump -T "$f" | grep -oE 'GLIBC_[0-9.]+' | sort -Vu | tail -1)" "$(ldd "$f" | grep -c 'libstdc++' || true)"
done
