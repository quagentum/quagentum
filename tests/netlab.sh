#!/bin/bash
# 피어 탐색 시험용 실행기. run.sh 와 같은 격리(인터넷 없음, 상한)에서, 컨테이너 자기 네트워크 공간에 주소를 붙일 권한만 더한다.
# 시험 스크립트가 root 로 시작해 lo 에 주소를 붙이고 곧바로 uid 10777 로 내려간다. 호스트 네트워크는 건드리지 않는다.
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results && chmod 777 results
docker run --rm --name quagentum-netlab --network none --user 0 --cpus 2 --memory 1800m --memory-swap 2600m --cpu-shares 256 \
 --cap-drop ALL --cap-add NET_ADMIN --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges \
 --add-host x9.seed.lab.test:11.10.0.1 --add-host x9.seed.lab.test:11.20.0.1 --add-host x9.dead.lab.test:11.30.0.1 \
 -e LAB_BUILD="${LAB_BUILD:-build-q}" -v "$PWD:/opt/quagentum:ro" -v "$PWD/results:/opt/quagentum/results" \
 --tmpfs /data:size=600m,uid=10777,mode=700 quagentum-run:1 python3 -B "/opt/quagentum/tests/${1:-seed_test.py}"
