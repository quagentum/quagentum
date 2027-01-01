#!/bin/bash
# 채굴기·시험 도구용 해시 라이브러리를 노드와 같은 소스로 만든다 → lib/libwork.so
set -euo pipefail; cd "$(dirname "$0")/.."
SRC=$(realpath -m "${1:-${LAB_SRC:-node}}"); mkdir -p lib   # 절대·상대 경로 모두(상대는 저장소 루트 기준)
[ -d "$SRC/src/crypto/rx" ] || { echo "RandomX 소스 없음: $SRC/src/crypto/rx" >&2; exit 1; }
tools/ensure_image.sh quagentum-build:1
docker run --rm --name quagentum-lib --network none --cpus 1.5 --memory 800m -v "$SRC/src/crypto/rx:/rx:ro" -v "$PWD/miner:/m:ro" -v "$PWD/lib:/out" quagentum-build:1 bash -c '
cmake -S /rx -B /tmp/o -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build /tmp/o -j2 >/dev/null 2>&1 && g++ -O2 -std=c++17 -fPIC -shared -I/rx/src /m/worklib.cpp /tmp/o/librandomx.a -o /out/libwork.so -pthread -Wl,-z,noexecstack'
# RandomX 어셈블리에 .note.GNU-stack 이 없어 링커가 «실행 가능한 스택» 을 요구하는 라이브러리를 만들었다(GNU_STACK RWE).
# 공격면이고, glibc 2.41(Debian trixie 등)은 아예 불러오지 않는다(electrs 시험에서 실측) → 끄고, 다시 켜지면 빌드 실패
readelf -lW lib/libwork.so | awk '/GNU_STACK/{print $7}' | grep -qx RW || { echo "libwork.so: 실행 가능한 스택(GNU_STACK)이 켜져 있다" >&2; exit 1; }
ls -l lib/libwork.so
