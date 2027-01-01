#!/bin/bash
# 통합 시험. 인터넷 없는 컨테이너, 시험 데이터는 끝나면 지운다.
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results && chmod 777 results
tools/ensure_image.sh quagentum-run:1   # 없으면 docker/Dockerfile.run 으로 만든다
docker run --rm --name "quagentum-test${LANE:+-$LANE}" --network none --cpus 2 --memory 1800m --memory-swap 2600m --cpu-shares 256 --cap-drop ALL --security-opt no-new-privileges \
 -e PQ_ONLY="${PQ_ONLY:-}" -e LAB_SRC="${LAB_SRC:-node}" -e LAB_BUILD="${LAB_BUILD:-build-q}" -v "$PWD:/opt/quagentum:ro" -v "$PWD/results:/opt/quagentum/results" --tmpfs /data:size=600m,uid=10777,mode=700 --tmpfs /small:size=3m,uid=10777,mode=700 quagentum-run:1 python3 -B "/opt/quagentum/tests/${1:-itest.py}"
