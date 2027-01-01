#!/bin/bash
# 비트코인 최신 블록의 높이·헤더(80바이트 hex)를 공개 API 에서 받아 «높이 헤더» 한 줄로 낸다. 못 받으면 종료 2(통과로 접지 않는다).
# 확정 도구는 «방금 나온 블록» 만 받으므로, 성공 경로 시험은 매번 실제 최신 블록이 필요하다.
set -uo pipefail; d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
api=https://mempool.space/api
# 높이 → 그 높이의 해시 → 그 해시의 헤더 순서로 받는다(최신 블록이 사이에 바뀌어도 셋이 같은 블록을 가리키게)
curl -fsS --max-time 20 -o "$d/n" $api/blocks/tip/height && curl -fsS --max-time 20 -o "$d/h" "$api/block-height/$(cat "$d/n")" && curl -fsS --max-time 20 -o "$d/x" "$api/block/$(cat "$d/h")/header" \
  || { echo "비트코인 최신 블록을 받지 못함($api)" >&2; exit 2; }
grep -qE '^[0-9a-f]{160}$' "$d/x" && grep -qE '^[0-9]+$' "$d/n" || { echo "비트코인 API 응답 형식이 이상함" >&2; exit 2; }
echo "$(cat "$d/n") $(cat "$d/x")"
