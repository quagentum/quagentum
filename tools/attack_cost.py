#!/usr/bin/env python3
"""51% 공격 비용표 — 망 해시파워별로 «k블록 되돌림»을 사는 데 드는 돈을 계산한다.

근거(숫자는 짐작하지 않고 출처를 단다):
  - 장비 1대 속도: XMRig 공개 벤치마크 AMD Ryzen 9 9950X 32스레드 ≈ 28,400 H/s
    https://xmrig.com/benchmark?cpu=AMD+Ryzen+9+9950X+16-Core+Processor
  - 장비 임대료: CheapServ DS-9950X(같은 CPU) 월 $239, 약관상 전용 서버 채굴 허용, 월 단위 계약
    https://cheapserv.com/dedicated · https://cheapserv.com/legal/acceptable-use
  - 우리 에이전트 채굴기: 가벼운 방식·CPU 제한이라 1개당 약 20 H/s 로 가정한다. 자기 채굴기의 실제 값은 채굴기 상태 파일(`--status`)의
    `hashes_per_second` 에 나오고, `AGENT_HPS=<값>` 환경 변수로 넣어 다시 계산할 수 있다
  - 블록 간격 120초

모형(보수적 — 공격자에게 유리하게 잡는다):
  공격자가 망 전체의 2배(=전체의 2/3)를 빌리면, 정직한 쪽이 k블록을 캐는 동안(k×120초) 약 2k블록을 캐서
  k블록 되돌림이 사실상 확실해진다. 1배(50:50)로도 시도는 되지만 성공이 운에 달린다.
  - 시간 단가 하한: 월 임대료를 시간으로 나눈 값. 실제로는 월 단위로 빌려야 하므로
  - 현실 하한: 필요한 대수 × 월 임대료 (한 달치를 통째로 낸다)
  - 봇넷·훔친 클라우드 계정은 비용이 0 에 가깝다 → 비용표는 «돈 주고 사는 공격»의 하한일 뿐이다.
"""
import os
import math, sys

BOX_HPS = 28_400          # H/s, 9950X (XMRig 벤치마크)
BOX_USD_MONTH = 239.0     # CheapServ DS-9950X
HOURS_MONTH = 730
AGENT_HPS = float(os.environ.get('AGENT_HPS', 20))   # 에이전트 채굴기 1개(가벼운 방식, CPU 제한) — 가정값, 위 설명 참고
BLOCK_S = 120
ATTACK_MULT = 2.0         # 망 전체의 2배를 빌린다
USD_PER_HS_HOUR = BOX_USD_MONTH / HOURS_MONTH / BOX_HPS

NETS = [  # (설명, 망 해시파워 H/s)
    ('에이전트 100개', 100 * AGENT_HPS),
    ('에이전트 1,000개', 1_000 * AGENT_HPS),
    ('에이전트 10,000개', 10_000 * AGENT_HPS),
    ('전용 채굴기 100대 수준', 100 * BOX_HPS),
    ('전용 채굴기 1,000대 수준', 1_000 * BOX_HPS),
]
DEPTHS = [2, 6, 30, 100]  # 표에 싣는 되돌림 깊이(블록)


def fmt_hs(h):
    for u, d in (('GH/s', 1e9), ('MH/s', 1e6), ('kH/s', 1e3)):
        if h >= d:
            return f'{h / d:,.1f} {u}'
    return f'{h:,.0f} H/s' if h >= 10 else f'{h:.3g} H/s'


def usd(x):
    return f'${x:,.0f}' if x >= 10 else f'${x:,.2f}'


def table():
    out = []
    out.append(f'근거: 9950X 1대 {BOX_HPS:,} H/s · 월 ${BOX_USD_MONTH:.0f} → 시간 단가 ${USD_PER_HS_HOUR * 1000:.4f} / kH/s·시간. '
               f'공격자 = 망 전체의 {ATTACK_MULT:g}배.')
    out.append('')
    out.append('| 망 규모 | 망 해시파워 | 필요한 9950X 대수 | 현실 하한(한 달 임대) | '
               + ' | '.join(f'{k}블록 되돌림 시간단가 하한' for k in DEPTHS) + ' |')
    out.append('|' + '---|' * (4 + len(DEPTHS)))
    for name, h in NETS:
        need = h * ATTACK_MULT
        boxes = max(1, math.ceil(need / BOX_HPS))
        cells = []
        for k in DEPTHS:
            hours = k * BLOCK_S / 3600
            cells.append(usd(need * hours * USD_PER_HS_HOUR))
        out.append(f'| {name} | {fmt_hs(h)} | {boxes:,} | {usd(boxes * BOX_USD_MONTH)} | ' + ' | '.join(cells) + ' |')
    return '\n'.join(out)


def confirmations_for(amount_usd, net_hps, safety=2.0, floor=2, cap=720):
    """금액별 권장 확인 수 — k블록 되돌림의 «시간 단가 하한»이 금액의 safety 배가 되는 가장 작은 k.
    망 해시파워를 모르거나 0 이면 None(권장할 수 없다 — 0 으로 접지 않는다). cap 을 넘으면 None:
    그 금액은 확인 수로 지킬 수 없으니 한도로 막아야 한다는 뜻이다. 봇넷은 비용 0 이라 이 값은 하한일 뿐."""
    if not net_hps or net_hps <= 0 or amount_usd <= 0:
        return None
    per_block = net_hps * ATTACK_MULT * BLOCK_S / 3600 * USD_PER_HS_HOUR
    k = max(floor, math.ceil(amount_usd * safety / per_block))
    return k if k <= cap else None


TIERS_USD = [10, 100, 1_000, 10_000]


def confirmation_table(net_hps):
    rows = [f'| 금액(USD) | 권장 확인 수 (망 {fmt_hs(net_hps)}) |', '|---|---|']
    for a in TIERS_USD:
        k = confirmations_for(a, net_hps)
        rows.append(f'| {a:,} | ' + (f'{k} (약 {k * BLOCK_S / 3600:.1f}시간)' if k else '확인 수로 못 지킴 — 한도로 막는다') + ' |')
    return '\n'.join(rows)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--confirm':
        print(confirmation_table(float(sys.argv[2])))
        sys.exit(0)
    print(table())
    sys.exit(0)
