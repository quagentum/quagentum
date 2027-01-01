#!/bin/bash
# 맥 바이너리 4개 확인 — tools/mac/verify_macho.sh <x86_64|arm64> <폴더(bin/·lib/)> <이미지:태그>
# 빌드(build_mac.sh) 끝과 묶음(release_mac.sh) 직전에 같은 검사를 돈다 — 묶음은 빌드 단계를 믿지 않는다.
#  · 대상 CPU · 최소 macOS 14.0 · 바깥 라이브러리가 정확히 libSystem·libc++ 뿐(이름을 하나하나 적는다 — 프레임워크가 필요해지면 여기 더한다)
#  · libwork 의 자기 이름은 @rpath/libwork.so 여야 한다(빌드 경로가 박히면 걸린다)
#  · arm64: ad-hoc 서명이 있고 페이지 해시가 지금 바이트와 맞아야 한다(tools/mac/check_sig.py) — 애플 실리콘은 아니면 죽인다
#  · llvm-objdump 출력을 못 읽으면 통과가 아니라 실패다
set -euo pipefail; cd "$(dirname "$0")/../.."
A=${1:?arch} D=$(realpath -m "${2:?폴더}") IMG=${3:?이미지}
case "$A" in x86_64) want=X86_64 ;; arm64) want=ARM64 ;; *) echo "arch 는 x86_64 또는 arm64" >&2; exit 2 ;; esac
OK='^(/usr/lib/libSystem\.B\.dylib|/usr/lib/libc\+\+\.1\.dylib)$'
FILES=(bin/bitcoind bin/bitcoin-cli bin/quagentum-pq lib/libwork.so)
for r in "${FILES[@]}"; do
  f=$D/$r; [ -f "$f" ] || { echo "✗ 없음: $f" >&2; exit 1; }
  info=$(docker run --rm --network none -v "$D:/o:ro" "$IMG" bash -c "llvm-objdump --macho --private-headers /o/$r; echo ===; llvm-objdump --macho --dylibs-used /o/$r")
  cpu=$(grep -m1 -A3 'Mach header' <<<"$info" | awk 'NR==3{print $2}')
  minos=$(awk '/cmd LC_BUILD_VERSION/{b=1} b&&/minos/{print $2; exit}' <<<"$info")
  all=$(sed -n '/^===/,$p' <<<"$info" | awk 'NR>2 && /^\t/{print $1}' | sort -u)
  deps=$(grep -vxF '@rpath/libwork.so' <<<"$all" || true)
  sig=$(grep -c 'cmd LC_CODE_SIGNATURE' <<<"$info" || true)
  grep -qx '===' <<<"$info" && grep -qxF /usr/lib/libSystem.B.dylib <<<"$deps" \
    || { echo "✗ $r: llvm-objdump 출력을 읽지 못했다(의존 목록: ${deps:-없음})" >&2; exit 1; }
  # 자기 이름(@rpath/libwork.so)은 libwork 에만 있어야 한다 — 실행 파일이 그걸 가리키면 다른 결함이다
  [ "$r" = lib/libwork.so ] && ! grep -qxF '@rpath/libwork.so' <<<"$all" && { echo "✗ $r: 이름이 @rpath/libwork.so 가 아니다" >&2; exit 1; }
  [ "$r" != lib/libwork.so ] && grep -qxF '@rpath/libwork.so' <<<"$all" && { echo "✗ $r: 실행 파일이 libwork 에 묶였다" >&2; exit 1; }
  bad=$(grep -vE "$OK" <<<"$deps" | grep -v '^$' || true)
  printf '%s  %s  cpu=%s minos=%s 서명=%s %s\n' "$r" "$(du -h "$f" | cut -f1)" "$cpu" "$minos" "$sig" "${bad:+추가 라이브러리 필요: $bad}"
  [ -z "$bad" ] && [ "$minos" = 14.0 ] && [ "$cpu" = "$want" ] \
    || { echo "✗ $r: cpu=$cpu(기대 $want) minos=$minos ${bad:+라이브러리 $bad}" >&2; exit 1; }
done
# 서명 뒤 llvm-strip 이 파일을 바꾼다. llvm-objcopy/strip 은 Mach-O ad-hoc 서명을 다시 계산하지만(LLVM 15+), 그 «보장»은 여기서 실제로 잰다
[ "$A" != arm64 ] || python3 -I tools/mac/check_sig.py "${FILES[@]/#/$D/}"
