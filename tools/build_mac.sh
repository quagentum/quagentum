#!/bin/bash
# macOS 배포용 바이너리 (교차 빌드 — 맥 장비 없이 리눅스 docker 에서)
#   tools/build_mac.sh x86_64   # 인텔 맥
#   tools/build_mac.sh arm64    # 애플 실리콘 맥
# 결과: build-mac-<arch>/bin/{bitcoind,bitcoin-cli,quagentum-pq}, build-mac-<arch>/lib/libwork.so (Mach-O dylib — 이름은 리눅스와 같게 둬
#       tools/worklib.py 가 그대로 연다. macOS dlopen 은 확장자를 보지 않는다)
# Apple SDK: Xcode 26.1.1 에서 contrib/macdeploy/gen-sdk.py 로 뽑은 것(재배포 금지 — 이미지·묶음에 넣지 않고 읽기 전용으로만 붙인다).
#   위치는 환경변수 MAC_SDK_PATH 또는 저장소 루트의 .mac-sdk 파일(한 줄, 추적하지 않음)이 가리키는 폴더 아래 Xcode-26.1.1-17B100-extracted-SDK-with-libcxx-headers/.
# 1단계 depends 는 공개 원본을 내려받는다(비트코인 코어가 고정한 해시로 검사). 2단계 빌드는 인터넷 없이.
set -euo pipefail; cd "$(dirname "$0")/.."
A=${1:-}; case "$A" in x86_64|arm64) ;; *) sed -n '2,4p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;; esac
SRC=${LAB_SRC:-node} OUT=${OUT:-build-mac-$A} H=$A-apple-darwin
# 절대·상대 경로 모두 받는다 — 상대는 저장소 루트 기준
SRC=$(realpath -m "$SRC") OUT=$(realpath -m "$OUT")
SDKP=${MAC_SDK_PATH:-$(cat .mac-sdk 2>/dev/null || true)} SDKN=Xcode-26.1.1-17B100-extracted-SDK-with-libcxx-headers
[ -n "$SDKP" ] && SDKP=$(realpath -m "$SDKP") && [ -d "$SDKP/$SDKN/usr/include" ] || { echo "Apple SDK 가 없다: $SDKP/$SDKN (contrib/macdeploy/README.md 로 뽑는다)" >&2; exit 2; }
for v in "${JOBS:-1}"; do [[ "$v" =~ ^[1-9][0-9]?$ ]] || { echo "JOBS must be a number from 1 to 99" >&2; exit 2; }; done
mkdir -p "$OUT"/{bin,lib,dep} ccache-mac
df -B1 --output=used,avail / | tail -1 | awk '{exit !(100*$1/($1+$2) < 90)}' || { echo "디스크 90% 이상 — 중단"; exit 1; }
IMG=${IMG:-quagentum-mac:1}
# 이미지 준비·잠금 대조(실패를 삼키지 않는다) — 교차 컴파일러·도구는 docker/mac-toolchain.lock 과 똑같아야 한다
tools/mac/check_image.sh "$IMG"
# Apple SDK 내용 확인: 폴더 이름만이 아니라 내용 지문을 기대값과 대조하고, 그 값을 결과 폴더에 남긴다(release_mac 이 .buildinfo 에 적는다)
python3 -I tools/mac/sdk_digest.py "$SDKP/$SDKN" --check > "$OUT/sdk.digest"
SDE=$(git -C "$SRC" log -1 --format=%ct HEAD); [[ "$SDE" =~ ^[0-9]+$ ]] || { echo "SOURCE_DATE_EPOCH 가 숫자가 아니다" >&2; exit 2; }
CC_MNT=(-v "$PWD/ccache-mac:/ccache") CC_FLAGS="-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache"
[ "${CCACHE:-1}" = 0 ] && { CC_MNT=(); CC_FLAGS=""; }
LIM=(--cpus "${CPUS:-2}" --memory 3g --memory-swap 5g --cpu-shares 256 -e SOURCE_DATE_EPOCH="$SDE")
# 애플 실리콘은 서명 없는 실행 파일을 커널이 바로 죽인다(Killed: 9). depends 는 비결정성 때문에 ad-hoc 서명을 끄므로(-no_adhoc_codesign)
# arm64 에서만 링커에 ad-hoc 서명을 다시 켠다 — lld 는 뒤에 온 쪽을 따른다. 결정성은 repro 두 번 빌드로 확인한다.
SIGN=""; [ "$A" = arm64 ] && SIGN="-Wl,-adhoc_codesign"

# 1) depends — 두 단계 모두 같은 경로(/work-dep)·같은 SDK 경로(/sdk)에 붙인다(toolchain 파일에 경로가 적힌다)
[ -f "$OUT/dep/$H/toolchain.cmake" ] || docker run --rm --name quagentum-mac-dep-$A "${LIM[@]}" \
  -v "$SRC/depends:/srcdep:ro" -v "$OUT/dep:/work-dep" -v "$SDKP:/sdk:ro" "$IMG" bash -c "
set -e; cp -a /srcdep/. /work-dep/
make -C /work-dep HOST=$H SDK_PATH=/sdk NO_QT=1 NO_ZMQ=1 NO_USDT=1 NO_IPC=1 NO_QR=1 -j${JOBS:-2} >/dev/null"

# 2) 노드·CLI·서명 도구 (네트워크 차단) · 3) 채굴 라이브러리 RandomX + worklib → libwork.so(dylib)
docker run --rm --name quagentum-mac-build-$A --network none "${LIM[@]}" \
  -v "$SRC:/src:ro" -v "$OUT:/out" -v "$OUT/dep:/work-dep:ro" -v "$SDKP:/sdk:ro" "${CC_MNT[@]}" -v "$PWD/miner:/m:ro" "$IMG" bash -c "
set -e; git config --global --add safe.directory /src
[ -f /out/obj/build.ninja ] || cmake -S /src -B /out/obj -G Ninja --toolchain /work-dep/$H/toolchain.cmake -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF \
  -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF -DBUILD_GUI=OFF -DWITH_ZMQ=OFF -DCMAKE_BUILD_TYPE=Release \
  ${SIGN:+-DAPPEND_LDFLAGS=$SIGN} $CC_FLAGS >/dev/null
cmake --build /out/obj -j${JOBS:-1} --target bitcoind bitcoin-cli quagentum-pq
cp /out/obj/bin/bitcoind /out/obj/bin/bitcoin-cli /out/obj/bin/quagentum-pq /out/bin/
cmake -S /src/src/crypto/rx -B /tmp/rx -G Ninja --toolchain /work-dep/$H/toolchain.cmake -DARCH=default -DCMAKE_BUILD_TYPE=Release >/dev/null
cmake --build /tmp/rx -j2
mkdir -p /tmp/wl && cat > /tmp/wl/CMakeLists.txt <<'CM'
cmake_minimum_required(VERSION 3.22)
project(work CXX C)
add_library(work SHARED /m/worklib.cpp)
target_include_directories(work PRIVATE /src/src/crypto/rx/src)
target_link_libraries(work PRIVATE /tmp/rx/librandomx.a)
set_target_properties(work PROPERTIES CXX_STANDARD 17 SUFFIX .so INSTALL_NAME_DIR "@rpath" BUILD_WITH_INSTALL_NAME_DIR ON)
${SIGN:+target_link_options(work PRIVATE $SIGN)}
CM
cmake -S /tmp/wl -B /tmp/wl/b -G Ninja --toolchain /work-dep/$H/toolchain.cmake -DCMAKE_BUILD_TYPE=Release >/dev/null   # 서명 옵션은 위 target_link_options 로 «덧붙인다» — CMAKE_SHARED_LINKER_FLAGS 로 주면 툴체인의 -fuse-ld=lld 를 덮어 리눅스 ld 가 불린다
cmake --build /tmp/wl/b
cp /tmp/wl/b/libwork.so /out/lib/libwork.so
# arm64: 서명 뒤 strip 이 파일을 바꾼다 — llvm-strip 은 ad-hoc 서명을 다시 계산한다(LLVM 15+). 실제로 맞는지는 verify_macho(check_sig)가 잰다
llvm-strip /out/bin/bitcoind /out/bin/bitcoin-cli /out/bin/quagentum-pq; llvm-strip -x /out/lib/libwork.so"

# 확인(대상 CPU·minos 14.0·바깥 라이브러리·arm64 서명 유효) — release_mac.sh 도 같은 검사를 다시 돈다
tools/mac/verify_macho.sh "$A" "$OUT" "$IMG"
exit 0
