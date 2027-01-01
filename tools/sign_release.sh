#!/bin/bash
# 출시 묶음 서명: <입력 폴더>의 묶음(tar.gz·zip·buildinfo)을 사본으로 떠서 한 SHA256SUMS 로 모으고,
# 출시 키로 분리 서명(SHA256SUMS.asc)한 «새 출시 폴더»를 만든다. 비트코인 출시와 같은 방식이다.
#
# 사용: RELEASE_KEY=<지문 40자> GNUPGHOME=<키가 든 폴더> tools/sign_release.sh <입력 폴더> <새 출시 폴더>
#   - 게시하는 것은 새 출시 폴더 하나다. 입력 폴더에는 아무것도 쓰지 않는다 — 서명한 바이트는 사본이고,
#     그 사본과 목록·서명이 함께 새 폴더로 한 번에 옮겨진다(같은 파일 시스템 안의 이름 바꾸기 한 번).
#   - 한 출시에는 REQUIRE_TARGETS(기본: 네 대상)마다 묶음 1개와 buildinfo 1개가 있어야 하고, 판 번호가 모두 같아야 한다.
#   - 지문은 40자 전체만 받는다(짧은 ID 는 다른 키와 겹칠 수 있다). 키를 만들거나 옮기지 않는다.
#
# 오프라인 서명(출시 키가 서버 밖 인터넷이 끊긴 서명 PC 에만 있을 때 — 실제 출시는 이 방식):
#   tools/sign_release.sh prepare <입력 폴더> <새 준비 폴더>     → 같은 검사로 사본·SHA256SUMS 만 만든다(키 없음)
#     (서명 PC 에서 SHA256SUMS 에 분리 서명 → SHA256SUMS.asc)
#   tools/sign_release.sh finish <준비 폴더> <SHA256SUMS.asc> <새 출시 폴더>
#     → 준비 폴더가 SHA256SUMS 에 적힌 파일과 정확히 같은지 보고, 서명을 붙여 받는 쪽과 같은 verify_release.sh 로 확인한
#       사본만 새 출시 폴더로 옮긴다. 공개키 기본 = public/RELEASE-KEY.asc, 지문 기본 = 사이트에 게시한 값(사이트 설정 파일 — RELEASE_SITE_CONFIG 로 바꾼다).
set -euo pipefail
export LC_ALL=C
HERE=$(cd "$(dirname "$0")" && pwd)
MODE=sign
case "${1:-}" in prepare|finish) MODE=$1; shift ;; esac
if [ "$MODE" = finish ]; then
  STAGE=${1:?사용: $0 finish <준비 폴더> <SHA256SUMS.asc> <새 출시 폴더>}; SIG=${2:?서명 파일이 없다}; OUT=${3:?새 출시 폴더가 없다}
  PUB=${RELEASE_PUBKEY:-$HERE/../public/RELEASE-KEY.asc}
  FPR=${RELEASE_KEY:-$(python3 -I -c "import json,sys;print(json.load(open(sys.argv[1]))['STATUS'].get('release_key_fingerprint') or '')" "${RELEASE_SITE_CONFIG:-$HERE/../launch/config.json}")}
  FPR=$(printf '%s' "$FPR" | tr -d ' ' | tr a-f A-F)
  [[ $FPR =~ ^[0-9A-F]{40}$ ]] || { echo "지문은 40자 16진수여야 한다: $FPR" >&2; exit 2; }
  [ -f "$PUB" ] && [ ! -L "$PUB" ] || { echo "공개키 파일이 없다: $PUB" >&2; exit 2; }
  [ -d "$STAGE" ] && [ ! -L "$STAGE" ] || { echo "준비 폴더가 없다: $STAGE" >&2; exit 2; }
  [ -f "$SIG" ] && [ ! -L "$SIG" ] || { echo "서명 파일이 없다(일반 파일이어야 한다): $SIG" >&2; exit 2; }
  [ "$(stat -c %s "$SIG")" -le 8192 ] && head -c 64 "$SIG" | tr -d '\r' | grep -q '^-----BEGIN PGP SIGNATURE-----' \
    || { echo "서명 파일 꼴이 아니다(-----BEGIN PGP SIGNATURE----- 로 시작하는 8KB 이하 파일)" >&2; exit 2; }
  [ ! -e "$OUT" ] && [ ! -L "$OUT" ] || { echo "새 출시 폴더는 아직 없는 경로여야 한다: $OUT" >&2; exit 2; }
  PARENT=$(cd "$(dirname "$OUT")" && pwd) || { echo "새 출시 폴더의 상위 폴더가 없다: $OUT" >&2; exit 2; }
  [ -f "$STAGE/SHA256SUMS" ] && [ ! -L "$STAGE/SHA256SUMS" ] || { echo "준비 폴더에 SHA256SUMS 가 없다" >&2; exit 2; }
  mapfile -t listed < <(awk '{print $2}' "$STAGE/SHA256SUMS")
  [ ${#listed[@]} -gt 0 ] || { echo "SHA256SUMS 가 비었다" >&2; exit 2; }
  have=$(cd "$STAGE" && ls -A | grep -vxF SHA256SUMS | sort); want=$(printf '%s\n' "${listed[@]}" | sort)
  [ "$have" = "$want" ] || { echo "준비 폴더의 파일이 SHA256SUMS 목록과 다르다" >&2; exit 2; }
  W=$(mktemp -d "$PARENT/.sign-XXXXXX"); trap 'rm -rf "$W"' EXIT; chmod 700 "$W"; mkdir -m 700 "$W/r"
  for n in "${listed[@]}" SHA256SUMS; do
    [[ $n =~ ^(quagentum-[A-Za-z0-9._-]+|SHA256SUMS)$ ]] || { echo "이름 꼴이 다른 파일: $n" >&2; exit 2; }
    [ -f "$STAGE/$n" ] && [ ! -L "$STAGE/$n" ] || { echo "일반 파일이 아니다: $n" >&2; exit 2; }
    cp --no-dereference -- "$STAGE/$n" "$W/r/$n"
  done
  tr -d '\r' < "$SIG" > "$W/r/SHA256SUMS.asc"
  "$HERE/verify_release.sh" "$W/r" "$PUB" "$FPR" "$W/checked" > "$W/v" 2>&1 || { cat "$W/v" >&2; echo "받아 온 서명이 확인을 통과하지 못했다 — 내지 않는다" >&2; exit 1; }
  for n in "${listed[@]}" SHA256SUMS SHA256SUMS.asc; do
    cmp -s -- "$W/r/$n" "$W/checked/$n" || { echo "확인한 사본과 게시할 파일이 다르다: $n" >&2; exit 1; }
  done
  chmod 755 "$W/r"; chmod 644 "$W/r"/*
  mv -n -T -- "$W/r" "$OUT"
  [ ! -e "$W/r" ] || { echo "새 출시 폴더가 그새 생겼다 — 옮기지 않았다: $OUT" >&2; exit 1; }
  echo "서명 붙임: $OUT (묶음 ${#listed[@]}개 · 키 $FPR) — 확인 통과. 게시는 이 폴더 그대로."
  exit 0
fi
IN=${1:?사용: RELEASE_KEY=<지문> GNUPGHOME=<키 폴더> $0 <입력 폴더> <새 출시 폴더>  |  $0 prepare … | $0 finish …}
OUT=${2:?새 출시 폴더(아직 없는 경로)가 없다}
if [ "$MODE" = sign ]; then
  FPR=${RELEASE_KEY:?RELEASE_KEY(서명 키 지문 40자)가 없다}
  : "${GNUPGHOME:?GNUPGHOME(서명 키가 든 폴더)이 없다 — 평소 키 폴더로 서명하지 않는다}"
else
  FPR=0000000000000000000000000000000000000000   # prepare: 키를 쓰지 않는다(형식 검사만 통과시킨다)
fi
TARGETS=${REQUIRE_TARGETS:-linux-x86_64 windows-x86_64 macos-arm64 macos-x86_64}
FPR=$(printf '%s' "$FPR" | tr -d ' ' | tr a-f A-F)
KNOWN=" linux-x86_64 windows-x86_64 macos-arm64 macos-x86_64 "
[ -n "${TARGETS// /}" ] || { echo "REQUIRE_TARGETS 가 비었다" >&2; exit 2; }
for t in $TARGETS; do [[ $KNOWN == *" $t "* ]] || { echo "모르는 대상: $t" >&2; exit 2; }; done
[ "$(printf '%s\n' $TARGETS | sort | uniq -d)" = "" ] || { echo "REQUIRE_TARGETS 에 같은 대상이 두 번 있다" >&2; exit 2; }
[[ $FPR =~ ^[0-9A-F]{40}$ ]] || { echo "지문은 40자 16진수여야 한다: $FPR" >&2; exit 2; }
[ -d "$IN" ] || { echo "입력 폴더가 없다: $IN" >&2; exit 2; }
[ ! -e "$OUT" ] && [ ! -L "$OUT" ] || { echo "새 출시 폴더는 아직 없는 경로여야 한다: $OUT" >&2; exit 2; }
PARENT=$(cd "$(dirname "$OUT")" && pwd) || { echo "새 출시 폴더의 상위 폴더가 없다: $OUT" >&2; exit 2; }

# 서명 키가 정말 그 폴더에 있고, 비밀 키까지 있는지(공개 키만 있으면 서명이 안 된다)
[ "$MODE" = prepare ] || gpg --batch --with-colons --list-secret-keys "$FPR" 2>/dev/null | grep -q "^fpr:::::::::$FPR:" \
  || { echo "이 키 폴더에 지문 $FPR 의 비밀 키가 없다" >&2; exit 2; }

# 작업 폴더를 새 출시 폴더와 같은 상위 폴더에 만든다 — 마지막 옮기기가 이름 바꾸기 한 번이 되게
W=$(mktemp -d "$PARENT/.sign-XXXXXX"); trap 'rm -rf "$W"' EXIT; chmod 700 "$W"; mkdir -m 700 "$W/r"
listing() { (shopt -s nullglob; cd "$IN" && for p in quagentum-*; do printf '%s\0' "$p"; done) | sha256sum; }
before=$(listing)
shopt -s nullglob
files=()
for p in "$IN"/quagentum-*.tar.gz "$IN"/quagentum-*.zip "$IN"/quagentum-*.buildinfo; do
  n=${p##*/}
  [[ $n =~ ^quagentum-[A-Za-z0-9._-]+$ ]] || { echo "이름 꼴이 다른 파일: $n" >&2; exit 2; }
  [ -f "$p" ] && [ ! -L "$p" ] || { echo "일반 파일이 아니다(링크): $n" >&2; exit 2; }
  cp --no-dereference -- "$p" "$W/r/$n"; files+=("$n")
done
[ ${#files[@]} -gt 0 ] || { echo "서명할 묶음이 없다(quagentum-*.tar.gz|zip|buildinfo)" >&2; exit 2; }
mapfile -t files < <(printf '%s\n' "${files[@]}" | sort)

# 한 출시 = 대상마다 묶음 1개 + buildinfo 1개, 판 번호 하나
vers=$(printf '%s\n' "${files[@]}" | sed -E 's/^quagentum-(.*)-(linux|windows|macos)-[a-z0-9_]+\.(tar\.gz|zip|buildinfo)$/\1/' | sort -u)
[ "$(printf '%s\n' "$vers" | wc -l)" = 1 ] && [[ ! $vers =~ ^quagentum- ]] \
  || { echo "판 번호가 하나가 아니거나 이름 꼴이 다르다: $(echo $vers)" >&2; exit 2; }
for t in $TARGETS; do
  nb=$(printf '%s\n' "${files[@]}" | grep -cxF -e "quagentum-$vers-$t.tar.gz" -e "quagentum-$vers-$t.zip" || true)
  ni=$(printf '%s\n' "${files[@]}" | grep -cxF "quagentum-$vers-$t.buildinfo" || true)
  [ "$nb" = 1 ] && [ "$ni" = 1 ] || { echo "대상 $t 의 묶음·buildinfo 가 하나씩 있어야 한다(묶음 $nb · buildinfo $ni)" >&2; exit 2; }
done
extra=$(( ${#files[@]} - 2 * $(wc -w <<< "$TARGETS") ))
[ $extra = 0 ] || { echo "대상에 없는 파일이 $extra 개 섞여 있다" >&2; exit 2; }

# 사본으로 목록을 만들고 서명한다
(cd "$W/r" && sha256sum -- "${files[@]}" > SHA256SUMS)
if [ "$MODE" = prepare ]; then
  [ "$(listing)" = "$before" ] || { echo "준비하는 동안 입력 폴더의 묶음 목록이 바뀌었다 — 내지 않는다" >&2; exit 1; }
  mv -n -T -- "$W/r" "$OUT"
  [ ! -e "$W/r" ] || { echo "준비 폴더가 그새 생겼다 — 옮기지 않았다: $OUT" >&2; exit 1; }
  echo "준비: $OUT (판 $vers · 묶음 ${#files[@]}개) — 서명할 파일: $OUT/SHA256SUMS"
  echo "SHA256SUMS 의 sha256: $(sha256sum "$OUT/SHA256SUMS" | cut -d' ' -f1)  ← 서명 PC 의 Get-FileHash 값과 같아야 한다"
  exit 0
fi
gpg --batch --yes --armor --local-user "$FPR!" --detach-sign --output "$W/r/SHA256SUMS.asc" "$W/r/SHA256SUMS"

# 받는 쪽과 같은 도구로 확인 — 확인 대상은 곧 게시할 그 폴더(사본)다
gpg --batch --armor --export "$FPR" > "$W/pub.asc"
"$HERE/verify_release.sh" "$W/r" "$W/pub.asc" "$FPR" "$W/checked" > "$W/v" 2>&1 || { cat "$W/v" >&2; echo "서명 결과 확인 실패" >&2; exit 1; }
for n in "${files[@]}" SHA256SUMS SHA256SUMS.asc; do
  cmp -s -- "$W/r/$n" "$W/checked/$n" || { echo "확인한 사본과 게시할 파일이 다르다: $n" >&2; exit 1; }
done
[ "$(listing)" = "$before" ] || { echo "서명하는 동안 입력 폴더의 묶음 목록이 바뀌었다 — 내지 않는다" >&2; exit 1; }
chmod 755 "$W/r"; chmod 644 "$W/r"/*
mv -n -T -- "$W/r" "$OUT"
[ ! -e "$W/r" ] || { echo "새 출시 폴더가 그새 생겼다 — 옮기지 않았다: $OUT" >&2; exit 1; }
echo "서명: $OUT (판 $vers · 묶음 ${#files[@]}개 · 키 $FPR) — 확인 통과. 게시는 이 폴더 그대로."
