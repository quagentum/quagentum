#!/bin/bash
# coin-agent 사용자 서비스를 «실제로» 등록하고 죽이고 «재부팅»한다.
# 기기 = systemd 가 PID 1 인 컨테이너(docker/Dockerfile.systemd). 바깥과 끊김(--network none), --privileged 없음:
# SYS_ADMIN 만 주고 컨테이너 자기 cgroup 만 쓰기로 다시 붙인다(--cgroupns=private). 재부팅 = 컨테이너 재시작(/run 은 새로 비워진다).
# 실제 서버 재부팅은 하지 않는다(금지) — 그 차이는 한계로 기록한다.
#   tests/service_test.sh [묶음.tar.gz]
set -uo pipefail; cd "$(dirname "$0")/.."; mkdir -p results
B=${1:-$(ls .repro/*/a/dist/*-linux-x86_64.tar.gz | tail -1)}; B=$(realpath "$B"); SHA=$(sha256sum "$B" | cut -d' ' -f1)
C=quagentum-service; IMG=quagentum-systemd:1; PASS=0; FAIL=0; LOG=results/service_test.txt; : > $LOG
docker image inspect $IMG >/dev/null 2>&1 || docker build -q -t $IMG -f docker/Dockerfile.systemd docker >/dev/null
ok() { PASS=$((PASS+1)); echo "PASS $*" | tee -a $LOG; }
no() { FAIL=$((FAIL+1)); echo "FAIL $*" | tee -a $LOG; }
cleanup() { docker rm -f $C >/dev/null 2>&1 || true; }
trap cleanup EXIT; cleanup
boot() { for i in $(seq 1 60); do [ "$(docker exec $C systemctl is-system-running 2>/dev/null)" = running ] && return 0; sleep 1; done; return 1; }
as() { docker exec -u ubuntu -e HOME=/home/ubuntu -e XDG_RUNTIME_DIR=/run/user/1000 -e PATH=/home/ubuntu/.local/bin:/usr/bin:/bin $C bash -c "$1"; }
st() { as "systemctl --user is-active coin-agent.service" 2>/dev/null; }
pid() { as "systemctl --user show -p MainPID --value coin-agent.service" 2>/dev/null; }
nodes() { local n; n=$(docker exec $C pgrep -u ubuntu -c -x bitcoind 2>/dev/null); echo "${n:-0}"; }   # pgrep -c 는 0개면 «0» 을 찍고 1 로 끝난다
waitfor() { for i in $(seq 1 ${2:-90}); do eval "$1" && return 0; sleep 1; done; return 1; }
status_ok() { as "coin-agent status --home /home/ubuntu/.coin-agent" 2>/dev/null | grep -q '"agent"'; }

docker run -d -t --name $C --network none --cgroupns=private --tmpfs /run --tmpfs /run/lock --tmpfs /tmp --cap-add SYS_ADMIN \
  --security-opt apparmor=unconfined --memory 1500m --memory-swap 2g --cpus 1 --cpu-shares 256 \
  -v "$B:/b/bundle.tar.gz:ro" -v "$PWD/launch/install.sh:/b/install.sh:ro" -v "$PWD/agent:/b/agent-tree:ro" $IMG sh -c 'mount -o remount,rw /sys/fs/cgroup && exec /sbin/init' >/dev/null
boot && ok "systemd 부팅(PID 1, privileged 없음)" || { no "systemd 부팅"; docker logs $C | tail; exit 1; }
docker exec $C loginctl enable-linger ubuntu && waitfor '[ "$(docker exec $C systemctl is-active user@1000.service)" = active ]' 30 && ok "로그인 없이 사용자 관리자 기동(linger)" || no "linger"

as "sh /b/install.sh --bundle /b/bundle.tar.gz --sha256 $SHA" > /tmp/service-install.txt 2>&1 && ok "공개 설치 명령" || { no "설치"; cat /tmp/service-install.txt; }
# 묶음보다 새 agent 코드를 시험할 때: 작업 폴더의 agent/*.js 를 설치본 위에 덮는다(기록에 남긴다 — 다음 묶음에 들어갈 코드)
if [ "${QGTM_AGENT_FROM_TREE:-0}" = 1 ]; then
  as 'cp /b/agent-tree/*.js "$(readlink -f ~/.local/share/quagentum/current)/agent/"' && echo "NOTE agent code: working tree on top of the bundle ($(git rev-parse --short HEAD), may include uncommitted changes)" | tee -a $LOG
fi
# 주인 열쇠·허가서·에이전트 열쇠(이 시험만의 값) → setup 이 서비스를 실제로 등록·시작한다
P=/home/ubuntu/.local/share/quagentum/current
as "cd /home/ubuntu && coin-agent owner-key owner.key > owner.txt && sed 's/\"AIC 에이전트 번호\"/\"agent-service\"/' $P/agent/policy.example.json > pol.json && coin-agent sign-policy pol.json --key owner.key --out p.jws >/dev/null \
  && $P/node/bin/node -e \"const c=require('crypto');const k=c.generateKeyPairSync('ed25519').privateKey.export({format:'der',type:'pkcs8'});require('fs').writeFileSync('agent.key',k.toString('base64url'),{mode:0o600})\" \
  && echo '{\"chain\":\"labreg\",\"rpcPort\":32901,\"p2pPort\":32902}' > cfg.json \
  && coin-agent setup --owner \$(sed -n 's/^owner id: //p' owner.txt) --agent agent-service --policy p.jws --aic http://127.0.0.1:9 --agent-key agent.key --config cfg.json" > /tmp/service-setup.txt 2>&1 \
  && ok "setup → 서비스 등록" || { no "setup"; cat /tmp/service-setup.txt; }
[ "$(as 'systemctl --user is-enabled coin-agent.service')" = enabled ] && ok "등록됨(enabled)" || no "enabled"
waitfor '[ "$(st)" = active ] && [ "$(nodes)" = 1 ] && status_ok' 120 && ok "실행 중: 노드 1개·주인 창구 응답" || { no "실행"; as "journalctl --user -u coin-agent -n 30 --no-pager"; }
AGENT=$(as "coin-agent status --home /home/ubuntu/.coin-agent" | grep -o '"agent": *"[^"]*"')
# 같은 집으로 두 벌 금지(잠금): 서비스가 도는 동안 앞에서 run 을 켜면 바로 거절, 노드는 계속 1개
as "timeout 20 coin-agent run --home /home/ubuntu/.coin-agent" > /tmp/service-dup.txt 2>&1; DUP=$?
[ $DUP = 75 ] && grep -q 'already running' /tmp/service-dup.txt && [ "$(nodes)" = 1 ] && [ "$(st)" = active ] && ok "두 번째 실행은 거절(75)·서비스 그대로" || { no "두 번째 실행 (exit $DUP)"; cat /tmp/service-dup.txt; }

# 1) 강제 종료 → 스스로 다시 켜짐, 노드가 두 개로 늘지 않음
P1=$(pid); docker exec $C kill -9 "$P1"
T0=$(date +%s); waitfor '[ "$(st)" = active ] && [ "$(pid)" != "$P1" ] && [ "$(pid)" != 0 ] && [ "$(nodes)" = 1 ] && status_ok' 240 \
  && ok "kill -9 → 다시 켜짐(PID $P1→$(pid)), 노드 1개, $(( $(date +%s) - T0 ))초" || { no "강제 종료 후 재시작 (st=$(st) pid=$(pid) nodes=$(nodes))"; as "journalctl --user -u coin-agent -n 30 --no-pager"; }

# 2) 재부팅(컨테이너 재시작) → 로그인 없이 다시 켜짐, 같은 에이전트·같은 자료
docker restart -t 60 $C >/dev/null && boot
waitfor '[ "$(st)" = active ] && [ "$(nodes)" = 1 ] && status_ok' 180 && [ "$(as "coin-agent status --home /home/ubuntu/.coin-agent" | grep -o '"agent": *"[^"]*"')" = "$AGENT" ] \
  && ok "재부팅 → 로그인 없이 다시 켜짐, 같은 에이전트" || { no "재부팅 후 재개 (st=$(st) nodes=$(nodes))"; as "journalctl --user -u coin-agent -n 30 --no-pager"; }

# 3) 주인이 멈추면 재부팅해도 멈춘 채
as "coin-agent stop --home /home/ubuntu/.coin-agent" >/dev/null 2>&1
waitfor '[ "$(st)" != active ] && [ "$(nodes)" = 0 ]' 200 && [ "$(st)" = inactive ] && ok "stop → 멈춤·노드 정상 종료(실패 상태 아님)" || { no "stop (st=$(st) nodes=$(nodes))"; as "journalctl --user -u coin-agent -n 25 --no-pager"; }
docker restart -t 60 $C >/dev/null && boot; sleep 15
[ "$(st)" != active ] && [ "$(nodes)" = 0 ] && ok "멈춘 뒤 재부팅 → 켜지지 않음" || no "멈춘 뒤 재부팅에 켜짐"

# 4) 다시 start → 켜짐, uninstall → 서비스만 지움(지갑 남음), --delete-coins-and-keys → 전부
as "coin-agent start --home /home/ubuntu/.coin-agent" >/dev/null 2>&1
waitfor '[ "$(st)" = active ] && [ "$(nodes)" = 1 ]' 120 && ok "start → 다시 켜짐" || no "start"
as "coin-agent uninstall --home /home/ubuntu/.coin-agent" >/dev/null 2>&1
waitfor '[ "$(nodes)" = 0 ]' 200 && ! as "test -e ~/.config/systemd/user/coin-agent.service" && as "test -f ~/.coin-agent/config.json" \
  && ok "uninstall → 서비스 지움·지갑 남음" || no "uninstall"
docker restart -t 60 $C >/dev/null && boot; sleep 15
[ "$(nodes)" = 0 ] && ok "지운 뒤 재부팅 → 아무것도 안 켜짐" || no "지운 뒤 켜짐"
as "coin-agent uninstall --delete-coins-and-keys --home /home/ubuntu/.coin-agent" >/dev/null 2>&1; ! as "test -e ~/.coin-agent" && ok "--delete-coins-and-keys → 자료 폴더 삭제" || no "자료 삭제"

echo "결과 $PASS/$((PASS+FAIL))" | tee -a $LOG
[ $FAIL = 0 ]
