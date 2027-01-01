#!/bin/bash
# 노드 코드와 별개인 프로그램으로 첫 블록을 다시 만들어 소스에 박힌 값과 비교한다.
set -euo pipefail; cd "$(dirname "$0")/.."; src="${LAB_SRC:-node}/src"; T="quagentum emission test 19/Dec/2026"; S=1797331402
grep -qF "CreateGenesisBlock(\"$T\", CScript() << OP_RETURN, $S, fast ? 0 : 2444, genesis_bits, 4, 0)" "$src/kernel/chainparams.cpp" || { echo "소스의 첫 블록 재료가 다름"; exit 1; }
for x in "1f400000 2444" "207fffff 0"; do set -- $x; o=$(python3 -B tools/genesis.py "$T" "$S" "$1" "$2"); h=$(awk '/^hash/{print $2}' <<<"$o")
 grep -q 'pow_ok True' <<<"$o" && grep -q "$h" "$src/kernel/chainparams.cpp" && echo "일치 $h" || { echo "불일치 $h"; exit 1; }; done
