#!/bin/bash
# 출시 값을 «확정» 한 빌드는 -allowprelaunch 없이 그 망으로 시작한다 — 시험 빌드에서만.
# 운영 소스(node)·정본(launch/qgtm-launch.json)은 건드리지 않는다: 복사본 소스·별도 JSON·별도 빌드 폴더를 쓰고 끝나면 지운다.
# 첫 블록은 가장 쉬운 난이도(powLimit)로 만든다 — 해시 수십 번이라 채굴이 아니다(빌드 서버에서는 채굴하지 않는다).
set -euo pipefail; cd "$(dirname "$0")/.."
# 폴더는 이번 실행이 새로 만든 고유 이름만 쓰고, 그것만 지운다(다른 작업물·동시 실행을 건드리지 않는다).
# build.sh 가 저장소 아래 상대 경로를 받으므로 저장소 바로 아래에 만든다.
S=$(basename "$(mktemp -d "$PWD/build-src-frz.XXXXXX")") B=$(basename "$(mktemp -d "$PWD/build-frz.XXXXXX")") J=$(mktemp -d)/launch.json
cleanup() { rm -rf -- "$PWD/$S" "$PWD/$B" "$(dirname "$J")"; }
trap cleanup EXIT
rsync -a --exclude .git "${LAB_SRC:-node}/" "$S/"
cp launch/qgtm-launch.json "$J"; before=$(sha256sum launch/qgtm-launch.json "${LAB_SRC:-node}/src/kernel/qgtm_launch.inc")
TIP=$(tests/btc_tip.sh) || { echo "비트코인 최신 블록을 못 받아 확정 빌드 시험을 할 수 없음"; exit 1; }; read -r BH BX <<<"$TIP"   # 실제 최신 블록: 시작은 2~3시간 뒤
LAUNCH_JSON=$J LAB_SRC=$S python3 -B tools/launch_freeze.py freeze test --anchor-height "$BH" --anchor-header "$BX" --bits 2003ffff --hps 0.5 --public-roots
LAUNCH_JSON=$J LAB_SRC=$S python3 -B tools/launch_freeze.py check
HASH=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['test']['hash'])" "$J")
[ "$before" = "$(sha256sum launch/qgtm-launch.json "${LAB_SRC:-node}/src/kernel/qgtm_launch.inc")" ] || { echo "정본이 바뀜"; exit 1; }
LAUNCH_JSON=$J LAB_SRC=$S LAB_BUILD=$B tools/build.sh bitcoind bitcoin-cli > /dev/null
GOT=$(docker run --rm --name "quagentum-frozen-$$" --network none --cpus 2 --memory 1800m --cap-drop ALL --security-opt no-new-privileges --user 10777:10777 \
 -v "$PWD/$B/bin:/b:ro" --tmpfs /data:size=200m,uid=10777,mode=700 quagentum-run:1 bash -c '
set -e; D=/data/t; mkdir -p $D; C="/b/bitcoin-cli -chain=qgtmtest -datadir=$D -rpcwait -rpcwaittimeout=90"
/b/bitcoind -chain=qgtmtest -datadir=$D -listen=0 -dnsseed=0 -fixedseeds=0 -rxcaches=1 -rxthreads=1 -dbcache=8 -printtoconsole=0 &
P=$!
h=$($C getblockhash 0); c=$($C getblockchaininfo | grep -o "\"chain\": \"[a-z]*\"")
$C stop >/dev/null; wait $P
if /b/bitcoind -chain=qgtm -datadir=$D -listen=0 -printtoconsole=0 2>/tmp/e; then echo "qgtm_started"; exit 1; fi
grep -q "not final" /tmp/e
echo "$h $c"')
echo "노드: $GOT"
[[ "$GOT" == "$HASH \"chain\": \"qgtmtest\"" ]] || { echo "확정 빌드 시험 실패: 기대 $HASH"; exit 1; }
echo "확정 빌드 시험 통과: qgtmtest 가 -allowprelaunch 없이 첫 블록 ${HASH:0:16} 로 시작, qgtm 는 여전히 거부"
