#!/bin/bash
# 공식 벡터 대조. 기본은 노드에 들어간 라이브러리 그대로, --sanitize 는 같은 소스를 메모리·정의되지 않은 동작 검사로 다시 빌드.
set -euo pipefail; cd "$(dirname "$0")/.."; B=${LAB_BUILD:-build-q} S=${LAB_SRC:-node}; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; chmod 755 "$T"
BOX=(docker run --rm --network none --cpus 1 --memory 1g --cap-drop ALL)
if [ "${1:-}" = --sanitize ]; then
  "${BOX[@]}" -v "$PWD/$S/src/crypto/pq:/p:ro" -v "$PWD/tests:/t:ro" quagentum-build:1 bash -ec 'cd /tmp
   for f in mldsa/mldsa_native slhdsa/{sha2_256,sha2_512,sha3_api,sha3_f1600,slh_dsa,slh_sha2,slh_shake}; do gcc -std=c99 -O1 -g -fPIC -fno-strict-aliasing -fsanitize=address,undefined -fno-sanitize-recover=all -DMLD_CONFIG_FILE="\"/p/mldsa_config.h\"" -I/p -c /p/$f.c -o $(basename $f).o; done
   gcc -shared -fsanitize=address,undefined -o pq.so *.o
   LD_PRELOAD="$(gcc -print-file-name=libasan.so) $(gcc -print-file-name=libubsan.so)" ASAN_OPTIONS=detect_leaks=0 python3 -B /t/pq_vectors_test.py /tmp/pq.so'
else
  "${BOX[@]}" -v "$PWD/$B:/b:ro" -v "$T:/o" --cap-add DAC_OVERRIDE quagentum-build:1 gcc -shared -o /o/pq.so -Wl,--whole-archive /b/lib/libquagentum_pqsig.a -Wl,--no-whole-archive
  "${BOX[@]}" -v "$PWD/tests:/t:ro" -v "$T:/o:ro" quagentum-run:1 python3 -B /t/pq_vectors_test.py /o/pq.so
fi
