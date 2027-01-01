#!/bin/bash
# 출시 묶음 확인: ① SHA256SUMS.asc 가 «그 지문의 키»로 서명됐는지 ② 묶음이 SHA256SUMS 와 같은지
# ③ 폴더에 목록에 없는 묶음이 섞여 있지 않은지. 하나라도 어긋나면 exit 1.
#
# 사용: tools/verify_release.sh <묶음 폴더> <공개키 파일> <지문 40자> <확인된 사본을 둘 새 폴더>
#   지문은 https://quagentum.com/status.json 에 적힌 값을 쓴다 — 공개키 파일과 같은 곳에서 받은 지문을 믿지 않는다.
#   평소 쓰는 gpg 키 묶음은 건드리지 않는다(빈 임시 폴더에 그 공개키 하나만 넣고 확인한다).
#   확인은 «나만 쓸 수 있는 임시 폴더로 복사한 사본»에 하고, 통과한 그 사본을 네 번째 인자의 새 폴더로 옮긴다.
#   성공이 보증하는 것은 그 새 폴더의 파일뿐이다 — 원래 폴더는 확인 뒤에도 바뀔 수 있으니 쓰지 않는다.
set -uo pipefail
export LC_ALL=C
DIR=${1:?사용: $0 <묶음 폴더> <공개키 파일> <지문> <확인된 사본을 둘 새 폴더>}
KEY=${2:?공개키 파일이 없다}
FPR=$(printf '%s' "${3:?지문이 없다}" | tr -d ' ' | tr a-f A-F)
OUT=${4:?확인된 사본을 둘 새 폴더(아직 없는 경로)가 없다 — 성공은 그 폴더의 파일만 보증한다}
[[ $FPR =~ ^[0-9A-F]{40}$ ]] || { echo "✗ 지문은 40자 16진수여야 한다" >&2; exit 2; }
[ ! -e "$OUT" ] && [ ! -L "$OUT" ] || { echo "✗ 사본 폴더는 아직 없는 경로여야 한다: $OUT" >&2; exit 2; }

for c in gpg sha256sum awk grep sed tr cp mv mktemp cmp wc sort; do
  command -v "$c" >/dev/null 2>&1 || { echo "✗ 필요한 도구가 없다: $c" >&2; exit 2; }
done
listing() { (shopt -s nullglob; cd "$DIR" && for p in quagentum-*; do printf '%s\0' "$p"; done) | sha256sum; }
before=$(listing) || { echo "✗ 폴더를 읽지 못했다: $DIR" >&2; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; chmod 700 "$T"
mkdir -m 700 "$T/g" "$T/s"

# 1) 사본 만들기 — 일반 파일만(심볼릭 링크·장치·폴더 거부), 이름은 정해진 꼴만
shopt -s nullglob
cp_reg() { # <원본> <사본 이름>
  [ -f "$1" ] && [ ! -L "$1" ] || { echo "✗ 일반 파일이 아니다(링크·없음): $1" >&2; exit 1; }
  cp --no-dereference --preserve=mode -- "$1" "$T/s/$2" || { echo "✗ 복사하지 못했다: $1" >&2; exit 1; }
}
cp_reg "$DIR/SHA256SUMS" SHA256SUMS
cp_reg "$DIR/SHA256SUMS.asc" SHA256SUMS.asc
cp_reg "$KEY" key.asc
for p in "$DIR"/quagentum-*; do
  n=${p##*/}
  [[ $n =~ ^quagentum-[A-Za-z0-9._-]+$ ]] || { echo "✗ 이름 꼴이 다른 파일: $n" >&2; exit 1; }
  case $n in *.tar.gz|*.zip|*.buildinfo) cp_reg "$p" "$n" ;; esac
done

# 2) 서명 — gpg 가 성공해야 하고, 서명한 주 키의 지문이 정확히 그 값이며, 실패·만료·폐기 상태가 하나도 없어야 한다
export GNUPGHOME=$T/g
unset GPG_AGENT_INFO
gpg --batch --quiet --no-options --import "$T/s/key.asc" 2>/dev/null || { echo "✗ 공개키를 읽지 못했다" >&2; exit 1; }
gpg --batch --no-options --status-fd 3 --verify "$T/s/SHA256SUMS.asc" "$T/s/SHA256SUMS" 3> "$T/status" 2>/dev/null
rc=$?
# 판정은 awk 한 번 — 아래 조건을 «모두 확인했을 때만» exit 0. awk 가 없거나 실패해도 통과하지 않는다.
#   서명(NEWSIG) 정확히 1개 · GOODSIG 1개 · 그 서명의 주 키 지문(VALIDSIG 11번째 = $12)이 주어진 지문 ·
#   실패·만료·폐기 상태 0개
if [ $rc != 0 ] || ! awk -v f="$FPR" '
  $1!="[GNUPG:]" {next}
  $2=="NEWSIG" {ns++}
  $2=="GOODSIG" {gs++}
  $2=="VALIDSIG" && $12==f {vs++}
  $2 ~ /^(BADSIG|ERRSIG|EXPSIG|EXPKEYSIG|REVKEYSIG|KEYEXPIRED|KEYREVOKED|NO_PUBKEY|FAILURE)$/ {bad++}
  END {exit !(ns==1 && gs==1 && vs==1 && bad==0)}' "$T/status"; then
  if awk '$2 ~ /^(EXPSIG|EXPKEYSIG|REVKEYSIG|KEYEXPIRED|KEYREVOKED)$/ {x=1} END {exit !x}' "$T/status" 2>/dev/null; then
    echo "✗ 키·서명이 만료·폐기됐다 — 공식 판이 아니다" >&2
  else
    echo "✗ 서명이 지문 $FPR 의 키 하나로만 확인되지 않았다 — 공식 판이 아니다" >&2
  fi
  exit 1
fi

# 3) 해시 — 사본에서. 목록의 각 줄은 «해시 두 칸 공백 이름»이고 이름에 경로가 없어야 한다
cd "$T/s" || exit 1
if ! awk '!/^[0-9a-f]{64}  quagentum-[A-Za-z0-9._-]+$/ {bad=1} END {exit !(NR>0 && !bad)}' SHA256SUMS; then
  echo "✗ SHA256SUMS 형식이 다르다" >&2; exit 1
fi
sha256sum --check --strict --quiet SHA256SUMS || { echo "✗ 묶음 해시가 목록과 다르다 — 바뀐 묶음이다" >&2; exit 1; }
for f in quagentum-*.tar.gz quagentum-*.zip quagentum-*.buildinfo; do
  awk -v n="$f" '$2==n {ok=1} END {exit !ok}' SHA256SUMS || { echo "✗ 서명된 목록에 없는 묶음: $f" >&2; exit 1; }
done
n=$(wc -l < SHA256SUMS)
rm -f key.asc
# 확인하는 동안 원래 폴더의 묶음 목록이 바뀌었으면(추가·삭제) 성공으로 치지 않는다
[ "$(listing)" = "$before" ] || { echo "✗ 확인하는 동안 폴더의 묶음 목록이 바뀌었다" >&2; exit 1; }
# 사본 폴더를 새 폴더 자리에 한 번에 옮긴다(그새 그 자리에 무언가 생겼으면 덮어쓰지 않고 실패)
P=$(cd "$(dirname "$OUT")" 2>/dev/null && pwd) || { echo "✗ 사본 폴더의 상위 폴더가 없다: $OUT" >&2; exit 1; }
M=$(mktemp -d "$P/.verified-XXXXXX") || { echo "✗ 사본 폴더를 만들 수 없다: $P" >&2; exit 1; }
cp -p -- "$T"/s/* "$M"/ && chmod 755 "$M" || { rm -rf "$M"; echo "✗ 사본을 옮기지 못했다" >&2; exit 1; }
for f in "$T"/s/*; do cmp -s -- "$f" "$M/${f##*/}" || { rm -rf "$M"; echo "✗ 옮긴 사본이 확인한 것과 다르다" >&2; exit 1; }; done
mv -n -T -- "$M" "$OUT"; [ ! -e "$M" ] || { rm -rf "$M"; echo "✗ 사본 폴더 자리에 그새 무언가 생겼다: $OUT" >&2; exit 1; }
echo "✓ 공식 판: 서명 키 $FPR · 묶음 ${n}개 해시 일치 · 확인된 사본 $OUT (이 폴더의 파일만 쓴다)"
