#!/usr/bin/env bash
# Wine 컨테이너 안에서 돈다. /in/bundle.zip(Windows 묶음), /in/linux.tar.gz(리눅스 묶음 — 블록이 플랫폼을 넘어 받아지는지 보는 짝)
set -uo pipefail
P=0; F=0
ok() { echo "PASS $1"; P=$((P+1)); }
no() { echo "FAIL $1 — ${2:-}"; F=$((F+1)); }
W=/tmp/w; L=/tmp/l; mkdir -p $W $L
unzip -q /in/bundle.zip -d $W && B=$(echo $W/quagentum-*-windows-x86_64) || { echo "FAIL unzip"; exit 1; }
tar -xzf /in/linux.tar.gz -C $L && LB=$(echo $L/quagentum-*-linux-x86_64)
wineboot -i >/dev/null 2>&1; sleep 2
# Wine 의 node.exe 는 표준출력이 유닉스 파이프면 EBADF 로 죽는다(Wine 의 파이프 핸들 문제) — 늘 파일로 받는다
# 반대로 Wine 의 python.exe 는 표준출력이 «파일» 이면 시작하자마자 죽는다(Invalid handle) — 파이썬은 파이프로 받는다.
# 둘 다 쓰는 minetest(node 가 python 을 띄움)는 가상 터미널(script) 아래에서 돌린다. 실제 Windows 에는 없는 Wine 만의 문제다
w() { wine "$@" > /tmp/w.out 2>/dev/null; local r=$?; tr -d '\r' < /tmp/w.out; return $r; }
wp() { wine "$@" 2>/dev/null | tr -d '\r'; }

# 1) 묶음 안 파일이 목록과 같은가
(cd "$B" && sha256sum -c --quiet MANIFEST.sha256) && ok manifest || no manifest
# 2) 실행 파일들이 Windows 에서 뜨는가
w "$B/build/bin/bitcoind.exe" -version | grep -qi 'daemon version' && ok bitcoind-exe || no bitcoind-exe
w "$B/build/bin/bitcoin-cli.exe" -version | grep -q 'RPC client version' && ok bitcoin-cli-exe || no bitcoin-cli-exe
[ "$(w "$B/node/node.exe" -e 'console.log(process.platform)')" = win32 ] && ok node-exe-win32 || no node-exe-win32
[ "$(wp "$B/python/python.exe" -c 'import sys;print(sys.platform)')" = win32 ] && ok python-embed-win32 || no python-embed-win32

# 3) 합의: 같은 입력이면 Windows work.dll 과 리눅스 libwork.so 의 RandomX 해시가 같아야 한다
PYH='import sys;sys.path[:0]=[sys.argv[1]];from worklib import Work;w=Work(b"quagentum-cross-check");print(w.hash(b"block header bytes 0123456789").hex())'
HW=$(wp "$B/python/python.exe" -c "$PYH" "$B/tools"); HL=$(python3 -c "$PYH" "$LB/tools")
[ -n "$HW" ] && [ "$HW" = "$HL" ] && ok "randomx-same-hash ($HW)" || no randomx-same-hash "win=$HW linux=$HL"

# 4) 안전 검사(guard)가 Windows API 로 값을 읽는가. Wine 은 BIOS 정보가 없어 «알 수 없음» → 채굴 거부가 맞다
G=$(wp "$B/python/python.exe" -c 'import sys;sys.path[:0]=[sys.argv[1]];import guard,time;print(guard.machine()[0], guard.available_mb()>0, guard.on_battery(), guard.temperature());o=guard.OtherLoad();o.sample();time.sleep(1);print("load", o.sample() is not None);print(guard.allowed("lab",0)[0], guard.allowed("labreg",1)[0])' "$B/miner")
echo "$G" | sed 's/^/  guard: /'
# Wine 은 호스트의 SMBIOS 를 레지스트리로 넘긴다 → 클라우드 VM 에서는 «cloud(업체 이름)» 이 맞다. 실제 PC 에서는 physical
echo "$G" | head -1 | grep -qE '^(cloud|unknown|virtual) True False None$' && ok guard-windows-backends || no guard-windows-backends "$G"
echo "$G" | grep -q '^load True$' && ok guard-cpu-load || no guard-cpu-load
echo "$G" | tail -1 | grep -q '^False True$' && ok guard-refuses-unknown-machine || no guard-refuses-unknown-machine

# 5) 블록: Windows 노드 + Windows 채굴기(labreg 저부하 방식)로 캔 블록을 리눅스 노드가 받아들이는가
WD=/tmp/wd; LD=/tmp/ld; mkdir -p $WD $LD
"$LB/build/bin/bitcoind" -chain=labreg -datadir=$LD -rpcport=29501 -bind=127.0.0.1:29502 -listen=1 -dnsseed=0 -fixedseeds=0 -printtoconsole=0 -rxcaches=1 -rxthreads=1 -maxtipage=315360000 -daemon=0 >/dev/null 2>&1 &
wine "$B/build/bin/bitcoind.exe" -chain=labreg "-datadir=Z:$WD" -rpcport=29511 -bind=127.0.0.1:29512 -listen=1 -dnsseed=0 -fixedseeds=0 -printtoconsole=0 -rxcaches=1 -rxthreads=1 -maxtipage=315360000 -connect=127.0.0.1:29502 >/dev/null 2>&1 &
WC() { w "$B/build/bin/bitcoin-cli.exe" -chain=labreg "-datadir=Z:$WD" -rpcport=29511 "$@"; }
LC() { "$LB/build/bin/bitcoin-cli" -chain=labreg -datadir=$LD -rpcport=29501 "$@" 2>/dev/null; }
for i in $(seq 90); do WC getblockcount >/dev/null 2>&1 && LC getblockcount >/dev/null && break; sleep 2; done
WC createwallet t >/dev/null 2>&1; A=$(WC -rpcwallet=t getnewaddress)
[ -n "$A" ] && ok "wallet-address ($A)" || no wallet-address
echo "$A" > $WD/addr
timeout 150 wine "$B/python/python.exe" -B "$B/miner/agent_miner.py" --address-file "Z:$WD/addr" --rpcport 29511 --cookie "Z:$WD/labreg/.cookie" --interval 1 --tries 64 --mindisk 1 --datadir "Z:$WD" 2>&1 | tr -d '\r' > /tmp/miner.log
HW=$(WC getblockcount); HL=$(LC getblockcount)
echo "  windows height=$HW linux height=$HL"; tail -3 /tmp/miner.log | sed 's/^/  miner: /'
[ "${HW:-0}" -ge 1 ] 2>/dev/null && ok "windows-miner-found-blocks ($HW)" || no windows-miner-found-blocks "$(tail -5 /tmp/miner.log)"
[ "${HW:-0}" -ge 1 ] 2>/dev/null && [ "$(WC getbestblockhash)" = "$(LC getbestblockhash)" ] && ok linux-node-accepts-windows-blocks || no linux-node-accepts-windows-blocks "win=$HW linux=$HL"
WC stop >/dev/null; LC stop >/dev/null; sleep 5

# 6) 내 PC 채굴 시험 전체 경로(minetest): 노드 둘·지갑·named pipe·채굴기 관리·정지. Wine 은 기계 종류를 모르니 «거부» 상태에서 멈춰야 한다
# 지난 실행이 남긴 «그만» 부탁(한 시간 전)이 새 실행을 멈추면 안 된다
mkdir -p /tmp/mt/agent/run && touch -d '1 hour ago' /tmp/mt/agent/run/stop.request
# 가상 터미널(script) 아래에서 돌린다. 확인한 Wine·script 의 함정 두 가지:
#  ① script 는 표준입력이 끝나면 터미널을 더 비우지 않는다 → 버퍼가 차면 Wine 쪽 쓰기가 전부 멈춘다 → 열린 입력을 준다
#  ② Wine 도우미 프로세스가 터미널을 쥐고 있어 명령이 끝나도 script 가 안 끝난다 → 종료 코드를 파일로 받고 script 를 닫는다
run_pty() { local out=$1 rcf=$2 cmd=$3 sp; rm -f "$rcf"
  script -qefc "$cmd; echo \$? > $rcf" "$out" < <(exec sleep 900 >/dev/null 2>&1) >/dev/null 2>&1 & sp=$!
  while [ ! -s "$rcf" ] && kill -0 $sp 2>/dev/null; do sleep 1; done
  kill -9 $sp 2>/dev/null; wait $sp 2>/dev/null; cat "$rcf" 2>/dev/null || echo 99; }
RC=$(run_pty /tmp/mt.raw /tmp/mt.rc "timeout 400 wine '$B/node/node.exe' '$B/agent/minetest.mjs' --home Z:/tmp/mt --minutes 2")
sed -e 's/\x1b\[[0-9;?]*[a-zA-Z]//g' -e 's/\r//g' /tmp/mt.raw | grep -v '^Script ' > /tmp/mt.log
sed 's/^/  minetest: /' /tmp/mt.log | tail -14
grep -q 'wallet ready for agent pc-mining-test on lab' /tmp/mt.log && ok minetest-wallet-ready || no minetest-wallet-ready
# Wine 가상 터미널은 한글·«·» 를 ?/. 로 바꾼다(실제 Windows 콘솔은 WriteConsoleW 라 그대로) — 판정은 인코딩과 무관한 표식으로
grep -qE 'height 0 (·|\.) peers [12] (·|\.) waiting \(' /tmp/mt.log && ok minetest-status-over-named-pipe || no minetest-status-over-named-pipe
# 가드 거부 = 채굴기 종료 코드 3 + 이유에 이 기계의 클라우드 업체 이름이 적힘
grep -q 'MINING OFF (exit 3)' /tmp/mt.log && grep -qE 'waiting \([A-Z][A-Za-z]' /tmp/mt.log && ok minetest-guard-refuses-here || no minetest-guard-refuses-here
grep -q 'stopped. Start again' /tmp/mt.log && [ $RC -eq 0 ] && ok minetest-clean-stop || no minetest-clean-stop "rc=$RC"
grep -q 'an old stop request from an earlier run was ignored' /tmp/mt.log && ok old-stop-request-ignored || no old-stop-request-ignored
# 6b) 돌고 있는 동안 다른 창에서 «coin-agent stop» → 실제로 멈춘다(같은 시험 체인을 이어서 켠다)
run_pty /tmp/mt2.raw /tmp/mt2.rc "timeout 400 wine '$B/node/node.exe' '$B/agent/minetest.mjs' --home Z:/tmp/mt --minutes 5" >/dev/null &
MT2=$!
for i in $(seq 1 60); do grep -q 'wallet ready' /tmp/mt2.raw 2>/dev/null && break; sleep 3; done; sleep 10
# 돌고 있는 시험을 --reset 으로 지우면 안 된다
wine "$B/node/node.exe" "$B/agent/minetest.mjs" --home Z:/tmp/mt --reset --minutes 1 > /tmp/rs.raw 2>&1; RS=$?; tr -d '\r' < /tmp/rs.raw > /tmp/rs.txt
grep -q 'this mining test is running' /tmp/rs.txt && [ $RS -eq 75 ] && [ -f /tmp/mt/agent/config.json ] && ok reset-refused-while-running || no reset-refused-while-running "rc=$RS $(cat /tmp/rs.txt)"
T0=$(date +%s); S=$(w cmd /c "$B\\coin-agent.cmd" stop --home "Z:/tmp/mt/agent" | tail -1); TS=$(( $(date +%s) - T0 ))
wait $MT2
sed -e 's/\x1b\[[0-9;?]*[a-zA-Z]//g' -e 's/\r//g' /tmp/mt2.raw | grep -v '^Script ' > /tmp/mt2.log
sed 's/^/  minetest2: /' /tmp/mt2.log | tail -5
[ "$S" = stopped ] && grep -q 'agent ended' /tmp/mt2.log && grep -q 'stopped. Start again' /tmp/mt2.log && [ $TS -lt 60 ] && ok "coin-agent-stop-while-running (${TS}s)" || no coin-agent-stop-while-running "cli=$S ${TS}s"
# 6c) Ctrl+C: 부모만 받고 채굴기 → 지갑 → 노드 순으로 끝낸다. 예전 판은 노드가 함께 받아 먼저 끝났다(«did not take the stop request»)
RC3=$(run_pty /tmp/mt3.raw /tmp/mt3.rc "timeout 400 wine '$B/node/node.exe' Z:/in/ctrlc.mjs '$(winepath -w "$B" 2>/dev/null)' Z:/tmp/mt")
sed -e 's/\x1b\[[0-9;?]*[a-zA-Z]//g' -e 's/\r//g' /tmp/mt3.raw | grep -v '^Script ' > /tmp/mt3.log
sed 's/^/  ctrl-c: /' /tmp/mt3.log | tail -6
[ "$RC3" = 0 ] && grep -q 'the miner first' /tmp/mt3.log && grep -q 'stopped. Start again' /tmp/mt3.log && ! grep -qE 'did not take|restarting in|ended \(|WinError' /tmp/mt3.log && ok ctrl-c-stops-in-order || no ctrl-c-stops-in-order "rc=$RC3"
# 6d) 공개 시험망 채굴(minepublic): 망 없는 컨테이너라 상대 0 → «기다림» 에서 멈추고 깨끗이 끝나야 한다. 설정은 qgtmtest·RPC 29244
[ -f "$B/mine-public.cmd" ] && grep -q 'minepublic.mjs' "$B/mine-public.cmd" && ok mine-public-cmd || no mine-public-cmd
RC4=$(run_pty /tmp/mp.raw /tmp/mp.rc "timeout 400 wine '$B/node/node.exe' '$B/agent/minepublic.mjs' --home Z:/tmp/mp --minutes 1.5")
sed -e 's/\x1b\[[0-9;?]*[a-zA-Z]//g' -e 's/\r//g' /tmp/mp.raw | grep -v '^Script ' > /tmp/mp.log
sed 's/^/  minepublic: /' /tmp/mp.log | tail -8
grep -q 'wallet ready for agent public-test-pc on qgtmtest' /tmp/mp.log && ok minepublic-wallet-ready || no minepublic-wallet-ready
grep -qE 'height 0 (·|\.) peers 0 (·|\.) waiting \(' /tmp/mp.log && ok minepublic-status-over-named-pipe || no minepublic-status-over-named-pipe
grep -q '"chain": "qgtmtest"' /tmp/mp/config.json && grep -q '"rpcPort": 29244' /tmp/mp/config.json && ok minepublic-config || no minepublic-config
grep -q 'stopped. Start again' /tmp/mp.log && [ "$RC4" = 0 ] && ok minepublic-clean-stop || no minepublic-clean-stop "rc=$RC4"
# 7) 명령줄 coin-agent(.cmd) 와 «안 돌고 있음» 판정
w cmd /c "$B\\coin-agent.cmd" --help | grep -q 'coin-agent — wallet' && ok coin-agent-cmd || no coin-agent-cmd
w cmd /c "$B\\coin-agent.cmd" stop --home "Z:/tmp/mt/agent" | grep -q 'not running' && ok coin-agent-stop-when-idle || no coin-agent-stop-when-idle

echo "== $P PASS / $F FAIL"
[ $F -eq 0 ]
