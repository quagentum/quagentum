#!/bin/bash
# 양자 내성 코드 퍼징(libFuzzer + ASan + UBSan). fuzz.sh [초]  — 두 대상을 차례로, 인터넷 없이, CPU 1개
set -euo pipefail; cd "$(dirname "$0")/.."; SEC=${1:-600}; S=${LAB_SRC:-node}; mkdir -p build-fuzz ccache results/fuzz && chmod 777 results/fuzz
docker run --rm --name quagentum-fuzz-build --network none --cpus 2 --memory 2500m --memory-swap 4g --cpu-shares 256 -v "$PWD/$S:/src:ro" -v "$PWD/build-fuzz:/build" -v "$PWD/ccache:/ccache" quagentum-fuzz:1 bash -ec '
git config --global --add safe.directory /src
[ -f /build/build.ninja ] || cmake -S /src -B /build -G Ninja -DENABLE_IPC=OFF -DENABLE_WALLET=OFF -DBUILD_FOR_FUZZING=ON -DSANITIZERS=fuzzer,address,undefined -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_CXX_FLAGS_RELWITHDEBINFO="-O1 -gline-tables-only" -DCMAKE_C_FLAGS_RELWITHDEBINFO="-O1 -gline-tables-only"
cmake --build /build -j2 --target fuzz'
docker run --rm --network none -v "$PWD/build-fuzz:/build:ro" quagentum-fuzz:1 bash -c 'nm -C /build/lib/libquagentum_pqsig.a | grep -q __asan_report' || { echo "서명 라이브러리에 메모리 검사가 안 들어갔음"; exit 1; }
for t in ${FUZZ_TARGETS:-pqsig_verify p2mr_script work_subsidy}; do
  mkdir -p "results/fuzz/$t" && chmod 777 "results/fuzz/$t"
  [ "$t" = pqsig_verify ] && python3 -B tests/fuzz_seeds.py "results/fuzz/$t"
  docker run --rm --name quagentum-fuzz --network none --cpus 1 --memory 1500m --cpu-shares 256 --cap-drop ALL --user 10777 -e HOME=/tmp -e FUZZ="$t" -e UBSAN_OPTIONS=suppressions=/src/test/sanitizer_suppressions/ubsan:print_stacktrace=1:halt_on_error=1 \
    --tmpfs /tmp:size=200m,uid=10777 -v "$PWD/$S:/src:ro" -v "$PWD/build-fuzz:/build:ro" -v "$PWD/results/fuzz/$t:/c" quagentum-fuzz:1 /build/bin/fuzz -max_total_time="$SEC" -max_len=20000 -artifact_prefix=/c/crash- -print_final_stats=1 /c 2>&1 | tee "results/fuzz-$t.log" | grep -E 'INITED|DONE|ERROR|SUMMARY|Assertion|^Done|slowest|peak'
done
