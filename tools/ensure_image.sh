#!/bin/bash
# 사용: tools/ensure_image.sh <이미지:태그> — 이미지가 없으면 보관 폴더의 <이름>-<태그>.tar.gz 를 불러온다.
# 보관 폴더는 환경변수 QGTM_IMAGE_ARCHIVE 또는 저장소 루트의 .image-archive 파일(한 줄, 추적하지 않음)에서 읽는다.
# 보관본이 없으면 docker/ 의 설계도로 만든다(이미지 quagentum-<이름>:<판> ← docker/Dockerfile.<이름>). 불러온 뒤 보관 때 적은 ID 와 대조한다.
set -euo pipefail
IMG=${1:?이미지:태그}; docker image inspect "$IMG" >/dev/null 2>&1 && exit 0
DIR=${QGTM_IMAGE_ARCHIVE:-$(cat "$(dirname "$0")/../.image-archive" 2>/dev/null || true)}
A=${DIR:+$DIR/$(echo "$IMG" | tr ':/' '--')}
if [ -z "$A" ] || [ ! -f "$A.tar.gz" ]; then
  N=${IMG%%:*}; DF=docker/Dockerfile.${N#quagentum-}; cd "$(dirname "$0")/.."
  [ -f "$DF" ] || { echo "이미지 $IMG 없음, 보관본도 설계도($DF)도 없음" >&2; exit 1; }
  echo "이미지 $IMG — $DF 로 만든다" >&2; docker build -q -t "$IMG" -f "$DF" docker >/dev/null; exit 0
fi
echo "이미지 $IMG — 보관본에서 불러온다" >&2
gunzip -c "$A.tar.gz" | docker load >/dev/null
[ ! -f "$A.id" ] || [ "$(docker image inspect "$IMG" --format '{{.Id}}')" = "$(cat "$A.id")" ] || { echo "불러온 $IMG 의 ID 가 보관 기록과 다르다" >&2; exit 1; }
