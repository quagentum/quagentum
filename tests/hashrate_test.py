#!/usr/bin/env python3
"""채굴력 10배 증가·급감 — 모의가 아니라 실제 채굴기(miner/agent_miner.py) 2대로. 실행: tests/run.sh hashrate_test.py
노드 2개(N·P 연결), 채굴기는 N 에 붙는다. 결과: results/hashrate_test.json · 블록 기록 results/hashrate_blocks.csv

채굴은 시험망 labreg 의 «정해진 횟수» 방식(--interval/--tries)만 쓴다(guard.py 가 어디서나 허용하는 유일한 방식, 값어치 없음).
반감기 2시간을 실제 시간으로 기다리면 하루가 넘게 걸려 노드 시계만 ACC 배속으로 돌린다(setmocktime). 채굴기·노드·난이도 식은 그대로다.
  기본 채굴기 M1(약 1.5 H/s) 만 → 데우기·기준 구간
  M2(약 13.5 H/s) 합류 → 합계 약 10배: 블록 간격이 짧아졌다가 난이도가 따라 올라 120초로 돌아오는지
  M2 정지 → 1/10: 블록 간격이 길어졌다가 난이도가 따라 내려 120초로 돌아오는지
실현된 채굴력은 체인에서 잰다(구간의 작업량 합 ÷ 시간). 회복 기준은 tools/difficulty_sim.py 와 같다(난이도가 새 균형의 ±25% 안).
같은 비율로 ASERT 모의를 30번 돌려 실측이 모의 범위 안인지 본다.
"""
import csv, json, os, pathlib, random, statistics as st, subprocess, sys, threading, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import labnode
from labnode import Node, until, link, ROOT
import emission_ref as em

G, SP, HL = 1797331402, 120, 7200
ACC = float(os.environ.get('B21_ACC', 8))
WARM = float(os.environ.get('B21_WARM_MIN', 60)) * 60     # 실제 초


def sim(ratio, seeds=30):
    """같은 비율의 연속 ASERT 모의(tools/difficulty_sim.py 와 같은 식) → 회복 블록·분 범위."""
    res = []
    for seed in range(seeds):
        r = random.Random(seed); t, ts, d0 = 0.0, [0.0], 1.0; df = []
        for i in range(3000):
            d = d0 * 2 ** (-((ts[-1] - ts[0]) - SP * (len(ts) - 1)) / HL)
            hr = 1 if i < 500 else ratio
            ts.append(ts[-1] + r.expovariate(hr / (d * SP))); df.append(d)
        for i in range(500, len(df)):
            if abs(df[i] / ratio - 1) < .25:
                res.append((i - 500, (ts[i] - ts[500]) / 60)); break
    b = [x[0] for x in res]; m = [x[1] for x in res]
    return {'blocks_min': min(b), 'blocks_median': st.median(b), 'blocks_max': max(b), 'minutes_min': round(min(m), 1), 'minutes_median': round(st.median(m), 1), 'minutes_max': round(max(m), 1)}


# 증가·급감 구간 길이는 모의가 정한다: 회복 판정 한도(모의 최대 × 1.5 + 30분)에 끝 간격을 잴 4시간을 더한 노드 시간.
# 예전 고정 75분(노드 600분)은 1/10 급감의 모의 회복 중앙값(616분)보다 짧아, 회복 전에 시험이 끝났다.
LIMIT = {k: 1.5 * sim(r)['minutes_max'] + 30 for k, r in (('up', 10), ('down', 0.1))}
SURGE, DROP = ((LIMIT[k] + 240) * 60 / ACC for k in ('up', 'down'))
print(f'구간(실제 분): 데우기 {WARM / 60:.0f} · 증가 {SURGE / 60:.0f} · 급감 {DROP / 60:.0f}', flush=True)
OUT, CSV = ROOT / 'results/hashrate_test.json', ROOT / 'results/hashrate_blocks.csv'

# 노드 2개: 채굴기는 상대가 1 이상인 노드에서만 캔다(--minpeers 1, 채굴기 안전장치). P 는 같은 체인을 따로 검증한다.
N = Node(0, f'-mocktime={G + 1}').start()
P = Node(1, f'-mocktime={G + 1}').start()
link(N, P)
N('createwallet', 'w'); addr = N.wallet('w')('getnewaddress')
r0 = time.time(); stop = False


def node_now():
    return int(G + 1 + ACC * (time.time() - r0))


def tick():
    while not stop:
        try:
            t = node_now()
            for n in (N, P):
                n('setmocktime', t)
        except Exception:
            pass
        time.sleep(0.25)


threading.Thread(target=tick, daemon=True).start()
logs = ROOT / 'results/hashrate_miner'
logs.mkdir(exist_ok=True)


tags = {}


def miner(tag, interval, tries):
    f = open(logs / f'{tag}.log', 'w')
    p = subprocess.Popen([sys.executable, '-B', ROOT / 'miner/agent_miner.py', '--address', addr, '--rpcport', str(N.port), '--cookie', str(N.dir / 'labreg/.cookie'),
                             '--interval', str(interval), '--tries', str(tries), '--cpu', '100', '--maxload', '100', '--mindisk', '1', '--minmem', '50',
                             '--minpeers', '1', '--refresh', '1', '--memory', 'light'], stdout=f, stderr=f)
    tags[p] = tag
    return p


def wait_until(real_sec):
    while time.time() - r0 < real_sec:
        time.sleep(5)
        if any(p.poll() is not None for p in running):
            raise SystemExit('채굴기가 멈춤: ' + ', '.join(tags[p] for p in running if p.poll() is not None) + ' (results/hashrate_miner/ 기록)')


m1 = miner('m1', 4, 8); running = [m1]
wait_until(WARM); t_surge = node_now()
m2 = miner('m2', 1, 62); running.append(m2)
wait_until(WARM + SURGE); t_drop = node_now()
m2.terminate(); m2.wait(60); running.remove(m2)
wait_until(WARM + SURGE + DROP)
m1.terminate(); m1.wait(60); stop = True

# 체인 기록
blocks, h = [], N('getbestblockhash')
while True:
    x = N('getblockheader', h)
    blocks.append((x['height'], x['time'], int(x['bits'], 16)))
    if x['height'] == 0: break
    h = x['previousblockhash']
blocks.reverse()
# P(채굴기 없는 노드)가 같은 체인을 따로 검증해 같은 끝에 닿았는가
try:
    until(lambda: P('getbestblockhash') == N('getbestblockhash'), 120, 'P 가 따라옴'); p_same = True
except Exception:
    p_same = False
with open(CSV, 'w', newline='') as f:
    csv.writer(f).writerows([('height', 'time', 'bits', 'work')] + [(a, b, f'{c:08x}', em.work(c)) for a, b, c in blocks])
N.stop(); P.stop()

W = lambda b: em.work(b[2])
def seg(t0, t1):
    return [b for b in blocks[1:] if t0 <= b[1] < t1]
def rate(bs):
    """구간 해시력 = 작업량 합 ÷ 걸린 시간(노드 초)."""
    return sum(W(b) for b in bs[1:]) / max(1, bs[-1][1] - bs[0][1]) if len(bs) > 2 else None
def spacing(bs):
    return st.mean(b[1] - a[1] for a, b in zip(bs, bs[1:])) if len(bs) > 1 else None

base = rate(seg(t_surge - 4 * 3600, t_surge))                  # 데우기 마지막 4시간(노드 시간)
high = rate(seg(t_drop - 4 * 3600, t_drop))                    # 증가 구간 마지막 4시간
low = rate(seg(blocks[-1][1] - 4 * 3600, blocks[-1][1] + 1))   # 급감 구간 마지막 4시간


def recovery(t_step, eq_rate):
    """t_step 뒤 처음으로 블록 난이도(작업량)가 새 균형(eq_rate × 120)의 ±25% 안에 든 때."""
    eq = eq_rate * SP
    for i, b in enumerate(blocks):
        if b[1] >= t_step and abs(W(b) / eq - 1) < .25:
            k = sum(1 for x in blocks if t_step <= x[1] <= b[1])
            return {'blocks': k, 'minutes': round((b[1] - t_step) / 60, 1)}
    return None


def windows(t_step):
    out = {}
    for a, b in ((0, 1), (1, 3), (3, 6), (6, 10)):
        s = seg(t_step + a * 3600, t_step + b * 3600)
        out[f'{a}-{b}h'] = {'blocks': len(s), 'mean_spacing_s': round(spacing(s), 1) if spacing(s) else None}
    return out


up_ratio, down_ratio = high / base, low / high
rec_up, rec_down = recovery(t_surge, high), recovery(t_drop, low)
sim_up, sim_down = sim(up_ratio), sim(down_ratio)
res = {'acc': ACC, 'blocks': len(blocks) - 1, 'rate_base': round(base, 3), 'rate_high': round(high, 3), 'rate_low': round(low, 3),
       'up_ratio': round(up_ratio, 2), 'down_ratio': round(down_ratio, 3),
       'baseline_spacing_s': round(spacing(seg(t_surge - 4 * 3600, t_surge)), 1),
       'surge': {'recovery': rec_up, 'sim': sim_up, 'windows': windows(t_surge)},
       'drop': {'recovery': rec_down, 'sim': sim_down, 'windows': windows(t_drop)},
       'p_same_tip': p_same,
       'end_spacing_s': round(spacing(seg(blocks[-1][1] - 4 * 3600, blocks[-1][1] + 1)), 1)}
ok = (p_same and 7 <= up_ratio <= 14 and 1 / 14 <= down_ratio <= 1 / 7 and rec_up and rec_down
      and rec_up['minutes'] <= 1.5 * sim_up['minutes_max'] + 30 and rec_down['minutes'] <= 1.5 * sim_down['minutes_max'] + 30
      and 80 <= res['end_spacing_s'] <= 170)
res['ok'] = bool(ok)
OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
print(json.dumps(res, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok else 'FAIL')
sys.exit(0 if ok else 1)
