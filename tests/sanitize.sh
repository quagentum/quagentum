#!/bin/bash
# 단위 시험 전체를 ASan+UBSan 빌드로 돌린다 — 메모리 오류(넘침·해제 후 사용·누수)와 정의되지 않은 동작(부호 넘침·잘못된 시프트)이
# 하나라도 나오면 실패. 일반 빌드(build-q)와 섞이지 않게 build-asan 폴더를 따로 쓴다. 끝나면 결과만 남기고 폴더는 지워도 된다.
set -euo pipefail; cd "$(dirname "$0")/.."; B=${LAB_BUILD:-build-asan}; mkdir -p results
LAB_BUILD=$B LAB_CMAKE_EXTRA="-DSANITIZERS=address,undefined -DBUILD_GUI=OFF -DBUILD_BENCH=OFF -DBUILD_FUZZ_BINARY=OFF" tools/build.sh test_bitcoin unitester object noverify_tests tests exhaustive_tests   # ctest 가 도는 시험 전부 — test_bitcoin 만 만들면 univalue·secp256k1 5개가 «Not Run»
# /build 는 읽기 전용으로 붙인다 — 그 안의 Testing(ctest 기록 자리)에 tmpfs 를 얹으려면 마운트 지점이 «미리» 있어야 한다(없으면 컨테이너가 뜨지 않는다)
mkdir -p "$B/Testing"
# 시험 프로그램이 «오류를 보고만 하고 계속» 하지 않도록 첫 오류에서 멈춘다(halt_on_error). 원본의 억제 목록(test/sanitizer_suppressions)을 쓴다
docker run --rm --name quagentum-asan --network none --cpus 2 --memory 2600m --memory-swap 3600m --cpu-shares 256 --user 10777:10777 -e HOME=/tmp \
 -e ASAN_OPTIONS=detect_leaks=1:detect_stack_use_after_return=1:check_initialization_order=1:strict_init_order=1:halt_on_error=1 \
 -e LSAN_OPTIONS=suppressions=/src/test/sanitizer_suppressions/lsan \
 -e UBSAN_OPTIONS=suppressions=/src/test/sanitizer_suppressions/ubsan:print_stacktrace=1:halt_on_error=1:report_error_type=1 \
 -v "$PWD/node:/src:ro" -v "$PWD/$B:/build:ro" --tmpfs /tmp:size=2g,exec,uid=10777 --tmpfs /build/Testing:size=50m,uid=10777 quagentum-build:1 \
 bash -c 'cd /tmp && ctest --test-dir /build -j2 --output-on-failure --timeout 3600' 2>&1 | tee "results/sanitize-$(date +%Y%m%d).log"
rc=${PIPESTATUS[0]}
# ctest 가 통과라 해도 보고서 줄이 섞였으면 실패로 본다(halt_on_error 를 피해 간 경로 대비)
if grep -qE '^(==[0-9]+==ERROR: |SUMMARY: (Address|Undefined|Leak)Sanitizer)|runtime error:' "results/sanitize-$(date +%Y%m%d).log"; then echo "새니타이저 보고 있음"; exit 1; fi
exit $rc
