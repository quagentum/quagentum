#!/bin/bash
# 원본(Bitcoin Core) 기능 시험을 우리 빌드로. 인터넷 없는 컨테이너. 결과·표: docs/FUNCTIONAL_TESTS.md
#   tests/functional.sh            전체 목록(약 30분) — 원본 시험 그대로
#   tests/functional.sh only a.py b.py   고른 시험만(예: 헤더 동기화를 바꾼 뒤)
#   tests/functional.sh adapted    이름(QGTM·.quagentum)·발행 상한(1억 개)만 맞춘 사본으로 그 9개를 다시(단위·폴더·상한·주소 문구)
# 원본 시험은 비트코인 regtest 로 돌아 노드가 -allowupstreamchains 를 요구한다 → functional/bitcoind-wrap
set -euo pipefail; cd "$(dirname "$0")/.."; mkdir -p results/functional
T=${FUNC_TMP:-${TMPDIR:-/tmp}/qgtm-functmp}; mkdir -p "$T"; chmod 1777 "$T"
cp tests/functional/bitcoind-wrap results/functional/bitcoind-wrap
run() { docker run --rm --name quagentum-func --network none --cpus 2 --memory 3g --memory-swap 4g --cpu-shares 256 --cap-drop ALL --security-opt no-new-privileges \
  -e BITCOIND=/res/bitcoind-wrap -v "$PWD/node:/src:ro" -v "$PWD/build-q:/build:ro" -v "$PWD/results/functional:/res" -v "$T:/ftmp" quagentum-build:1 "$@"; }
if [ "${1:-}" = adapted ]; then
  rm -rf "$T/fb"; mkdir -p "$T/fb/test"; cp -r node/test/functional "$T/fb/test/"
  (cd "$T/fb/test/functional" && patch -s -p1 < "$OLDPWD/tests/functional/qgtm-adapt.diff")
  sed 's#^BUILDDIR=.*#BUILDDIR=/ftmp/fb#' build-q/test/config.ini > "$T/fb/test/config.ini"; ln -s /build/bin "$T/fb/bin"
  run python3 /ftmp/fb/test/functional/test_runner.py --jobs 1 --tmpdirprefix /ftmp --combinedlogslen 0 \
    rpc_psbt.py wallet_fundrawtransaction.py interface_bitcoin_cli.py feature_config_args.py \
    mempool_accept.py wallet_listreceivedby.py rpc_rawtransaction.py wallet_send.py rpc_invalid_address_message.py 2>&1 | tee "results/functional/adapted-$(date +%Y%m%d).log" | grep -E '\| (✓|✖|○)'
elif [ "${1:-}" = only ]; then shift
  run python3 /build/test/functional/test_runner.py --jobs 2 --tmpdirprefix /ftmp --cachedir=/ftmp/cache --combinedlogslen 0 "$@" 2>&1 | tee "results/functional/only-$(date +%Y%m%d-%H%M).log" | grep -E '\| (✓|✖|○)|ALL'
else
  run python3 /build/test/functional/test_runner.py --jobs 2 --tmpdirprefix /ftmp --cachedir=/ftmp/cache --combinedlogslen 0 2>&1 | tee "results/functional/run-$(date +%Y%m%d).log" | tail -12
fi
