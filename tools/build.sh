#!/bin/bash
# 노드 빌드. build.sh [ninja 대상...]  (CPU·메모리 상한 안에서, 인터넷 없이)
# LAB_CMAKE_EXTRA 는 «새 빌드 폴더를 처음 만들 때만» 먹는다(이미 build.ninja 가 있으면 그대로) — 다른 옵션은 다른 LAB_BUILD 로
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node} BUILD=${LAB_BUILD:-build-q}; mkdir -p "$BUILD" ccache
tools/ensure_image.sh "${LAB_IMG:-quagentum-build:1}"   # 없으면 docker/Dockerfile.build 로 만든다
# 아래 출시 값 검사(launch_freeze.py)는 해시 라이브러리 lib/libwork.so 를 쓴다 — 없거나 소스보다 오래되면 먼저 만든다
if [ ! -f lib/libwork.so ] || [ -n "$(find "$SRC/src/crypto/rx" miner/worklib.cpp -newer lib/libwork.so -type f -print -quit)" ]; then
  tools/build_lib.sh "$SRC"
fi
# 출시 값 두 파일(JSON 정본·노드 .inc)이 어긋나면 빌드하지 않는다 — 확정 도구가 둘 사이에서 죽어도 잘못된 짝이 바이너리가 되지 않게.
# (.inc 가 없는 옛 소스 트리는 qgtm 망 자체가 없어 해당 없음)
if [ -f "$SRC/src/kernel/qgtm_launch.inc" ]; then
  LAUNCH_INC="$SRC/src/kernel/qgtm_launch.inc" LAB_SRC="$SRC" python3 -B tools/launch_freeze.py check > /dev/null || { echo "출시 값 JSON 과 $SRC 의 .inc 가 다름 — 빌드 중단(launch_freeze.py write/check)" >&2; exit 1; }
  # 확정된 망이 하나라도 있으면 기준 블록을 공개 탐색기 2곳에 다시 묻는다(헤더에는 높이가 없다). 네트워크가 없으면 빌드하지 않는다.
  if python3 -c 'import json,sys; sys.exit(0 if any(v["final"] for v in json.load(open(sys.argv[1])).values()) else 1)' "${LAUNCH_JSON:-launch/qgtm-launch.json}"; then
    LAUNCH_INC="$SRC/src/kernel/qgtm_launch.inc" LAB_SRC="$SRC" python3 -B tools/launch_freeze.py check --online > /dev/null || { echo "확정된 출시 값의 비트코인 기준 블록을 온라인으로 확인하지 못함 — 빌드 중단(launch_freeze.py check --online)" >&2; exit 1; }
  fi
fi
# 아래 두 값은 컨테이너 안 bash 명령에 들어간다 — CMake 옵션·숫자 모양만 받는다
[[ "${LAB_CMAKE_EXTRA:-}" =~ ^[-A-Za-z0-9_=,.:/\ ]*$ ]] || { echo "LAB_CMAKE_EXTRA 에 허용 안 된 문자" >&2; exit 1; }
[[ "${JOBS:-2}" =~ ^[0-9]{1,3}$ ]] || { echo "JOBS 는 숫자" >&2; exit 1; }
[[ "${LAB_IMG:-quagentum-build:1}" =~ ^quagentum-[a-z0-9]+:[0-9]+$ ]] || { echo "LAB_IMG 는 quagentum-<이름>:<판>" >&2; exit 1; }
[[ "${LAB_CCACHE:-/x}" =~ ^/[-A-Za-z0-9_./]+$ ]] || { echo "LAB_CCACHE 는 절대 경로" >&2; exit 1; }
[ "$(df --output=pcent / | tail -1 | tr -dc 0-9)" -lt 90 ] || { echo "디스크 90% 이상 — 중단"; exit 1; }
docker run --rm --name quagentum-build --network none --cpus "${CPUS:-2}" --memory 2g --memory-swap 4g --cpu-shares 256 \
 -v "$PWD/$SRC:/src:ro" -v "$PWD/$BUILD:/build" -v "${LAB_CCACHE:-$PWD/ccache}:/ccache" ${LAB_IMG:-quagentum-build:1} bash -c '
git config --global --add safe.directory /src
[ -f /build/build.ninja ] || cmake -S /src -B /build -G Ninja -DENABLE_IPC=OFF -DBUILD_BITCOIN_BIN=OFF -DINSTALL_MAN=OFF -DCMAKE_BUILD_TYPE=Release '"${LAB_CMAKE_EXTRA:-}"'
# AUTOUIC 는 ui_*.h 를 «빌드 도중» 다시 만들고, ninja 는 그 전에 «최신» 으로 판정한 오브젝트를 다시 컴파일하지 않는다.
# 그러면 화면(.ui)을 고친 뒤 한 번의 빌드에 반영되지 않으므로, GUI 빌드 폴더에서는 *_autogen 대상을 먼저 끝낸다.
if [ -f /build/build.ninja ] && grep -q "^build bitcoinqt_autogen:" /build/build.ninja; then cmake --build /build -j'"${JOBS:-2}"' --target bitcoinqt_autogen; fi
cmake --build /build -j'"${JOBS:-2}"' ${1:+--target} "$@"' _ "$@"
