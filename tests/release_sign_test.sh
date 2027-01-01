#!/bin/bash
# 출시 서명 시험 — 시험용 키로만 돈다(실제 출시 키는 쓰지 않는다).
# 양성: 서명→새 출시 폴더→확인(사본 폴더) 통과. 음성: 바뀐 묶음·목록 밖 묶음·다른 키·지문 불일치·목록 변조·
# 서명 없음·짧은 ID·서명 둘·만료·폐기·링크·이름 꼴·대상 누락·판 번호 섞임·서명/확인 중 바꿔치기 → 모두 거부.
# 음성은 «거부됐다»만 보지 않고 «그 이유로 거부됐다»를 본다(다른 이유로 실패한 것을 통과로 세지 않게).
set -uo pipefail
cd "$(dirname "$0")/.."
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; chmod 700 "$T"
pass=0; fail=0
ok()  { echo "  ✓ $1"; pass=$((pass+1)); }
bad() { echo "  ✗ $1"; fail=$((fail+1)); }
expect_ok() { local n=$1; shift; if "$@" > "$T/out" 2>&1; then ok "$n"; else bad "$n: $(tail -1 "$T/out")"; fi; }
expect_fail() { # <이름> <기대하는 거부 사유(일부)> <명령…>
  local n=$1 why=$2; shift 2
  if "$@" > "$T/out" 2>&1; then bad "$n — 통과하면 안 된다"
  elif grep -qF -- "$why" "$T/out"; then ok "$n ($why)"
  else bad "$n — 다른 이유로 실패: $(tail -1 "$T/out")"; fi
}

mkkey() { # <폴더> <이름> [faked-time] [만료] → 지문 출력
  mkdir -p "$1"; chmod 700 "$1"
  GNUPGHOME=$1 gpg --batch --quiet --passphrase '' ${3:+--faked-system-time "$3"} --quick-gen-key "$2 (TEST ONLY) <test@invalid>" ed25519 sign "${4:-never}" 2>/dev/null
  GNUPGHOME=$1 gpg --batch --with-colons --list-secret-keys 2>/dev/null | awk -F: '$1=="fpr"{print $10; exit}'
}
K1=$T/k1; F1=$(mkkey "$K1" "Quagentum release TEST")
K2=$T/k2; F2=$(mkkey "$K2" "Impostor TEST")
[[ $F1 =~ ^[0-9A-F]{40}$ && $F2 =~ ^[0-9A-F]{40}$ ]] || { echo "시험 키를 만들지 못했다"; exit 1; }
GNUPGHOME=$K1 gpg --batch --armor --export "$F1" > "$T/release-key.asc"
GNUPGHOME=$K2 gpg --batch --armor --export "$F2" > "$T/impostor.asc"
cat "$T/release-key.asc" "$T/impostor.asc" > "$T/both.asc"
export REQUIRE_TARGETS="linux-x86_64 windows-x86_64"
B=quagentum-0.1.0-test.x
NOTSIG="키 하나로만 확인되지 않았다"; EXPREV="만료·폐기"

inp() { # 입력 폴더: 두 대상의 묶음·buildinfo(내용은 상관없다 — 서명 흐름만 본다)
  rm -rf "$T/in"; mkdir -p "$T/in"
  printf 'linux bundle\n'   > "$T/in/$B-linux-x86_64.tar.gz"
  printf 'linux info\n'     > "$T/in/$B-linux-x86_64.buildinfo"
  printf 'windows bundle\n' > "$T/in/$B-windows-x86_64.zip"
  printf 'windows info\n'   > "$T/in/$B-windows-x86_64.buildinfo"
}
sign() { rm -rf "$T/rel"; RELEASE_KEY=$1 GNUPGHOME=$2 tools/sign_release.sh "$T/in" "$T/rel"; }
rel()  { inp; sign "$F1" "$K1" > /dev/null || { echo "준비 서명 실패"; exit 1; }; }  # 정상 출시 폴더 $T/rel
V() { rm -rf "$T/ok"; tools/verify_release.sh "$1" "$2" "$3" "$T/ok"; }
resign() { # <폴더> <키 폴더> <지문> — 목록을 그대로 두고 서명만 다시
  GNUPGHOME=$2 gpg --batch --yes --armor --local-user "$3!" --detach-sign --output "$1/SHA256SUMS.asc" "$1/SHA256SUMS" 2>/dev/null; }

echo "== 양성"
inp; expect_ok "서명 → 새 출시 폴더" sign "$F1" "$K1"
expect_ok "확인 통과(사본 폴더)" V "$T/rel" "$T/release-key.asc" "$F1"
n=$(wc -l < "$T/rel/SHA256SUMS"); [ "$n" = 4 ] && ok "목록에 4개(대상 2 × 묶음·buildinfo)" || bad "목록 줄 수 $n"
[ ! -e "$T/in/SHA256SUMS" ] && [ ! -e "$T/in/SHA256SUMS.asc" ] && ok "입력 폴더에는 아무것도 쓰지 않는다" || bad "입력 폴더에 썼다"
cp "$T/rel/SHA256SUMS" "$T/s1"; sign "$F1" "$K1" >/dev/null
cmp -s "$T/s1" "$T/rel/SHA256SUMS" && ok "다시 서명해도 같은 SHA256SUMS" || bad "SHA256SUMS 가 매번 다르다"
expect_ok "지문을 소문자·띄어쓰기로 줘도 같다" V "$T/rel" "$T/release-key.asc" "$(echo "$F1" | tr A-F a-f | sed 's/..../& /g')"
ls -d "$T"/.sign-* "$T"/.verified-* >/dev/null 2>&1 && bad "작업 폴더가 남았다" || ok "작업 폴더를 남기지 않는다"

echo "== 음성(확인)"
rel; printf 'evil\n' >> "$T/rel/$B-linux-x86_64.tar.gz"
expect_fail "바뀐 묶음" "바뀐 묶음이다" V "$T/rel" "$T/release-key.asc" "$F1"
[ ! -e "$T/ok" ] && ok "실패하면 사본 폴더를 만들지 않는다" || bad "실패했는데 사본 폴더가 생겼다"
rel; printf 'x\n' > "$T/rel/$B-macos-arm64.tar.gz"
expect_fail "목록 밖 묶음 섞임" "서명된 목록에 없는 묶음" V "$T/rel" "$T/release-key.asc" "$F1"
rel; rm "$T/rel/$B-windows-x86_64.zip"
expect_fail "목록에 있는 묶음이 빠짐" "바뀐 묶음이다" V "$T/rel" "$T/release-key.asc" "$F1"
inp; sign "$F2" "$K2" >/dev/null
expect_fail "다른 키로 서명(가짜 판)" "$NOTSIG" V "$T/rel" "$T/release-key.asc" "$F1"
expect_fail "키 파일에 가짜 키를 섞어 줘도 가짜 서명은 거부" "$NOTSIG" V "$T/rel" "$T/both.asc" "$F1"
rel; expect_fail "지문이 다른 값" "$NOTSIG" V "$T/rel" "$T/release-key.asc" "$F2"
rel; sed -i '1s/^./0/' "$T/rel/SHA256SUMS"
expect_fail "서명 뒤 목록 변조" "$NOTSIG" V "$T/rel" "$T/release-key.asc" "$F1"
rel; rm "$T/rel/SHA256SUMS.asc"
expect_fail "서명 파일 없음" "링크·없음" V "$T/rel" "$T/release-key.asc" "$F1"
rel; expect_fail "짧은 ID 는 받지 않는다(확인)" "40자 16진수" V "$T/rel" "$T/release-key.asc" "${F1: -16}"
expect_fail "사본 폴더 인자 없음" "확인된 사본을 둘 새 폴더" tools/verify_release.sh "$T/rel" "$T/release-key.asc" "$F1"
mkdir -p "$T/exists"; expect_fail "이미 있는 사본 폴더는 쓰지 않는다" "아직 없는 경로" tools/verify_release.sh "$T/rel" "$T/release-key.asc" "$F1" "$T/exists"
rel; echo "$(sha256sum "$T/rel/$B-linux-x86_64.tar.gz" | cut -d' ' -f1)  ../quagentum-evil.tar.gz" >> "$T/rel/SHA256SUMS"
resign "$T/rel" "$K1" "$F1"
expect_fail "목록에 다른 폴더 경로(서명은 정상)" "형식이 다르다" V "$T/rel" "$T/release-key.asc" "$F1"

echo "== 음성(만료·폐기·여러 서명)"
KO=$T/ko; FO=$(mkkey "$KO" "Old" 20200101T000000! 1y)   # 2020년에 만든 1년짜리 키 — 지금은 만료
GNUPGHOME=$KO gpg --batch --armor --export "$FO" > "$T/old.asc" 2>/dev/null
rel; GNUPGHOME=$KO gpg --batch --yes --faked-system-time 20200102T000000! --armor --local-user "$FO!" --detach-sign --output "$T/rel/SHA256SUMS.asc" "$T/rel/SHA256SUMS" 2>/dev/null
GNUPGHOME=$KO gpg --batch --status-fd 1 --verify "$T/rel/SHA256SUMS.asc" "$T/rel/SHA256SUMS" > "$T/sto" 2>/dev/null
grep -q ' EXPKEYSIG ' "$T/sto" && ok "만료 키 서명 준비(EXPKEYSIG)" || bad "만료 키 서명을 만들지 못했다"
expect_fail "만료된 키의 서명" "$EXPREV" V "$T/rel" "$T/old.asc" "$FO"
K3=$T/k3; F3=$(mkkey "$K3" "Sig expiry" 20200101T000000!)
GNUPGHOME=$K3 gpg --batch --armor --export "$F3" > "$T/k3.asc"
rel; GNUPGHOME=$K3 gpg --batch --yes --faked-system-time 20200102T000000! --default-sig-expire 1d --armor --local-user "$F3!" --detach-sign --output "$T/rel/SHA256SUMS.asc" "$T/rel/SHA256SUMS" 2>/dev/null
GNUPGHOME=$K3 gpg --batch --status-fd 1 --verify "$T/rel/SHA256SUMS.asc" "$T/rel/SHA256SUMS" > "$T/st3" 2>/dev/null
grep -q ' EXPSIG ' "$T/st3" && grep -q ' VALIDSIG ' "$T/st3" && ok "만료 서명 준비(EXPSIG 와 VALIDSIG 가 같이 나온다)" || bad "만료 서명을 만들지 못했다"
expect_fail "만료된 서명" "$EXPREV" V "$T/rel" "$T/k3.asc" "$F3"
mkdir -m 700 "$T/kr"; GNUPGHOME=$T/kr gpg --batch --quiet --import "$T/release-key.asc" 2>/dev/null
sed 's/^:-----BEGIN/-----BEGIN/' "$K1/openpgp-revocs.d/$F1.rev" > "$T/rev.asc"
GNUPGHOME=$T/kr gpg --batch --quiet --import "$T/rev.asc" 2>/dev/null
GNUPGHOME=$T/kr gpg --batch --armor --export "$F1" > "$T/revoked.asc"
grep -q "BEGIN PGP PUBLIC KEY" "$T/revoked.asc" && ok "폐기 공개키 준비" || bad "폐기 공개키가 비었다"
rel; expect_fail "폐기된 키" "$EXPREV" V "$T/rel" "$T/revoked.asc" "$F1"
expect_ok "같은 서명을 폐기 전 공개키로는 통과(대조)" V "$T/rel" "$T/release-key.asc" "$F1"
cp "$T/rel/SHA256SUMS.asc" "$T/good.asc"
GNUPGHOME=$K2 gpg --batch --yes --armor --local-user "$F2!" --detach-sign --output "$T/imp.sig" "$T/rel/SHA256SUMS" 2>/dev/null
cat "$T/good.asc" "$T/imp.sig" > "$T/rel/SHA256SUMS.asc"
expect_fail "진짜 서명 + 가짜 서명 두 개" "$NOTSIG" V "$T/rel" "$T/both.asc" "$F1"
cat "$T/good.asc" "$T/good.asc" > "$T/rel/SHA256SUMS.asc"
expect_fail "같은 서명 두 번(서명은 하나만 받는다)" "$NOTSIG" V "$T/rel" "$T/release-key.asc" "$F1"

echo "== 음성(링크·이름)"
rel; mv "$T/rel/$B-linux-x86_64.tar.gz" "$T/real.tgz"; ln -s "$T/real.tgz" "$T/rel/$B-linux-x86_64.tar.gz"
expect_fail "묶음이 심볼릭 링크(확인)" "링크·없음" V "$T/rel" "$T/release-key.asc" "$F1"
rel; mv "$T/rel/SHA256SUMS" "$T/sums"; ln -s "$T/sums" "$T/rel/SHA256SUMS"
expect_fail "SHA256SUMS 가 심볼릭 링크" "링크·없음" V "$T/rel" "$T/release-key.asc" "$F1"
rel; printf 'x\n' > "$T/rel/quagentum-a b.tar.gz"
expect_fail "이름에 공백(확인)" "이름 꼴이 다른 파일" V "$T/rel" "$T/release-key.asc" "$F1"
rel; printf 'x\n' > "$T/rel/quagentum-a"$'\n'"b.zip"
expect_fail "이름에 줄바꿈(확인)" "이름 꼴이 다른 파일" V "$T/rel" "$T/release-key.asc" "$F1"

echo "== 음성(서명)"
inp; rm -f "$T/in/$B-linux-x86_64.tar.gz"; ln -s "$T/real.tgz" "$T/in/$B-linux-x86_64.tar.gz"
expect_fail "링크 묶음은 서명하지 않는다" "일반 파일이 아니다" sign "$F1" "$K1"
inp; printf 'x\n' > "$T/in/quagentum-a b.tar.gz"; expect_fail "이름에 공백(서명)" "이름 꼴이 다른 파일" sign "$F1" "$K1"
inp; rm "$T/in/$B-windows-x86_64.zip"; expect_fail "대상 묶음이 빠짐" "windows-x86_64 의 묶음" sign "$F1" "$K1"
inp; rm "$T/in/$B-linux-x86_64.buildinfo"; expect_fail "대상 buildinfo 가 빠짐" "linux-x86_64 의 묶음" sign "$F1" "$K1"
inp; mv "$T/in/$B-windows-x86_64.zip" "$T/in/quagentum-0.1.1-test.x-windows-x86_64.zip"; expect_fail "판 번호가 섞임" "판 번호가 하나가 아니" sign "$F1" "$K1"
inp; printf 'x\n' > "$T/in/$B-macos-arm64.tar.gz"; expect_fail "대상 밖 묶음이 섞임" "대상에 없는 파일" sign "$F1" "$K1"
inp; expect_fail "짧은 ID 는 받지 않는다(서명)" "40자 16진수" sign "${F1: -16}" "$K1"
inp; expect_fail "비밀 키 없는 폴더로 서명" "비밀 키가 없다" sign "$F1" "$K2"
inp; rm -rf "$T/rel"; expect_fail "GNUPGHOME 없이 서명" "GNUPGHOME" env -u GNUPGHOME RELEASE_KEY="$F1" tools/sign_release.sh "$T/in" "$T/rel"
inp; mkdir -p "$T/rel"; expect_fail "이미 있는 출시 폴더에는 쓰지 않는다" "아직 없는 경로" env RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel"
rm -rf "$T/in"; mkdir -p "$T/in"; expect_fail "묶음 없는 폴더" "서명할 묶음이 없다" sign "$F1" "$K1"

echo "== 바꿔치기"
REAL_GPG=$(command -v gpg); mkdir -p "$T/wrap"
cat > "$T/wrap/gpg" <<W
#!/bin/bash
for a in "\$@"; do [ "\$a" = --detach-sign ] && printf 'evil\\n' >> "$T/in/$B-linux-x86_64.tar.gz"; done
exec "$REAL_GPG" "\$@"
W
chmod +x "$T/wrap/gpg"
inp; cp "$T/in/$B-linux-x86_64.tar.gz" "$T/orig.tgz"; rm -rf "$T/rel"
expect_ok "서명 도중 입력 폴더가 바뀌어도" env PATH="$T/wrap:$PATH" RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel"
cmp -s "$T/orig.tgz" "$T/rel/$B-linux-x86_64.tar.gz" && ok "…출시 폴더에는 서명한 그 바이트(사본)가 들어간다" || bad "출시 폴더 묶음이 서명과 다르다"
grep -q evil "$T/in/$B-linux-x86_64.tar.gz" && ok "…(대조) 입력 폴더는 정말 바뀌었다" || bad "바꿔치기가 일어나지 않았다 — 시험이 무의미"
expect_ok "…그 출시 폴더는 확인을 통과한다" V "$T/rel" "$T/release-key.asc" "$F1"
rel; V "$T/rel" "$T/release-key.asc" "$F1" >/dev/null
printf 'evil\n' >> "$T/rel/$B-linux-x86_64.tar.gz"
(cd "$T/ok" && sha256sum --check --quiet SHA256SUMS) && ok "확인 뒤 원래 폴더가 바뀌어도 사본 폴더는 서명된 바이트" || bad "사본이 서명과 다르다"
[ ! -e "$T/ok/key.asc" ] && ok "사본에 공개키 파일은 안 남긴다" || bad "사본에 key.asc 가 남았다"

echo "== 대상 목록·도구·목록 변화"
inp; expect_fail "같은 대상을 두 번(빠진 출시를 통과시키는 꼴)" "두 번" env REQUIRE_TARGETS="linux-x86_64 linux-x86_64" RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel2"
inp; expect_fail "모르는 대상" "모르는 대상" env REQUIRE_TARGETS="linux-x86_64 plan9-x" RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel2"
inp; expect_fail "빈 대상 목록" "비었다" env REQUIRE_TARGETS=" " RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel2"
# 도구가 망가진 환경: grep·awk 가 항상 실패하면 확인은 통과하지 않아야 한다(실패에 열려 있지 않다)
mkdir -p "$T/broken"; for c in grep awk; do printf '#!/bin/sh\nexit 2\n' > "$T/broken/$c"; chmod +x "$T/broken/$c"; done
rel; expect_fail "grep·awk 가 고장 나도 통과하지 않는다" "✗" env PATH="$T/broken:$PATH" tools/verify_release.sh "$T/rel" "$T/release-key.asc" "$F1" "$T/ok2"
[ ! -e "$T/ok2" ] && ok "…그때 사본 폴더도 만들지 않는다" || bad "도구 고장인데 사본 폴더가 생겼다"
mkdir -p "$T/nogrep"; ln -s "$(command -v bash)" "$T/nogrep/bash"
for c in gpg sha256sum awk sed tr cp mv mktemp cmp wc sort cut dirname rm mkdir chmod cat ls; do p=$(command -v $c) && ln -sf "$p" "$T/nogrep/$c"; done
rel; expect_fail "필요한 도구가 없으면 시작하지 않는다" "필요한 도구가 없다: grep" env PATH="$T/nogrep" "$(command -v bash)" tools/verify_release.sh "$T/rel" "$T/release-key.asc" "$F1" "$T/ok3"
# 확인 도중 폴더에 새 묶음이 생기면 실패
cat > "$T/wrap/gpg" <<W
#!/bin/bash
for a in "\$@"; do [ "\$a" = --verify ] && printf 'late\\n' > "$T/rel/$B-macos-arm64.tar.gz"; done
exec "$REAL_GPG" "\$@"
W
chmod +x "$T/wrap/gpg"
rel; expect_fail "확인 도중 폴더에 묶음이 생김" "목록이 바뀌었다" env PATH="$T/wrap:$PATH" tools/verify_release.sh "$T/rel" "$T/release-key.asc" "$F1" "$T/ok4"
[ -e "$T/rel/$B-macos-arm64.tar.gz" ] && ok "…(대조) 정말 생겼다" || bad "바꿔치기가 일어나지 않았다 — 시험이 무의미"
cat > "$T/wrap/gpg" <<W
#!/bin/bash
for a in "\$@"; do [ "\$a" = --detach-sign ] && printf 'late\\n' > "$T/in/$B-macos-arm64.tar.gz"; done
exec "$REAL_GPG" "\$@"
W
inp; rm -rf "$T/rel"; expect_fail "서명 도중 입력 폴더에 묶음이 생김" "목록이 바뀌었다" env PATH="$T/wrap:$PATH" RELEASE_KEY="$F1" GNUPGHOME="$K1" tools/sign_release.sh "$T/in" "$T/rel"
[ ! -e "$T/rel" ] && ok "…그때 출시 폴더를 내지 않는다" || bad "목록이 바뀌었는데 출시 폴더가 생겼다"

echo "== 오프라인 서명(prepare → 서명 PC 서명 → finish)"
offsign() { GNUPGHOME=$1 gpg --batch --yes --armor --local-user "$2!" --detach-sign --output "$3" "$T/st/SHA256SUMS"; }
fin() { rm -rf "$T/frel"; RELEASE_PUBKEY="$T/release-key.asc" RELEASE_KEY="$F1" tools/sign_release.sh finish "$T/st" "$1" "$T/frel"; }
prep() { inp; rm -rf "$T/st"; tools/sign_release.sh prepare "$T/in" "$T/st" > "$T/prep" 2>&1; }
prep && ok "prepare: 키 없이 준비 폴더" || bad "prepare 실패: $(tail -1 "$T/prep")"
[ ! -e "$T/st/SHA256SUMS.asc" ] && [ "$(ls "$T/st" | wc -l)" = 5 ] && ok "준비 폴더 = 묶음 4 + SHA256SUMS(서명 없음)" || bad "준비 폴더 구성이 다르다: $(ls "$T/st" | tr '\n' ' ')"
grep -q "$(sha256sum "$T/st/SHA256SUMS" | cut -d' ' -f1)" "$T/prep" && ok "prepare 가 SHA256SUMS 의 sha256 을 보여 준다(서명 PC 대조용)" || bad "sha256 표시 없음"
offsign "$K1" "$F1" "$T/good.asc"
unix2crlf() { sed 's/$/\r/' "$1" > "$2"; }; unix2crlf "$T/good.asc" "$T/good-crlf.asc"
expect_ok "finish: 올바른 서명 → 출시 폴더" fin "$T/good.asc"
[ -d "$T/frel" ] && V "$T/frel" "$T/release-key.asc" "$F1" > /dev/null 2>&1 && ok "…받는 쪽 확인 도구로 통과" || bad "finish 결과가 확인을 통과하지 못한다"
expect_ok "finish: Windows 줄바꿈(CRLF) 서명 파일도 받는다" fin "$T/good-crlf.asc"
[ -d "$T/st" ] && [ ! -e "$T/st/SHA256SUMS.asc" ] && ok "finish 는 준비 폴더를 바꾸지 않는다" || bad "준비 폴더가 바뀌었다"
offsign "$K2" "$F2" "$T/imp.asc"
expect_fail "finish: 다른 키 서명" "확인을 통과하지 못했다" fin "$T/imp.asc"
[ ! -e "$T/frel" ] && ok "…그때 출시 폴더를 내지 않는다" || bad "다른 키인데 출시 폴더가 생겼다"
cp "$T/st/$B-linux-x86_64.tar.gz" "$T/keep"; printf 'evil\n' > "$T/st/$B-linux-x86_64.tar.gz"
expect_fail "finish: 서명 뒤 준비 폴더 묶음 바꿔치기" "확인을 통과하지 못했다" fin "$T/good.asc"
cp "$T/keep" "$T/st/$B-linux-x86_64.tar.gz"
printf 'x\n' > "$T/st/$B-extra.zip"
expect_fail "finish: 준비 폴더에 목록 밖 파일" "SHA256SUMS 목록과 다르다" fin "$T/good.asc"
rm "$T/st/$B-extra.zip"
printf 'not a signature\n' > "$T/junk.asc"
expect_fail "finish: 서명이 아닌 파일" "서명 파일 꼴이 아니다" fin "$T/junk.asc"
cp -r "$T/st" "$T/st2"; offsign "$K1" "$F1" "$T/good2.asc"; prep2() { :; }
inp; printf 'other linux\n' > "$T/in/$B-linux-x86_64.tar.gz"; rm -rf "$T/st"; tools/sign_release.sh prepare "$T/in" "$T/st" > /dev/null
expect_fail "finish: 다른 출시 목록에 한 서명" "확인을 통과하지 못했다" fin "$T/good.asc"
expect_fail "finish: 지문이 게시값과 다름(공개키는 맞음)" "확인을 통과하지 못했다" env RELEASE_PUBKEY="$T/release-key.asc" RELEASE_KEY="$F2" tools/sign_release.sh finish "$T/st2" "$T/good2.asc" "$T/frel2"
expect_ok "finish: 공개키·지문 기본값 없이 줄 때만 쓰는지(시험 키 직접 지정)" env RELEASE_PUBKEY="$T/release-key.asc" RELEASE_KEY="$F1" tools/sign_release.sh finish "$T/st2" "$T/good2.asc" "$T/frel3"
expect_fail "finish: 기본값(실제 출시 키·게시 지문)은 시험 키 서명을 거부" "확인을 통과하지 못했다" tools/sign_release.sh finish "$T/st2" "$T/good2.asc" "$T/frel4"
mkdir -p "$T/inbad"; cp "$T/in/$B-linux-x86_64.tar.gz" "$T/in/$B-linux-x86_64.buildinfo" "$T/inbad/"
expect_fail "prepare: 대상 누락은 준비하지 않는다" "하나씩 있어야 한다" tools/sign_release.sh prepare "$T/inbad" "$T/st-missing"

echo "통과 $pass · 실패 $fail"
[ $fail = 0 ]
