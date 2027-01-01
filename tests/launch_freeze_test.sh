#!/bin/bash
# 출시 값 확정 도구가 위험한 값을 «거부» 하는지. 정본·노드 소스는 건드리지 않는다(LAUNCH_JSON·LAB_SRC 를 임시 복사본으로).
set -uo pipefail; cd "$(dirname "$0")/.."; bad=0; t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
cp launch/qgtm-launch.json "$t/j.json"
F() { LAUNCH_JSON=$t/j.json LAUNCH_INC=$t/qgtm_launch.inc python3 -B tools/launch_freeze.py "$@"; }
no() { local w=$1; shift; local out; out=$(F "$@" 2>&1); [ $? != 0 ] && grep -q "$w" <<<"$out" && echo "ok   거부 «$w»" || { echo "FAIL 거부 안 함 «$w»: $out"; bad=1; }; }
TIP=$(tests/btc_tip.sh) || { echo "FAIL 비트코인 최신 블록을 못 받음 — 성공 경로를 시험할 수 없다"; exit 1; }; read -r BH BX <<<"$TIP"
OLD=$(cat tests/data/btc-header-*.hex | head -1)   # 실제 비트코인 블록 950000 헤더(해시는 공개 API 와 대조함) — 오래된 블록 거부 시험용
A() { echo --anchor-height $BH --anchor-header ${1:-$BX}; }
F write >/dev/null
no '방금 나온 블록이 아님' freeze test $(A $OLD) --bits 1f013d07 --hps 441 --public-roots
no '측정 속도와 안 맞음' freeze test $(A) --bits 1f013d07 --hps 4410 --public-roots
no '측정 속도와 안 맞음' freeze test $(A) --bits 1f013d07 --hps 44 --public-roots
no '0 보다 커야' freeze test $(A) --bits 1f013d07 --hps 0 --public-roots
for b in 04923456 01003456 ff123456 2103ffff; do no 'compact 값이거나 powLimit 밖' freeze test $(A) --bits $b --hps 1 --public-roots; done
no '공개 루트 파일' freeze main $(A) --bits 1f013d07 --hps 441 --public-roots
seq 48 | xargs -I{} sh -c 'echo {} | sha256sum | cut -c1-64' > "$t/roots"; head -47 "$t/roots" > "$t/roots47"
no '48개' freeze main $(A) --bits 2003ffff --hps 0.5 --roots "$t/roots47"
python3 - "$t/j.json" <<'P'
import json, sys; d = json.load(open(sys.argv[1])); d['test']['dns_seeds'] = ['a";evil']; json.dump(d, open(sys.argv[1], 'w'))
P
no 'DNS 시드' write
no '높이가 틀림' freeze test --anchor-height 800000 --anchor-header $BX --bits 2003ffff --hps 0.5 --public-roots
no '160자리 hex' freeze test --anchor-height $BH --anchor-header xyz --bits 2003ffff --hps 0.5 --public-roots
FORGED=$(python3 -c "import sys; b=bytearray.fromhex(sys.argv[1]); b[4]^=1; print(b.hex())" $BX)
no '작업증명이 맞지 않음' freeze test --anchor-height $BH --anchor-header $FORGED --bits 2003ffff --hps 0.5 --public-roots
GEN=0100000000000000000000000000000000000000000000000000000000000000000000003ba3edfd7a7b12b27ac72c3e67768f617fc81bc3888a51323a9fb8aa4b1e5e4a29ab5f49ffff001d1dac2b7c
no '비트코인 수준이 아님' freeze test --anchor-height $BH --anchor-header $GEN --bits 2003ffff --hps 0.5 --public-roots   # 비트코인 2009년 첫 블록: 진짜지만 난이도 1
no '8자리 hex' freeze test $(A) --bits zz --hps 0.5 --public-roots
no '헤더와 다름' freeze test --anchor-height $((BH - 1)) --anchor-header $BX --bits 2003ffff --hps 0.5 --public-roots   # 공지한 높이와 다른 블록
no 'DNS 시드는 16개 이하, 중복 없이' freeze test $(A) --bits 2003ffff --hps 0.5 --public-roots --dns-seed a.example.com --dns-seed a.example.com
no '4096바이트 이하' freeze test $(A) --bits 2003ffff --hps 0.5 --public-roots --fixed-seeds-hex $(printf '00%.0s' $(seq 4097))
# 올림 경계: 정각이면 그대로, 1초 넘으면 다음 정각
python3 -B -c "
import sys; sys.path.insert(0, 'tools'); from launch_freeze import start_from_anchor as s
h = 1800000000 // 3600 * 3600
assert s(h, 'main') == h + 7200 and s(h + 1, 'main') == h + 10800 and s(h - 1, 'main') == h + 7200 and s(h + 3599, 'main') == h + 10800, 'rounding'
assert s(h, 'test') == h + 86400 and s(h + 1, 'test') == h + 90000 and s(h - 1, 'test') == h + 86400, 'test 24h'
print('ok   시작 시각 올림 경계 4건 + 공개 시험망 24시간 3건')" || bad=1
cp launch/qgtm-launch.json "$t/j.json"; F write >/dev/null; echo '// edited' >> "$t/qgtm_launch.inc"
no 'JSON 과 다름' check
( exec 9>"$t/j.json.lock"; flock 9; sleep 3 ) & sleep 1; no '다른 launch_freeze 가 실행 중' write; wait   # 동시 쓰기 잠금
F write >/dev/null; out=$(F freeze main $(A) --bits 2003ffff --hps 0.5 --roots "$t/roots" 2>&1) && F check >/dev/null && echo "ok   정상 확정·검사 통과(${out:0:40})" || { echo "FAIL 정상 확정: $out"; bad=1; }
# 확정된 값을 손으로 바꾸면 check 가 규칙 위반을 잡는다(문구·시각)
tamper() { python3 - "$t/j.json" "$1" <<'P'
import json, sys; d = json.load(open(sys.argv[1])); m = d['main']
if sys.argv[2] == 'text': m['text'] = 'hand written launch text'
elif sys.argv[2] == 'ctrl': m['text'] = 'line\nbreak'
elif sys.argv[2] == 'height':   # 높이만 바꾸고 첫 블록을 다시 캐서 해시·nonce 까지 맞춘 변조
    sys.path.insert(0, 'tools'); import launch_freeze as L; from worklib import Work
    m['text'] = '%d %s' % (int(m['text'].split()[0]) - 1, m['text'].split()[1])
    b = int(m['bits'], 16); w = Work(b'\0' * 32, threads=2)
    m['nonce'] = w.grind(L.genesis_header(m['text'], m['time'], b, 0), L.target(b)); w.close()
    m['hash'] = L.sha256d(L.genesis_header(m['text'], m['time'], b, m['nonce']))[::-1].hex()
elif sys.argv[2] == 'hash': m['text'] = m['text'].split()[0] + ' ' + 'ab' * 32
else: m['time'] += 3600
json.dump(d, open(sys.argv[1], 'w'))
P
}
cp "$t/j.json" "$t/ok.json"; tamper text; no '비트코인 높이 블록해시' check
cp "$t/ok.json" "$t/j.json"; tamper time; no '2시간 정각 올림과 다름' check
# 공개 시험망: 같은 기준 블록으로 확정하면 시각 = 기준 블록 시각 + 24시간 정각 올림
cp "$t/ok.json" "$t/j.json"; out=$(F freeze test $(A) --bits 2003ffff --hps 0.5 --public-roots 2>&1) && F check >/dev/null && python3 -B - "$t/j.json" <<'P' && echo "ok   공개 시험망 확정: 시각 = 기준 블록 + 24시간 올림" || { echo "FAIL 공개 시험망 확정: $out"; bad=1; }
import json, sys, struct; sys.path.insert(0, 'tools'); import launch_freeze as L
m = json.load(open(sys.argv[1]))['test']; at = struct.unpack('<I', bytes.fromhex(m['anchor_header'])[68:72])[0]
assert m['final'] and m['time'] == -(-(at + 86400) // 3600) * 3600, (m['time'], at)
P
python3 - "$t/j.json" <<'P'
import json, sys; d = json.load(open(sys.argv[1])); d['test']['time'] -= 22 * 3600; json.dump(d, open(sys.argv[1], 'w'))
P
no '24시간 정각 올림과 다름' check
cp "$t/ok.json" "$t/j.json"; tamper ctrl; no '인쇄 가능한 ASCII' check
cp "$t/ok.json" "$t/j.json"; F write >/dev/null; F check --online >/dev/null && echo 'ok   확정값 온라인 재확인 통과(공개 탐색기 2곳)' || { echo 'FAIL 온라인 재확인'; bad=1; }
# 높이만 바꾸면 헤더로는 못 잡는다(헤더에 높이가 없다) — 오프라인 check 는 통과, --online 이 잡는다
cp "$t/ok.json" "$t/j.json"; tamper height; F write >/dev/null; F check >/dev/null && echo 'ok   높이 변조: 오프라인 check 는 못 봄(예상대로)' || { echo 'FAIL 높이 변조 오프라인'; bad=1; }
no '헤더와 다름' check --online
cp "$t/ok.json" "$t/j.json"; tamper hash; no '보관한 비트코인 헤더의 해시와 다름' check
[ $bad = 0 ] && echo "확정 도구 거부 시험 통과" || { echo "확정 도구 거부 시험 실패"; exit 1; }
