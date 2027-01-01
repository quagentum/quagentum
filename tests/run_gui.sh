#!/bin/bash
# 그래픽 지갑 시험. 인터넷 없는 컨테이너(가상 화면), 시험 데이터는 끝나면 지운다. 소스·빌드는 읽기 전용.
#   tests/run_gui.sh tests/qt_wallet_test.py     — 지갑 화면 예행
#   tests/run_gui.sh --unit                     — test_bitcoin-qt (화면 없는 Qt 단위 시험)
#   tests/run_gui.sh --wine tests/qt_wallet_test.py — 같은 예행을 Windows 판(build-winqt/bin/bitcoin-qt.exe)으로, Wine 에서
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results && chmod 777 results
IMG=quagentum-gui:1 B="${LAB_BUILD:-build-gui}" EXE=bitcoin-qt MEM=1800m DSZ=600m
if [ "${1:-}" = "--wine" ]; then shift; IMG=quagentum-winegui:1 B="${LAB_BUILD:-build-winqt}" EXE=bitcoin-qt.exe MEM=2600m DSZ=1200m; fi   # Wine 접두사(~300MB)·Wine 자체 메모리
tools/ensure_image.sh "$IMG"   # 없으면 docker/Dockerfile.<이름> 으로 만든다
[ -f "$B/bin/$EXE" ] || { echo "빌드 먼저: $B/bin/$EXE 없음" >&2; exit 2; }
RUN=(docker run --rm --name "quagentum-gui-test${LANE:+-$LANE}" --network none --cpus 2 --memory "$MEM" --memory-swap 3400m --cpu-shares 256
     --cap-drop ALL --security-opt no-new-privileges --user 10777:10777 -e HOME=/data -e LAB_BUILD="$B" -e LAB_QT_EXE="$EXE"
     -v "$PWD:/opt/quagentum:ro" -v "$PWD/results:/opt/quagentum/results" --tmpfs /data:size=$DSZ,uid=10777,mode=700 --tmpfs /tmp:size=700m,mode=1777 "$IMG")
if [ "${1:-}" = "--unit" ]; then
  "${RUN[@]}" sh -c "cd /data && QT_QPA_PLATFORM=offscreen /opt/quagentum/$B/bin/test_bitcoin-qt"
else
  "${RUN[@]}" python3 -B "/opt/quagentum/${1:?시험 파일}"
fi
