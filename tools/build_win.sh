#!/bin/bash
# Windows 배포용 바이너리
# 결과: build-win/bin/{bitcoind,bitcoin-cli,quagentum-pq}.exe, build-win/lib/work.dll
# 1단계 depends 는 공개 원본을 내려받는다(비트코인 코어가 고정한 해시로 검사). 2단계 빌드는 인터넷 없이.
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} OUT=${OUT:-build-win}
SRC=$(realpath -m "$SRC") OUT=$(realpath -m "$OUT")   # 절대·상대 경로 모두(상대는 저장소 루트 기준)
# 컨테이너 안 bash -c 문자열에 들어가므로 숫자만 받는다
for v in "${JOBS:-1}"; do [[ "$v" =~ ^[1-9][0-9]?$ ]] || { echo "JOBS must be a number from 1 to 99" >&2; exit 2; }; done
mkdir -p "$OUT"/{bin,lib,dep} ccache-win
# df 의 % 는 올림이라 89.01% 도 90% 로 보인다 — 바이트로 정확히 잰다(기준 90% 는 그대로)
df -B1 --output=used,avail / | tail -1 | awk '{exit !(100*$1/($1+$2) < 90)}' || { echo "디스크 90% 이상 — 중단"; exit 1; }
IMG=${IMG:-quagentum-win:2}
tools/ensure_image.sh "$IMG"   # 보관본에서 불러오거나 docker/Dockerfile.win 으로 만든다 — 실패를 삼키지 않는다
# 재현 가능한 빌드(윈도): 교차 컴파일러·도구는 docker/win-toolchain.lock 과 똑같아야 한다. 다르면 빌드하지 않는다
docker run --rm --network none "$IMG" dpkg-query -W -f '${Package}:${Architecture}=${Version}\n' | sort | diff -q - docker/win-toolchain.lock >/dev/null \
 || { echo "빌드 이미지 $IMG 의 패키지가 docker/win-toolchain.lock 과 다르다 — docker build -t $IMG -f docker/Dockerfile.win docker 로 다시 만든다" >&2; exit 1; }
# Windows 실행 파일(PE) 머리에는 시각이 들어간다 — mingw ld·strip 은 기본으로 «지금»을 적는다(같은 소스도 빌드 시각마다 해시가 달라진다).
# 둘 다 SOURCE_DATE_EPOCH 를 따르므로 노드 소스 커밋 시각으로 고정한다(바깥 사람도 git 에서 같은 값을 얻는다).
# 바깥 SOURCE_DATE_EPOCH 는 보지 않는다 — 그건 묶음(zip) 시각(저장소 커밋)이고, 바이너리 시각은 노드 소스에서만 정해진다.
SDE=$(git -C "$SRC" log -1 --format=%ct HEAD); [[ "$SDE" =~ ^[0-9]+$ ]] || { echo "SOURCE_DATE_EPOCH 가 숫자가 아니다" >&2; exit 2; }
# CCACHE=0: 재현 확인용 — 컴파일 캐시 없이 처음부터
CC_MNT=(-v "$PWD/ccache-win:/ccache") CC_FLAGS="-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache"
[ "${CCACHE:-1}" = 0 ] && { CC_MNT=(); CC_FLAGS=""; }
LIM=(--cpus "${CPUS:-2}" --memory 3g --memory-swap 5g --cpu-shares 256 -e SOURCE_DATE_EPOCH="$SDE")
H=x86_64-w64-mingw32

# 1) depends: 원본 트리는 읽기 전용이므로 depends 만 복사해 그 안에서 만든다
# 두 단계 모두 같은 경로(/work-dep)에 붙인다 — depends 는 만든 경로를 toolchain·pkg-config 파일 안에 적어 둔다
[ -f "$OUT/dep/$H/toolchain.cmake" ] || docker run --rm --name quagentum-win-dep "${LIM[@]}" \
  -v "$SRC/depends:/srcdep:ro" -v "$OUT/dep:/work-dep" "$IMG" bash -c "
set -e; cp -a /srcdep/. /work-dep/
make -C /work-dep HOST=$H NO_QT=1 NO_ZMQ=1 NO_USDT=1 NO_IPC=1 NO_QR=1 -j${JOBS:-2} >/dev/null"

# 2) 노드·CLI·서명 도구 (네트워크 차단)
docker run --rm --name quagentum-win-build --network none "${LIM[@]}" \
  -v "$SRC:/src:ro" -v "$OUT:/out" -v "$OUT/dep:/work-dep:ro" "${CC_MNT[@]}" -v "$PWD/miner:/m:ro" "$IMG" bash -c "
set -e; git config --global --add safe.directory /src
[ -f /out/obj/build.ninja ] || cmake -S /src -B /out/obj -G Ninja --toolchain /work-dep/$H/toolchain.cmake -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF \
  -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF -DBUILD_GUI=OFF -DWITH_ZMQ=OFF -DCMAKE_BUILD_TYPE=Release \
  $CC_FLAGS >/dev/null
cmake --build /out/obj -j${JOBS:-1} --target bitcoind bitcoin-cli quagentum-pq
cp /out/obj/bin/bitcoind.exe /out/obj/bin/bitcoin-cli.exe /out/obj/bin/quagentum-pq.exe /out/bin/
# 3) 채굴 라이브러리: RandomX + worklib → work.dll (gcc 런타임은 정적으로 넣어 DLL 하나로)
cmake -S /src/src/crypto/rx -B /tmp/rx -DCMAKE_SYSTEM_NAME=Windows -DCMAKE_C_COMPILER=$H-gcc-posix -DCMAKE_CXX_COMPILER=$H-g++-posix -DARCH=default -DCMAKE_BUILD_TYPE=Release >/dev/null
cmake --build /tmp/rx -j2 >/dev/null
$H-g++-posix -O2 -std=c++17 -shared -I/src/src/crypto/rx/src /m/worklib.cpp /tmp/rx/librandomx.a -o /out/lib/work.dll -static -static-libgcc -static-libstdc++ -Wl,-Bstatic -lpthread -ladvapi32
$H-strip /out/bin/*.exe /out/lib/work.dll"

# 바깥 DLL 의존이 Windows 기본 DLL 뿐인지 확인한다(받는 PC 에 따로 깔 것이 없어야 한다)
OK='^(KERNEL32|ADVAPI32|WS2_32|USER32|SHELL32|IPHLPAPI|BCRYPT|CRYPT32|SHLWAPI|OLE32|RPCRT4|msvcrt|ucrtbase|api-ms-win-.*|ntdll|WINMM|IPHLPAPI|SECUR32|DBGHELP|PSAPI|USERENV|MSWSOCK)\.dll$'
for f in "$OUT"/bin/*.exe "$OUT"/lib/work.dll; do
  deps=$(objdump -p "$f" | awk '/DLL Name:/ {print $3}' | sort -u)
  bad=$(printf '%s\n' "$deps" | grep -viE "$OK" || true)
  printf '%s  %s  %s\n' "$f" "$(du -h "$f" | cut -f1)" "${bad:+추가 DLL 필요: $bad}"
  [ -z "$bad" ] || exit 1
done
