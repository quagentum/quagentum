#!/bin/bash
# 노드 소스(LAB_SRC, 기본 node)의 v31.3 이후 커밋을 patches/ 로 다시 만든다 — 손으로 format-patch 하지 않는다.
#  - src/qt/res/src/bitcoin.svg 는 상류에서 CRLF 다. 글로 내보내면 git am 이 CR 을 지워 적용되지 않으므로 바이너리로 적는다
#  - 공개 규칙: 작성자 «Quagentum developers», 시간대 +0000(지역을 드러내지 않는다), 모든 커밋에 AI 공동 작성 표기
#  - 끝에 check_patches.sh 로 «상류 v31.3 + patches = 노드 소스» 를 확인한다
set -euo pipefail; cd "$(dirname "$0")/.."; SRC=${LAB_SRC:-node}
V31_3=107ecee166a4ddf7acb8d9cc9b8627888becea91
bad=$(git -C "$SRC" log --format='%h %an|%ae|%ad|%cd' --date=format:%z "$V31_3..HEAD" | grep -vE ' Quagentum developers\|noreply@quagentum\.com\|\+0000\|\+0000$' || true)
[ -z "$bad" ] || { echo "작성자·시간대 규칙에 맞지 않는 커밋:" >&2; echo "$bad" >&2; exit 1; }
for c in $(git -C "$SRC" rev-list "$V31_3..HEAD"); do
  git -C "$SRC" show -s --format=%B "$c" | grep -q '^Co-Authored-By: ' || { echo "공동 작성 표기 없음: $(git -C "$SRC" show -s --format='%h %s' "$c")" >&2; exit 1; }
done
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
printf 'src/qt/res/src/bitcoin.svg binary\n' > "$w/attr"
git -C "$SRC" -c core.attributesFile="$w/attr" format-patch -q --zero-commit --binary -o "$w/p" "$V31_3..HEAD"
rm -f patches/*.patch; mkdir -p patches; cp "$w"/p/*.patch patches/
echo "patches/ $(ls patches/*.patch | wc -l)개 다시 만듦"
tools/check_patches.sh
