#!/usr/bin/env bash
# Windows 묶음: dist/quagentum-<ver>-windows-x86_64.zip (+ .sha256)
# 받는 쪽은 아무것도 설치할 필요가 없다: Node(공식 zip)·Python(공식 embeddable zip)을 묶음에 넣는다. 둘 다 고정한 검증값과 대조한다.
# 묶음과 SHA256SUMS 만 만든다. 서명과 게시는 따로 한다(docs/CHANNELS.md).
set -euo pipefail
cd "$(dirname "$0")/.."
NODE_VER=v22.24.0
NODE_ZIP=node-$NODE_VER-win-x64.zip
NODE_SHA=4263b6f719b291ceec663d4416100e745429f3981e76eb97d362409e635e3366   # nodejs.org/dist/v22.24.0/SHASUMS256.txt
PY_VER=3.14.11
PY_ZIP=python-$PY_VER-embed-amd64.zip
PY_SHA=52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964     # python.org 배포 API 의 sha256_sum
WIN=${WIN:-build-win}      # tools/build_win.sh 결과
VER=${VER:-0.1.0-test.$(git rev-parse --short HEAD)}
NAME=quagentum-$VER-windows-x86_64
IMG=${IMG:-quagentum-win:2}   # docker/Dockerfile.win (재현 빌드용 고정 설계도) — 라이선스 원문·zip 을 이 이미지에서
# HOME 이 없는 환경(systemd 유닛·cron)에서도 돈다 — 계정 정보에서 홈 폴더를 찾는다
CACHE=${CACHE:-${XDG_CACHE_HOME:-${HOME:-$(getent passwd "$(id -u)" | cut -d: -f6)}/.cache}/quagentum-release}; DIST=$(realpath -m "${DIST:-dist}"); mkdir -p "$CACHE" "$DIST"
STAGE=$(mktemp -d); trap 'rm -rf "$STAGE"' EXIT
R=$STAGE/$NAME; mkdir -p "$R"/{build/bin,lib,miner,tools,agent}

tools/ensure_image.sh "$IMG"   # 없으면 보관본에서 불러오거나 docker/ 설계도로 만든다
get() {   # get FILE URL SHA — 캐시에 있어도 매번 대조한다
  if [ ! -f "$CACHE/$1" ]; then curl -fsS --proto '=https' -o "$CACHE/$1.part" "$2"; mv "$CACHE/$1.part" "$CACHE/$1"; fi
  echo "$3  $CACHE/$1" | sha256sum -c --status || { echo "검증값 불일치: $1" >&2; rm -f "$CACHE/$1"; exit 1; }
}
get "$NODE_ZIP" "https://nodejs.org/dist/$NODE_VER/$NODE_ZIP" "$NODE_SHA"
get "$PY_ZIP" "https://www.python.org/ftp/python/$PY_VER/$PY_ZIP" "$PY_SHA"

# 1) Node: node.exe 하나면 된다(npm 불필요). 라이선스는 함께 둔다
mkdir -p "$R/node"; unzip -q -j "$CACHE/$NODE_ZIP" "node-$NODE_VER-win-x64/node.exe" "node-$NODE_VER-win-x64/LICENSE" -d "$R/node"
# 2) Python embeddable: 표준 라이브러리만 쓰는 채굴기에 충분하다. ._pth 는 그대로 둔다(사용자 site-packages 를 보지 않게)
mkdir -p "$R/python"; unzip -q "$CACHE/$PY_ZIP" -d "$R/python"
[ -f "$R/python/python.exe" ] || { echo "python.exe 없음" >&2; exit 1; }

# 3) 노드·서명 도구·채굴 라이브러리(교차 빌드, 시스템 DLL 만 요구 — build_win.sh 가 검사함)
for f in "$WIN"/bin/{bitcoind,bitcoin-cli,quagentum-pq}.exe "$WIN/lib/work.dll"; do [ -f "$f" ] || { echo "없음: $f (tools/build_win.sh 먼저)" >&2; exit 1; }; done
cp "$WIN"/bin/{bitcoind,bitcoin-cli,quagentum-pq}.exe "$R/build/bin/"; cp "$WIN/lib/work.dll" "$R/lib/"

# 4) 채굴기·에이전트(시험 파일 제외) — 리눅스 묶음과 같은 목록
cp miner/agent_miner.py miner/guard.py "$R/miner/"; cp tools/rpc.py tools/worklib.py "$R/tools/"
cp agent/*.js agent/minetest.mjs agent/minepublic.mjs agent/package.json agent/README.md agent/SKILL.md agent/policy.example.json "$R/agent/"
DEPS=$(node tools/agent_deps.mjs) || { echo "에이전트 의존 목록 실패" >&2; exit 1; }
printf '%s\n' "$DEPS" | grep -Eq '(^|/)\.\.(/|$)|^/' && { echo "의존 목록에 저장소 밖 경로" >&2; exit 1; }
printf '%s\n' "$DEPS" | while read -r f; do [ -n "$f" ] || continue; mkdir -p "$R/$(dirname "$f")"; cp "$f" "$R/$f"; done
# minetest 가 부르는 것도 목록에 들어 있는지(aic sdk·policy·util) — 없으면 만들지 않는다
for f in aic/sdk/aic.js agent/policy.js agent/util.js; do [ -f "$R/$f" ] || { echo "묶음에 없음: $f" >&2; exit 1; }; done

# 5) 실행 파일: 더블클릭용 채굴 시험·공개 시험망 채굴 + 명령줄 coin-agent. CRLF 로 쓴다(cmd.exe)
printf '%s\r\n' '@echo off' 'rem Quagentum - mining test on this PC (local test chain, nothing leaves this computer). Ctrl+C stops it.' \
  'setlocal' 'set "D=%~dp0"' '"%D%node\node.exe" "%D%agent\minetest.mjs" %*' 'if errorlevel 1 pause' > "$R/mine-test.cmd"
printf '%s\r\n' '@echo off' 'rem Quagentum - mine on the public test network (finds peers by DNS seed, coins have no value). Ctrl+C stops it.' \
  'setlocal' 'set "D=%~dp0"' '"%D%node\node.exe" "%D%agent\minepublic.mjs" %*' 'if errorlevel 1 pause' > "$R/mine-public.cmd"
printf '%s\r\n' '@echo off' 'setlocal' 'set "D=%~dp0"' '"%D%node\node.exe" "%D%agent\cli.js" %*' > "$R/coin-agent.cmd"
cp tools/win/README.txt "$R/README.txt"

L=$(find "$R" ! -type f ! -type d); [ -z "$L" ] || { echo "묶음에 링크·특수 파일: $L" >&2; exit 1; }
# 라이선스 고지: libevent 는 depends 가 받아 정적 링크한 그 원본에서, winpthreads 는 교차 컴파일러 이미지에서
tar -xOzf "$WIN/dep/sources/libevent-2.1.12-stable.tar.gz" libevent-2.1.12-stable/LICENSE > "$STAGE/libevent.txt"
docker run --rm --network none "$IMG" cat /usr/share/doc/mingw-w64-x86-64-dev/copyright > "$STAGE/winpthreads.txt"
python3 -I tools/notices.py write --target windows --out "$R" --extra "libevent=$STAGE/libevent.txt" --extra "winpthreads=$STAGE/winpthreads.txt"
python3 -I tools/notices.py check --target windows "$R" || { echo "라이선스 고지 빠짐" >&2; exit 1; }
echo "$VER" > "$R/VERSION"
(cd "$R" && find . -type f ! -name MANIFEST.sha256 -print0 | sort -z | xargs -0 sha256sum > MANIFEST.sha256)

# 6) zip(재현 빌드) — 이름순·시각(소스 커밋 시각)·권한 고정, 고정 이미지 안의 python3 로. 같은 입력이면 같은 묶음
SDE=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct HEAD)}
docker run --rm --network none -e SOURCE_DATE_EPOCH="$SDE" -v "$STAGE:/s:ro" -v "$DIST:/d" -v "$PWD/tools/zip_det.py:/zip_det.py:ro" "$IMG" \
  python3 -I /zip_det.py /s "$NAME" "/d/$NAME.zip" >/dev/null
python3 -I tools/notices.py check --target windows "$DIST/$NAME.zip" || { rm -f "$DIST/$NAME.zip"; exit 1; }
(cd "$DIST" && sha256sum "$NAME.zip" > "$NAME.zip.sha256")
# 재현 기록 — tools/repro_check.sh against 가 이 값으로 대조한다
{ echo "name=$NAME"; echo "target=windows"; echo "repo_commit=$(git rev-parse HEAD)"; echo "node_source_commit=$(git -C "${LAB_SRC:-node}" rev-parse HEAD)"
  echo "source_date_epoch=$SDE"; echo "dockerfile_sha256=$(sha256sum docker/Dockerfile.win | cut -d' ' -f1)"
  echo "toolchain_lock_sha256=$(sha256sum docker/win-toolchain.lock | cut -d' ' -f1)"; echo "nodejs=$NODE_VER $NODE_SHA"; echo "python=$PY_VER $PY_SHA"
  for f in bin/bitcoind.exe bin/bitcoin-cli.exe bin/quagentum-pq.exe lib/work.dll; do echo "input_sha256 $f=$(sha256sum "$WIN/$f" | cut -d' ' -f1)"; done
  echo "bundle_sha256=$(cut -d' ' -f1 "$DIST/$NAME.zip.sha256")"; } > "$DIST/$NAME.buildinfo"
ls -la "$DIST/$NAME.zip"; cat "$DIST/$NAME.zip.sha256"
