#!/bin/bash
# ARM64 빌드(build-arm) 를 qemu-aarch64 로 실행해 ① 단위 시험 ② x86 노드와 교차 동기화(tests/arm_sync_test.py).
# 인터넷 없는 컨테이너. 결과 results/arm_unit.log · results/arm_sync_test.json
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results
[ -x build-arm/bin/test_bitcoin ] || { echo "build-arm 없음 — tools/build_arm.sh 먼저" >&2; exit 1; }
tools/ensure_image.sh quagentum-arm:1   # 없으면 보관본에서 불러오거나 docker/ 설계도로 만든다
SUITES=${SUITES:-qgtm_tests,p2mr_pq_tests,pow_tests,crypto_tests,headers_sync_chainwork_tests,validation_tests,script_tests,transaction_tests}
run() { docker run --rm --name "quagentum-arm-$1" --network none --cpus 2 --memory 2500m --memory-swap 3g --cpu-shares 256 --cap-drop ALL --security-opt no-new-privileges \
  --user 10777 -e HOME=/data -v "$PWD:/opt/quagentum:ro" -v "$PWD/results:/opt/quagentum/results" --tmpfs /data:size=900m,uid=10777,mode=700 quagentum-arm:1 "${@:2}"; }
echo "== 단위 시험 (ARM, qemu): $SUITES"
run unit bash -c "file /opt/quagentum/build-arm/bin/test_bitcoin | sed 's/, BuildID.*//'; qemu-aarch64 /opt/quagentum/build-arm/bin/test_bitcoin -t '$SUITES' 2>&1 | tail -5" | tee results/arm_unit.log
grep -q 'No errors detected' results/arm_unit.log || { echo "단위 시험 실패"; exit 1; }
echo "== 교차 동기화 x86 ↔ ARM"
run sync python3 -B /opt/quagentum/tests/arm_sync_test.py
