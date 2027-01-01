#!/usr/bin/env bash
# 배포 묶음: dist/quagentum-<ver>-linux-x86_64.tar.gz + SHA256SUMS
# 받는 쪽은 Python 3 만 있으면 된다 — Node 와 공유 라이브러리를 묶음에 넣고 rpath 로 묶음 안을 먼저 보게 한다.
# 이 스크립트는 묶음과 SHA256SUMS 만 만든다. 서명과 게시는 따로 한다(docs/CHANNELS.md).
set -euo pipefail
cd "$(dirname "$0")/.."
NODE_VER=${NODE_VER:-v22.24.0}
LAB_SRC_DIR=${LAB_SRC:-node}
REL=${REL:-build-rel}   # tools/build_release.sh 결과(Ubuntu 22.04·glibc 2.35 빌드)
IMG=${IMG:-quagentum-release:2}   # docker/Dockerfile.release (재현 빌드용 고정 설계도) — repro_check 는 새로 만든 확인용 이미지를 넘긴다
VER=${VER:-0.1.0-test.$(git rev-parse --short HEAD)}
NAME=quagentum-$VER-linux-x86_64
# HOME 이 없는 환경(systemd 유닛·cron)에서도 돈다 — 계정 정보에서 홈 폴더를 찾는다
CACHE=${CACHE:-${XDG_CACHE_HOME:-${HOME:-$(getent passwd "$(id -u)" | cut -d: -f6)}/.cache}/quagentum-release}; DIST=$(realpath -m "${DIST:-dist}")  # 재현 확인(tools/repro_check.sh)은 따로 된 폴더에 만든다
mkdir -p "$CACHE" "$DIST"
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
R=$STAGE/$NAME; mkdir -p "$R"/{build/bin,lib,miner,tools,agent,bin}

tools/ensure_image.sh "$IMG"   # 없으면 보관본에서 불러오거나 docker/ 설계도로 만든다
# 1) Node — 공식 SHASUMS256 와 대조해서만 쓴다
NT=node-$NODE_VER-linux-x64.tar.xz
[ -f "$CACHE/$NT" ] || curl -fsS -o "$CACHE/$NT" "https://nodejs.org/dist/$NODE_VER/$NT"
curl -fsS -o "$CACHE/SHASUMS256-$NODE_VER.txt" "https://nodejs.org/dist/$NODE_VER/SHASUMS256.txt"
(cd "$CACHE" && grep " $NT\$" "SHASUMS256-$NODE_VER.txt" | sha256sum -c --status) || { echo "node 검증값 불일치" >&2; exit 1; }
tar -xJf "$CACHE/$NT" -C "$R" && mv "$R/node-$NODE_VER-linux-x64" "$R/node"
rm -rf "$R/node/include" "$R/node/share" "$R/node/lib/node_modules/npm" "$R/node/lib/node_modules/corepack" "$R/node/bin/"{npm,npx,corepack}

# 2) 노드·서명 도구·채굴 라이브러리. libstdc++·libgcc 는 정적 링크라 빼고, libevent·sqlite 는 «빌드한 이미지»에서 꺼낸다
#    (빌드 서버 기본 판은 glibc 2.38 을 요구해 22.04·Debian 12 에서 안 돈다 — 컨테이너 시험에서 확인)
for f in "$REL"/bin/{bitcoind,bitcoin-cli,quagentum-pq} "$REL"/lib/libwork.so; do [ -f "$f" ] || { echo "없음: $f (tools/build_release.sh 먼저)" >&2; exit 1; }; done
cp "$REL"/bin/{bitcoind,bitcoin-cli,quagentum-pq} "$R/build/bin/"; cp "$REL/lib/libwork.so" "$R/lib/"
docker run --rm --network none -v "$R/lib:/out" "$IMG" sh -c 'for l in libevent_core-2.1.so.7 libevent_extra-2.1.so.7 libevent_pthreads-2.1.so.7 libsqlite3.so.0; do cp -L /usr/lib/x86_64-linux-gnu/$l /out/; done'
# patchelf·strip 은 고정 이미지 안에서(재현 빌드) — 빌드하는 컴퓨터의 도구 판이 바뀌어도 같은 바이트가 나오게
docker run --rm --network none -v "$R:/r" "$IMG" sh -c 'set -e
for f in /r/build/bin/*; do patchelf --set-rpath "\$ORIGIN/../../lib" "$f"; strip --strip-unneeded "$f"; done
for f in /r/lib/*.so*; do patchelf --set-rpath "\$ORIGIN" "$f"; done'
# 묶음 전체가 glibc 2.35 이하만 요구하는지 — 넘으면 만들지 않는다
MAXG=$(for f in "$R"/build/bin/* "$R"/lib/*; do objdump -T "$f" | grep -oE 'GLIBC_[0-9.]+'; done | sed 's/GLIBC_//' | sort -Vu | tail -1)
[ "$(printf '%s\n2.35\n' "$MAXG" | sort -V | tail -1)" = 2.35 ] || { echo "glibc $MAXG 를 요구하는 파일이 있음 — 2.35 이하여야 함" >&2; exit 1; }
for f in "$R"/build/bin/* "$R"/lib/*; do ! ldd "$f" | grep -q 'libstdc++' || { echo "libstdc++ 동적 링크: $f" >&2; exit 1; }; done

# 3) 채굴기·에이전트(시험 파일 제외)
cp miner/agent_miner.py miner/guard.py "$R/miner/"; cp tools/rpc.py tools/worklib.py "$R/tools/"
cp agent/*.js agent/package.json agent/README.md agent/SKILL.md agent/policy.example.json "$R/agent/"
# 에이전트가 불러오는 바깥 파일(AIC SDK·계산 엔진) — 목록은 import 를 따라가 만든다. 빠지면 coin-agent 가 시작조차 못 한다
DEPS=$(node tools/agent_deps.mjs) || { echo "에이전트 의존 목록 실패" >&2; exit 1; }
printf '%s\n' "$DEPS" | grep -Eq '(^|/)\.\.(/|$)|^/' && { echo "의존 목록에 저장소 밖 경로" >&2; exit 1; }
printf '%s\n' "$DEPS" | while read -r f; do [ -n "$f" ] || continue; mkdir -p "$R/$(dirname "$f")"; cp "$f" "$R/$f"; done
cat > "$R/bin/coin-agent" <<'SH'
#!/bin/sh
D=$(dirname "$(readlink -f "$0")")/..
exec "$D/node/bin/node" "$D/agent/cli.js" "$@"
SH
chmod 755 "$R/bin/coin-agent"
# 설치기는 링크·특수 파일이 든 묶음을 거부한다 — 만들 때부터 없어야 한다
L=$(find "$R" ! -type f ! -type d); [ -z "$L" ] || { echo "묶음에 링크·특수 파일: $L" >&2; exit 1; }
# 라이선스 고지: 남의 코드 원문을 LICENSES/ 에. libevent 원문은 묶음에 넣은 라이브러리를 꺼낸 그 이미지에서
docker run --rm --network none "$IMG" sh -c 'cat /usr/share/doc/libevent-2.1-7*/copyright' > "$STAGE/libevent.txt"
python3 -I tools/notices.py write --target linux --out "$R" --extra "libevent=$STAGE/libevent.txt"
python3 -I tools/notices.py check --target linux "$R" || { echo "라이선스 고지 빠짐" >&2; exit 1; }
echo "$VER" > "$R/VERSION"
(cd "$R" && find . -type f ! -name MANIFEST.sha256 -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256)

# 4) 묶음과 검증값(재현 빌드). 같은 입력이면 같은 묶음: 순서·소유자·권한·시각을 고정하고, tar·gzip 도 고정 이미지 것을 쓴다.
#    시각은 소스 커밋 시각(SOURCE_DATE_EPOCH) — 언제 다시 만들어도 같고, 바깥 사람도 git 에서 같은 값을 얻는다.
SDE=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct HEAD)}
docker run --rm --network none -v "$STAGE:/s:ro" -v "$DIST:/d" "$IMG" \
  tar --sort=name --owner=0 --group=0 --numeric-owner --mode='u+rw,go+r,go-w' --mtime="@$SDE" -C /s -czf "/d/$NAME.tar.gz" "$NAME"
python3 -I tools/notices.py check --target linux "$DIST/$NAME.tar.gz" || { rm -f "$DIST/$NAME.tar.gz"; exit 1; }
(cd "$DIST" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" && sha256sum quagentum-*.tar.gz > SHA256SUMS)
# 재현 기록: 같은 묶음을 다시 만들려면 무엇이 같아야 하는지 — tools/repro_check.sh 가 이 값으로 대조한다
{ echo "name=$NAME"; echo "target=linux"; echo "repo_commit=$(git rev-parse HEAD)"; echo "node_source_commit=$(git -C "$LAB_SRC_DIR" rev-parse HEAD)"
  echo "source_date_epoch=$SDE"; echo "dockerfile_sha256=$(sha256sum docker/Dockerfile.release | cut -d' ' -f1)"
  echo "toolchain_lock_sha256=$(sha256sum docker/release-toolchain.lock | cut -d' ' -f1)"; echo "nodejs=$NODE_VER $(grep " $NT\$" "$CACHE/SHASUMS256-$NODE_VER.txt" | cut -d' ' -f1)"
  for f in bin/bitcoind bin/bitcoin-cli bin/quagentum-pq lib/libwork.so; do echo "input_sha256 $f=$(sha256sum "$REL/$f" | cut -d' ' -f1)"; done
  echo "bundle_sha256=$(cut -d' ' -f1 "$DIST/$NAME.tar.gz.sha256")"; } > "$DIST/$NAME.buildinfo"
ls -la "$DIST/$NAME.tar.gz"; cat "$DIST/$NAME.tar.gz.sha256"
