#!/bin/bash
# Windows 화면 지갑(bitcoin-qt.exe). 배포용 재현 빌드(tools/build_win.sh)와 폴더·의존 묶음을 나눈다 — 그쪽 해시를 흔들지 않는다.
# 결과: build-winqt/bin/bitcoin-qt.exe (Qt 정적 링크, 바깥 DLL 은 Windows 기본 DLL 만)
# 1단계 depends(Qt 포함)는 공개 원본을 내려받는다(비트코인 코어가 고정한 해시로 검사). 2단계 빌드는 인터넷 없이.
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} OUT=${OUT:-build-winqt}
SRC=$(realpath -m "$SRC") OUT=$(realpath -m "$OUT")   # 절대·상대 경로 모두(상대는 저장소 루트 기준)
for v in "${JOBS:-2}"; do [[ "$v" =~ ^[1-9][0-9]?$ ]] || { echo "JOBS must be a number from 1 to 99" >&2; exit 2; }; done
mkdir -p "$OUT"/{bin,dep} ccache-winqt
df -B1 --output=used,avail / | tail -1 | awk '{exit !(100*$1/($1+$2) < 90)}' || { echo "디스크 90% 이상 — 중단"; exit 1; }
IMG=${IMG:-quagentum-win:2}
tools/ensure_image.sh "$IMG"
docker run --rm --network none "$IMG" dpkg-query -W -f '${Package}:${Architecture}=${Version}\n' | sort | diff -q - docker/win-toolchain.lock >/dev/null \
 || { echo "빌드 이미지 $IMG 의 패키지가 docker/win-toolchain.lock 과 다르다" >&2; exit 1; }
LIM=(--cpus "${CPUS:-2}" --memory 3g --memory-swap 5g --cpu-shares 256)
H=x86_64-w64-mingw32

# 1) depends(Qt·QR 포함). 같은 경로(/work-dep)에 붙인다 — depends 는 만든 경로를 toolchain 파일에 적는다
[ -f "$OUT/dep/$H/toolchain.cmake" ] || docker run --rm --name quagentum-winqt-dep "${LIM[@]}" \
  -v "$SRC/depends:/srcdep:ro" -v "$OUT/dep:/work-dep" "$IMG" bash -c "
set -e; cp -a /srcdep/. /work-dep/
make -C /work-dep HOST=$H NO_ZMQ=1 NO_USDT=1 NO_IPC=1 -j${JOBS:-2} >/work-dep/build.log 2>&1 || { tail -40 /work-dep/build.log; exit 1; }"

# 2) 화면 지갑 (네트워크 차단)
docker run --rm --name quagentum-winqt-build --network none "${LIM[@]}" \
  -v "$SRC:/src:ro" -v "$OUT:/out" -v "$OUT/dep:/work-dep:ro" -v "$PWD/ccache-winqt:/ccache" -e CCACHE_DIR=/ccache "$IMG" bash -c "
set -e; git config --global --add safe.directory /src
[ -f /out/obj/build.ninja ] || cmake -S /src -B /out/obj -G Ninja --toolchain /work-dep/$H/toolchain.cmake -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF \
  -DBUILD_TESTS=OFF -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF -DBUILD_GUI=ON -DWITH_ZMQ=OFF -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache >/dev/null
cmake --build /out/obj -j${JOBS:-2} --target bitcoinqt_autogen   # .ui 변경이 한 번에 반영되게(tools/build.sh 와 같은 이유)
cmake --build /out/obj -j${JOBS:-2} --target bitcoin-qt
cp /out/obj/bin/bitcoin-qt.exe /out/bin/ && $H-strip /out/bin/bitcoin-qt.exe"

OK='^(KERNEL32|ADVAPI32|WS2_32|USER32|SHELL32|IPHLPAPI|BCRYPT|CRYPT32|SHLWAPI|OLE32|OLEAUT32|RPCRT4|msvcrt|ucrtbase|api-ms-win-.*|ntdll|WINMM|SECUR32|DBGHELP|PSAPI|USERENV|MSWSOCK|GDI32|IMM32|COMDLG32|WINSPOOL\.DRV|UXTHEME|DWMAPI|NETAPI32|VERSION|WTSAPI32|MPR|SETUPAPI|D3D11|D3D12|DXGI|D3D9|DWRITE|SHCORE|AUTHZ|USP10|COMCTL32|AUTHZ|CFGMGR32)(\.dll)?$'
f="$OUT/bin/bitcoin-qt.exe"
deps=$(objdump -p "$f" | awk '/DLL Name:/ {print $3}' | sort -u)
bad=$(printf '%s\n' "$deps" | grep -viE "$OK" || true)
printf '%s  %s  %s\n' "$f" "$(du -h "$f" | cut -f1)" "${bad:+추가 DLL 필요: $bad}"
[ -z "$bad" ] || exit 1
