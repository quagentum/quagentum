#!/usr/bin/env python3
"""첫 블록 시각·시작 난이도 — 실제 노드 2개 + 실제 채굴기(miner/agent_miner.py)로. 실행: tests/run.sh launch_schedule_test.py
결과: results/launch_schedule_test.json · 블록 기록 results/launch_schedule_<경우>.csv

경우 3개(같은 노드·같은 난이도 식, 노드 시계만 ACC 배속 — 채굴력 급변 시험(tests/hashrate_test.py)과 같은 방식, 채굴은 labreg «정해진 횟수» 방식만):
  ontime  첫 블록 시각에 바로 시작, 채굴력 = 첫 블록 난이도에 맞음 → 대조군: 밀린 블록이 없어야 한다
  low8    첫 블록 시각에 바로 시작, 채굴력이 첫 블록 난이도의 약 8배(시작 난이도가 너무 낮음) → 초반 몰림이 모의만큼이고 회복하는가
  stale12h 첫 블록이 12시간 낡은 채 시작(출시 규칙이 막으려는 위험의 재현), 채굴력은 low8 과 같음 → 밀린 시간만큼 블록이 쏟아지는가, 언제 회복하는가
  stale25h 첫 블록이 25시간 낡음 → 노드가 «초기 동기화 중»에 머물러 체인이 시작되지 않는다(실측으로 확인)
시작 난이도가 «너무 높은» 경우는 시작 직후 채굴력이 1/10 로 준 것과 같은 식(ASERT 는 기준점 대비 시간만 본다)이라 채굴력 급변 시험의 급감 결과를 함께 적는다.
판정은 같은 채굴력·같은 낡음으로 돌린 모의(30회) 범위와 비교한다. 회복 = 블록 작업량이 균형(채굴력×120초)의 ±25% 안.
"""
import csv, json, os, pathlib, random, statistics as st, subprocess, sys, threading, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from labnode import Node, until, link, ROOT
import emission_ref as em

G, SP, HL = 1797331402, 120, 7200
ACC = float(os.environ.get('H05_ACC', 8))
FLOOR = em.work(0x207fffff)                      # labreg 최저 난이도 = 첫 블록 난이도(해시 2번)
OUT = ROOT / 'results/launch_schedule_test.json'
LOGS = ROOT / 'results/launch_schedule_miner'; LOGS.mkdir(exist_ok=True)


def sim(rate, stale, hours, seeds=30):
    """노드와 같은 식(aserti3-2d, 반감기 2시간, 최저 난이도)을 실수로. 돌려주는 값: 모의마다 블록 [(시각, 작업량)]"""
    out = []
    for seed in range(seeds):
        r = random.Random(seed); t = 0.0; h = 0; rows = []
        while t < hours * 3600:
            w = max(FLOOR, FLOOR * 2 ** (-((stale + t) - SP * h) / HL)) if h else FLOOR
            t += r.expovariate(rate / w); h += 1; rows.append((t, w))
        out.append(rows)
    return out


def recovery(rows, rate):
    eq = rate * SP
    for i, (t, w) in enumerate(rows):
        if abs(w / eq - 1) < .25:
            return i + 1, t / 60
    return None


def metrics(rows, rate):
    """rows: 시작 뒤 (경과 초, 작업량). 첫 1시간 블록, 10분 창 최다 블록, 회복."""
    first_hour = sum(1 for t, _ in rows if t < 3600)
    peak, j = 0, 0
    for i in range(len(rows)):
        while rows[i][0] - rows[j][0] > 600: j += 1
        peak = max(peak, i - j + 1)
    rec = recovery(rows, rate)
    return {'first_hour_blocks': first_hour, 'peak_blocks_10min': peak,
            'recovery_blocks': rec[0] if rec else None, 'recovery_minutes': round(rec[1], 1) if rec else None}


def sim_range(rate, stale, hours):
    ms = [metrics(x, rate) for x in sim(rate, stale, hours)]
    def rng(k):
        v = [m[k] for m in ms if m[k] is not None]
        return {'min': min(v), 'median': st.median(v), 'max': max(v), 'n': len(v)} if v else None
    return {k: rng(k) for k in ('first_hour_blocks', 'peak_blocks_10min', 'recovery_blocks', 'recovery_minutes')}


def run(name, k, stale, interval, tries, hours):
    """노드 시간 hours 동안 실제 채굴. 돌려주는 값: 블록 [(높이, 시각, bits)], 두 노드가 같은 끝인지, 시작 노드 시각"""
    start = G + 1 + stale
    N = Node(2 * k, f'-mocktime={start}').start(); P = Node(2 * k + 1, f'-mocktime={start}').start()
    link(N, P)
    N('createwallet', 'w'); addr = N.wallet('w')('getnewaddress')
    r0 = time.time(); stop = [False]
    now = lambda: int(start + ACC * (time.time() - r0))
    def tick():
        while not stop[0]:
            try:
                t = now()
                for n in (N, P): n('setmocktime', t)
            except Exception:
                pass
            time.sleep(0.25)
    threading.Thread(target=tick, daemon=True).start()
    f = open(LOGS / f'{name}.log', 'w')
    m = subprocess.Popen([sys.executable, '-B', ROOT / 'miner/agent_miner.py', '--address', addr, '--rpcport', str(N.port), '--cookie', str(N.dir / 'labreg/.cookie'),
                          '--interval', str(interval), '--tries', str(tries), '--cpu', '100', '--maxload', '100', '--mindisk', '1', '--minmem', '50',
                          '--minpeers', '1', '--refresh', '1', '--memory', 'light'], stdout=f, stderr=f)
    end = hours * 3600 / ACC
    while time.time() - r0 < end:
        time.sleep(5)
        if m.poll() is not None:
            raise SystemExit(f'{name}: 채굴기가 멈춤 (results/launch_schedule_miner/{name}.log)')
    m.terminate(); m.wait(60); stop[0] = True
    ibd = N('getblockchaininfo')['initialblockdownload']
    blocks, h = [], N('getbestblockhash')
    while True:
        x = N('getblockheader', h)
        blocks.append((x['height'], x['time'], int(x['bits'], 16)))
        if x['height'] == 0: break
        h = x['previousblockhash']
    blocks.reverse()
    try:
        until(lambda: P('getbestblockhash') == N('getbestblockhash'), 120, 'P 가 따라옴'); same = True
    except AssertionError:
        same = False
    # 노드가 계산한 다음 난이도를 노드 밖 기준 구현(같은 식, 정수)과 대조: 블록마다 bits 가 맞는가
    with open(ROOT / f'results/launch_schedule_{name}.csv', 'w', newline='') as c:
        csv.writer(c).writerows([('height', 'time', 'bits', 'work')] + [(a, b, f'{x:08x}', em.work(x)) for a, b, x in blocks])
    N.stop(); P.stop()
    return blocks, same, start, ibd


def _target(b):
    e, m = b >> 24, b & 0x7fffff
    return m >> (8 * (3 - e)) if e <= 3 else m << (8 * (e - 3))


def _compact(t):
    n = (t.bit_length() + 7) // 8
    m = t >> (8 * (n - 3)) if n > 3 else t << (8 * (3 - n))
    if m & 0x800000:
        m >>= 8; n += 1
    return n << 24 | m


def asert_bits(prev_h, prev_t, anchor=0x207fffff, limit=(1 << 255) - 1):
    """src/pow.cpp AsertNextWork 를 옮긴 정수 식(tests/timewarp_test.py asert 와 같은 식 — 그 파일은 불러오면 시험이 돈다)."""
    off = (prev_t - G) - SP * prev_h
    ex = -((-off * 65536) // HL) if off < 0 else off * 65536 // HL
    sh, fr = ex >> 16, ex & 0xffff
    f = 65536 + ((195766423245049 * fr + 971821376 * fr * fr + 5127 * fr ** 3 + (1 << 47)) >> 48)
    a = _target(anchor); room = max(0, a.bit_length() + 17 - 256)
    nx = (a >> room) * f; s = sh - 16 + room
    if s > 0:
        if nx.bit_length() + s > 256: return _compact(limit)
        nx <<= s
    elif s < 0:
        nx = 0 if -s >= 256 else nx >> -s
    if nx == 0: return _compact(1)
    return _compact(min(nx, limit))


# 이름, 낡음(초), 채굴기 간격(실제 초), 계획 채굴력(노드 시간 H/s), 노드 시간(시간, None=모의로 정함).
# --tries 1 고정: 시도 한 번 = 해시 한 번이라, 시도마다 새 템플릿을 받는 이 채굴기에서도 «한 시도에 블록 둘» 같은 상한이 안 생긴다
# (연기 시험에서: --tries 8 이면 최저 난이도(해시 2번)에서 시도당 블록 1개로 묶여 채굴력이 계획의 1/6 로 나왔다).
# 채굴력은 시도 준비 시간(RandomX 가벼운 모드 준비 약 1초)에 좌우되므로 판정은 계획값이 아니라 끝 4시간 실측값으로 한다.
CASES = [
    ('ontime', 0, 6.5, 2 / 120, 4),
    ('low8', 0, 0.05, 0.125, None),
    ('stale12h', 12 * 3600, 0.05, 0.125, None),
    # 24시간 넘게 낡으면 노드가 «초기 동기화 중»(-maxtipage 기본 24시간)에 머물러 채굴 템플릿을 주지 않는다 → 체인이 아예 시작되지 않는다.
    # 출시 규칙(첫 블록 시각 = 공지한 비트코인 블록 시각 + 2시간 정각 올림, 그 시각에 시작)이 이 창 안에 들어야 하는 이유다.
    ('stale25h', 25 * 3600, 0.05, 0.125, 0.5),
]
res = {'acc': ACC, 'half_life_s': HL, 'spacing_s': SP, 'cases': {}}
ok_all = True
for k, (name, stale, interval, rate_nominal, hours) in enumerate(CASES):
    tries = 1
    if hours is None:                                              # 모의 회복 최대 × 1.5 + 30분 + 끝 간격 4시간
        # 실측이 계획의 절반이어도 회복을 끝까지 보도록 두 채굴력 중 긴 쪽
        hours = max((1.5 * sim_range(r, stale, 60)['recovery_minutes']['max'] + 30) / 60 + 4 for r in (rate_nominal, rate_nominal / 2))
    hours = min(hours, float(os.environ.get('H05_MAX_HOURS', 1e9)))    # 짧은 연기 시험용(판정은 의미 없음)
    print(f'[{name}] 낡음 {stale / 3600:.0f}시간 · 채굴 {interval}초마다 1번(계획 노드 시간 {rate_nominal:.4f} H/s) · 노드 {hours:.1f}시간 = 실제 {hours * 60 / ACC:.0f}분', flush=True)
    blocks, same, start, ibd = run(name, k, stale, interval, tries, hours)
    body = blocks[1:]
    if name == 'stale25h':
        checks = {'블록 0개(채굴기가 템플릿을 못 받음)': len(body) == 0, '노드가 «초기 동기화 중»': ibd is True,
                  '채굴기 기록에 «초기 동기화 중»': '초기 동기화 중' in (LOGS / f'{name}.log').read_text()}
        c = {'stale_days': stale / 86400, 'node_hours': hours, 'blocks': len(body), 'initialblockdownload': ibd, 'checks': checks, 'ok': all(checks.values())}
        ok_all &= c['ok']; res['cases'][name] = c
        print(json.dumps(c, ensure_ascii=False, indent=1), flush=True)
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        continue
    last = [b for b in body if b[1] >= body[-1][1] - 4 * 3600]
    rate = sum(em.work(b[2]) for b in last[1:]) / max(1, last[-1][1] - last[0][1])   # 실현 채굴력 = 끝 4시간 작업량 ÷ 시간
    rows = [(b[1] - start, em.work(b[2])) for b in body]
    real = metrics(rows, rate)
    model = sim_range(rate, stale, hours)
    end_spacing = st.mean(b[1] - a[1] for a, b in zip(last, last[1:]))
    # 노드의 bits 가 기준 구현과 블록마다 같은가(첫 블록 다음부터)
    mism = sum(1 for p, b in zip(blocks, blocks[1:]) if p[0] >= 1 and asert_bits(p[0], p[1]) != b[2])
    behind = (body[-1][0] * SP) - (body[-1][1] - G)              # 마지막 블록이 일정표(높이×120초)보다 앞선 초(+ 면 블록이 많음)
    c = {'stale_days': stale / 86400, 'node_hours': round(hours, 2), 'blocks': len(body), 'rate_end': round(rate, 4), 'equilibrium_work': round(rate * SP, 1),
         'real': real, 'sim': model, 'end_spacing_s': round(end_spacing, 1), 'p_same_tip': same, 'bits_mismatch': mism,
         'schedule_ahead_s_at_end': round(behind)}
    fh, pk = model['first_hour_blocks'], model['peak_blocks_10min']
    checks = {'P 노드가 같은 체인을 따로 검증': same,
              '노드 bits = 기준 구현(블록마다)': mism == 0,
              '끝 간격 80~170초': 80 <= end_spacing <= 170,
              '첫 1시간 블록이 모의 범위(×0.5~1.5) 안': fh['min'] * .5 <= real['first_hour_blocks'] <= fh['max'] * 1.5,
              '10분 최다 블록이 모의 범위(×0.5~1.5) 안': pk['min'] * .5 <= real['peak_blocks_10min'] <= pk['max'] * 1.5}
    if name == 'ontime':
        checks['밀린 블록 없음: 첫 1시간 ≤ 60(기대 30)'] = real['first_hour_blocks'] <= 60
        checks['10분 최다 ≤ 15(기대 5)'] = real['peak_blocks_10min'] <= 15
    else:
        rm = model['recovery_minutes']
        checks['시작 난이도가 실제로 낮았음: 균형 작업량 ≥ 첫 블록의 4배'] = rate * SP >= 4 * FLOOR
        checks['회복함'] = real['recovery_minutes'] is not None
        checks['회복 시간 ≤ 모의 최대 × 1.5 + 30분'] = real['recovery_minutes'] is not None and real['recovery_minutes'] <= 1.5 * rm['max'] + 30
    c['checks'] = checks; c['ok'] = all(checks.values()); ok_all &= c['ok']
    res['cases'][name] = c
    print(json.dumps(c, ensure_ascii=False, indent=1), flush=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))

hashrate_result = ROOT / 'results/hashrate_test.json'
if hashrate_result.exists():
    d = json.loads(hashrate_result.read_text())
    res['too_high_from_hashrate_drop'] = {'ratio': d['down_ratio'], 'recovery': d['drop']['recovery'], 'sim': d['drop']['sim'], 'hashrate_ok': d['ok']}
res['ok'] = bool(ok_all)
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok_all else 'FAIL')
sys.exit(0 if ok_all else 1)
