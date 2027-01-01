#!/bin/bash
# electrs 연동 시험 실행기 — 인터넷 없는 컨테이너 하나에서 노드·electrs·시험을 함께 돌린다(tests/run.sh 와 같은 상한·권한).
# 실행 이미지는 docker/Dockerfile.electrs-run(trixie: electrs 가 링크한 rocksdb 9.10). electrs 는 electrs-bin/electrs.
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results && chmod 777 results
[ -x electrs-bin/electrs ] || { echo "electrs 빌드가 없다 — docs/ELECTRS.md 의 빌드 명령 먼저"; exit 2; }
docker run --rm --name quagentum-electrs-test --network none --cpus 2 --memory 1800m --memory-swap 2600m --cpu-shares 256 --cap-drop ALL --security-opt no-new-privileges \
 -e LAB_BUILD="${LAB_BUILD:-build-q}" -v "$PWD:/opt/quagentum:ro" -v "$PWD/results:/opt/quagentum/results" --tmpfs /data:size=800m,uid=10777,mode=700 \
 quagentum-electrs-run:1 python3 -B /opt/quagentum/tests/electrs_test.py
