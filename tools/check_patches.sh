#!/bin/bash
# 상류 Bitcoin Core v31.3 + patches/ = 노드 소스 인지 확인한다(파일 내용 전부 비교).
#   UPSTREAM: 비트코인 코어 저장소(복제본) 경로 · LAB_SRC: 노드 소스 폴더
set -euo pipefail; cd "$(dirname "$0")/.."; UP=${UPSTREAM:-upstream/bitcoin} SRC=${LAB_SRC:-node}
V31_3=107ecee166a4ddf7acb8d9cc9b8627888becea91
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
git clone -q --shared "$UP" "$w/s"; git -C "$w/s" -c advice.detachedHead=false checkout -q "$V31_3"
git -C "$w/s" -c user.name="Quagentum developers" -c user.email=noreply@quagentum.com am -q "$PWD"/patches/*.patch
diff -rq --exclude=.git --exclude=__pycache__ "$w/s" "$SRC" && echo "패치 재현 일치($(ls patches/*.patch | wc -l)개)" || { echo "불일치" >&2; exit 1; }
