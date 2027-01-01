#!/bin/bash
# 업그레이드 예행(tests/upgrade_test.py)의 «이전 판»을 만든다 → build-prev/bin.
# 이전 판 = 지금 노드 소스에서 가장 새로 더한 RPC 패치(DROP_PATCH) 하나만 거꾸로 적용한 것. 그래서 합의 규칙은 지금 판과 같고
# (같은 체인·같은 데이터 폴더), RPC 하나만 없다 — 시험은 그 RPC 가 없는 것으로 «정말 다른 판을 켰다»를 확인한다.
# git 이력이 아니라 patches/ 의 패치 파일을 쓰므로 공개 사본(node/ 에 .git 없음)에서도 같게 돈다.
# 배포 묶음용 build-rel 과 섞지 않는다: build-rel 은 지금 판이어야 하고, 이전 판은 지금 판보다 하나 뒤여야 한다.
#   tools/build_prev.sh   (LAB_SRC=node · DROP_PATCH=patches/0026-rpc-getsupplyinfo-… · DROP_RPC=getsupplyinfo — 시험이 확인하는 RPC 와 같아야 한다)
set -euo pipefail; cd "$(dirname "$0")/.."
SRC=${LAB_SRC:-node} NAME=${DROP_RPC:-getsupplyinfo} OUT=${OUT:-build-prev}
P=${DROP_PATCH:-$(ls patches/0026-rpc-getsupplyinfo-*.patch)}
[ -f "$P" ] || { echo "패치 없음: $P" >&2; exit 1; }
[ -d "$SRC/src/rpc" ] || { echo "노드 소스 없음: $SRC" >&2; exit 1; }
# 이 패치가 RPC 를 더한 것인지 먼저 — 아니면 되돌려도 «이전 판» 이 아니다
grep -q "^+.*\"$NAME\"" "$P" || { echo "$P 는 RPC '$NAME' 을 더한 패치가 아니다" >&2; exit 1; }
# 작업 사본은 저장소 밖 임시 폴더 — 끝나면 지운다(저장소 안에 노드 소스 사본을 남기지 않는다)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
rsync -a --exclude=.git "$SRC/" "$W/"
patch -t -d "$W" -p1 -R --fuzz=0 --no-backup-if-mismatch -s < "$P" \
  || { echo "$P 를 거꾸로 적용하면 어긋난다 — 더 새 RPC 패치를 DROP_PATCH 로 고른다" >&2; exit 1; }
! grep -rqw "$NAME" "$W/src/rpc" || { echo "되돌린 소스에 RPC '$NAME' 이 남아 있다" >&2; exit 1; }
rm -rf -- "$OUT"
LAB_SRC="$W" OUT="$OUT" tools/build_release.sh
printf 'node_source %s\nnode_tree_sha256 %s\ndropped %s (%s)\n' "$SRC" \
  "$(cd "$SRC" && find . -path ./.git -prune -o -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-64)" "$(basename "$P")" "$NAME" > "$OUT/PREV_SOURCE"
cat "$OUT/PREV_SOURCE"
