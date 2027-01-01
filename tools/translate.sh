#!/bin/bash
# 사용: tools/translate.sh — 화면 지갑 번역 원본을 지금 소스에 맞춘다(네트워크 차단 컨테이너).
#  1) upstream 절차(share/qt/translate.cmake): 노드 문구 → src/qt/bitcoinstrings.cpp, 전체 → locale/bitcoin_en.ts·.xlf
#  2) 함께 넣는 다른 언어(ts_files.cmake 에 적힌 것)를 같은 소스로 lupdate -no-obsolete — 바뀐 원문의 옛 번역은 버려지고
#     그 문구는 새 영어 원문으로 보인다
#  3) 한국어 번역의 이름·단위를 Quagentum 것으로(tools/qgtm_ko_terms.py)
# 넣는 언어는 en·ko 뿐이다. 나머지는 비트코인 문구를 옮긴 것이라 Quagentum 문구로 다시 번역할 때까지 넣지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=${SRC:-node}
tools/ensure_image.sh quagentum-gui:1; tools/ensure_image.sh quagentum-translate:1
Q=/usr/lib/qt6/bin
docker run --rm --network none --name quagentum-translate -v "$PWD/$SRC:/src" -v "$PWD/tools:/tools:ro" -w /tmp quagentum-translate:1 bash -c "
set -e
cmake -D PROJECT_SOURCE_DIR=/src -D 'COPYRIGHT_HOLDERS=The %s developers' -D LCONVERT_EXECUTABLE=$Q/lconvert \
      -D LUPDATE_EXECUTABLE=$Q/lupdate -D XGETTEXT_EXECUTABLE=\$(command -v xgettext) -P /src/share/qt/translate.cmake
cd /src/src/qt/locale
langs=\$(sed -n 's/^ *bitcoin_\(.*\)\.ts\$/\1/p' ts_files.cmake | grep -vx en)
for l in \$langs; do
  $Q/lupdate -silent -no-obsolete -I /src/src -locations relative ../forms/*.ui \$(find .. -path ../locale -prune -o \( -name '*.h' -o -name '*.cpp' -o -name '*.mm' \) -print) \
    -ts bitcoin_\$l.ts
done
python3 -I /tools/qgtm_ko_terms.py bitcoin_ko.ts"
