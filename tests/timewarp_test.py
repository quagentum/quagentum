#!/usr/bin/env python3
"""시간 조작 장기 공격 시험(실노드, labreg, 시계 조작). 실행: tests/run.sh timewarp_test.py  결과: results/timewarp_test.json

ASERT 는 다음 난이도를 «직전 블록의 높이·시각» 하나로만 정한다. 그래서 공격자가 시각으로 할 수 있는 것은
(1) 시각을 과거로 찍기 → 난이도가 오른다(공격자 손해)  (2) 미래 상한(+600초)까지 찍기 → 한 번 2^(600/7200)≈5.9% 쉬워지고 쌓이지 않는다
뿐이어야 한다. 비트코인식 타임워프(구간 경계 시각을 이용해 난이도를 계속 내리기)가 성립하지 않는지를 노드로 확인한다.

S1 과거 시각: 시계를 멈춘 공격 노드가 MTP+1 시각으로 300블록 → 피해 노드가 전부 받고, 난이도가 기준식대로 오른다
S2 미래 상한: 공격 노드 시계 = 피해 노드 + 600초로 200블록 → 피해 노드가 전부 받고, 이득이 2^(600/7200) 에서 멈춘다(누적 0)
S3 상한 + 1초: 피해 노드가 time-too-new 로 거부 → 피해 노드 시계가 1초 흐르면 같은 블록을 받는다
S4 MTP 이하 시각: time-too-old 로 거부
S5 경로 독립: 서로 다른 시각 이력(지그재그)으로 같은 높이·같은 마지막 시각에 온 두 체인은 다음 난이도가 같다
S6 장기 지속(30일): 노드와 비트 단위로 맞춘 같은 식으로, 공격자가 늘 +600초를 찍을 때 더 생기는 블록이 «한 번 5개» 에서 멈추는지
모든 블록에서 노드의 nBits == 이 파일의 정수 ASERT(C++ 과 같은 식) — 한 블록이라도 다르면 실패.
"""
import json, os, pathlib, random, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import labnode
from labnode import Node, until, link, solve, build, ROOT
import emission_ref as em

G, HL, SP, FUT = 1797331402, 7200, 120, 600
LIMIT = int('7f' + 'ff' * 31, 16)
ANCHOR = 0x207fffff
results, OUT = [], ROOT / 'results/timewarp_test.json'
DESC = None


def target(b):
    e, m = b >> 24, b & 0x7fffff
    return m >> (8 * (3 - e)) if e <= 3 else m << (8 * (e - 3))


def compact(t):
    n = (t.bit_length() + 7) // 8
    m = t >> (8 * (n - 3)) if n > 3 else t << (8 * (3 - n))
    if m & 0x800000:
        m >>= 8; n += 1
    return n << 24 | m


def asert(prev_h, prev_t, anchor=ANCHOR, anchor_t=G, half=HL, limit=LIMIT):
    """src/pow.cpp AsertNextWork 를 그대로 옮긴 정수 식(aserti3-2d, 0 쪽으로 버림)."""
    off = (prev_t - anchor_t) - SP * prev_h
    ex = -((-off * 65536) // half) if off < 0 else off * 65536 // half    # C++ 정수 나눗셈은 0 쪽으로 버린다
    sh, fr = ex >> 16, ex & 0xffff
    f = 65536 + ((195766423245049 * fr + 971821376 * fr * fr + 5127 * fr ** 3 + (1 << 47)) >> 48)
    a = target(anchor); room = max(0, a.bit_length() + 17 - 256)
    nx = (a >> room) * f; s = sh - 16 + room
    if s > 0:
        if nx.bit_length() + s > 256: return compact(limit)
        nx <<= s
    elif s < 0:
        nx = 0 if -s >= 256 else nx >> -s
    if nx == 0: return compact(1)
    return compact(min(nx, limit))


def check(name):
    def deco(f):
        t = time.time()
        try:
            d = f() or {}; ok = True
        except Exception as e:
            ok, d = False, {'error': f'{type(e).__name__}: {e}'}
        results.append({'name': name, 'ok': ok, 'sec': round(time.time() - t, 1), **d})
        print('PASS' if ok else 'FAIL', f'{time.time() - t:6.1f}s', name, '|', json.dumps(d, ensure_ascii=False)[:300], flush=True)
    return deco


def headers(n, lo, hi):
    out, h = [], n('getblockhash', lo)
    for _ in range(lo, hi + 1):
        x = n('getblockheader', h); out.append((x['height'], x['time'], int(x['bits'], 16)))
        h = x.get('nextblockhash')
        if not h: break
    return out


def oracle(n, lo, hi):
    """lo..hi 블록마다 노드의 nBits 가 정수 ASERT 와 같은지. 다르면 첫 높이를 돌려준다."""
    hs = headers(n, lo - 1, hi)
    for (ph, pt, _), (h, _, b) in zip(hs, hs[1:]):
        if b != asert(ph, pt):
            return h
    return None


def clock(nodes, t):
    for n in nodes: n('setmocktime', t)


def tip(n):
    x = n('getblockheader', n('getbestblockhash')); return x['height'], x['time'], int(x['bits'], 16)


def custom(n, when):
    """시각만 바꾼 블록(16진). 난이도는 직전 블록만으로 정해지므로 틀이 준 nBits 를 그대로 쓴다."""
    t = n('getblocktemplate', {'rules': ['segwit']}); t['curtime'] = when
    return solve(*build(t, bytes.fromhex('5220' + '11' * 32), b'timewarp'), bytes.fromhex(t['rx_key']))


A, V = Node(0, '-mocktime=%d' % (G + 1)).start(), Node(1, '-mocktime=%d' % (G + 1)).start()
DESC = A('getdescriptorinfo', 'raw(5220' + '11' * 32 + ')')['descriptor']
link(A, V)
gen = lambda n, k=1: n('generatetodescriptor', k, DESC, 10 ** 7)
same = lambda: until(lambda: A('getbestblockhash') == V('getbestblockhash'), 120, '피해 노드가 따라옴')


@check('S1 과거 시각(MTP+1)으로 300블록 — 받아들여지고 난이도는 오르기만 한다')
def _():
    for i in range(30):
        gen(A, 10); same()
    h, t, b = tip(V)
    bad = oracle(V, 1, h)
    assert bad is None, f'높이 {bad} 에서 노드 nBits ≠ 정수 ASERT'
    lag = (t - G) - SP * h
    assert h == 300 and lag < -SP * 250, (h, lag)
    harder = LIMIT / target(asert(h, t))
    assert harder > 2 ** 4.5, harder
    return {'height': h, 'schedule_lag_s': lag, 'difficulty_x': round(harder, 2), 'oracle_blocks': h}


@check('S2 미래 상한(+600초)으로 200블록 — 받아들여지고 이득은 2^(600/7200) 에서 멈춘다')
def _():
    h, t, _ = tip(V); c = t + SP
    for _ in range(30):              # 정직한 구간: 두 노드 같은 시계, 블록마다 120초
        clock([A, V], c); gen(A); same(); c += SP
    h0 = tip(V)[0]; ratios = []
    for _ in range(200):             # 공격 구간: 공격 노드만 시계를 600초 앞당긴다
        clock([V], c); clock([A], c + FUT); gen(A); same()
        hh, tt, _ = tip(V)
        assert tt == c + FUT, (tt, c)
        ratios.append(target(asert(hh, tt)) / target(asert(hh, tt - FUT)))
        c += SP
    h1 = tip(V)[0]
    bad = oracle(V, h0 - 29, h1)
    assert bad is None, f'높이 {bad} 에서 노드 nBits ≠ 정수 ASERT'
    gain = 2 ** (FUT / HL)
    assert all(abs(r - gain) < 0.002 for r in ratios), (min(ratios), max(ratios))
    # 누적되지 않음: 공격 구간 처음 10블록과 마지막 10블록의 이득이 같다
    first, last = sum(ratios[:10]) / 10, sum(ratios[-10:]) / 10
    assert abs(first - last) < 0.001, (first, last)
    return {'attack_blocks': h1 - h0, 'gain_expected': round(gain, 5), 'gain_min': round(min(ratios), 5), 'gain_max': round(max(ratios), 5),
            'gain_first10': round(first, 5), 'gain_last10': round(last, 5), 'oracle_blocks': h1 - h0 + 30}


@check('S3 상한+1초는 time-too-new 로 거부, 피해 노드 시계가 1초 흐르면 같은 블록을 받는다')
def _():
    link(A, V, on=False)
    now = A('getblockheader', A('getbestblockhash'))['time']
    clock([V], now); clock([A], now + FUT + 1)
    blk = custom(A, now + FUT + 1)
    r1 = V('submitblock', blk)
    clock([V], now + 1)
    r2 = V('submitblock', blk)
    assert r1 == 'time-too-new' and r2 is None, (r1, r2)
    return {'at_limit_plus_1': r1, 'after_1s': 'accepted' if r2 is None else r2}


@check('S4 MTP 이하 시각은 time-too-old 로 거부')
def _():
    mtp = V('getblockheader', V('getbestblockhash'))['mediantime']
    r = V('submitblock', custom(V, mtp))
    assert r == 'time-too-old', r
    return {'at_mtp': r}


@check('S5 경로 독립 — 시각 이력이 달라도 같은 높이·같은 마지막 시각이면 다음 난이도가 같다(최저 한계에서 떨어진 난이도)')
def _():
    # 두 체인 모두 일정보다 늦게(블록당 20초) 찍어 난이도를 한계 위로 올린다. P 는 앞부분 시각을 -15~+400초로 흔들고,
    # 마지막 30블록은 일정대로 찍어(MTP 가 따라잡은 뒤) 두 체인이 같은 시각에 닿는다 → 마지막 블록의 높이·시각이 같다.
    P, Q = Node(2, '-mocktime=%d' % (G + 1)).start(), Node(3, '-mocktime=%d' % (G + 1)).start()
    rnd = random.Random(8); N = 90; base = lambda h: G + 20 * h
    for h in range(1, N + 1):
        for n in (Q, P):
            when = base(h)
            if n is P:
                mtp = P('getblockheader', P('getbestblockhash'))['mediantime']
                when = max(mtp + 1, base(h) + (rnd.randrange(-15, 400) if h <= N - 30 else 0))
            clock([n], max(when, base(h)))
            assert n('submitblock', custom(n, when)) is None, (h, when)
    tp, tq = tip(P), tip(Q)
    assert tp[1] == tq[1] == base(N), ('마지막 시각이 다름', tp, tq)
    nb = [int(n('getblocktemplate', {'rules': ['segwit']})['bits'], 16) for n in (P, Q)]
    hp, hq = headers(P, 1, N), headers(Q, 1, N)
    differ_bits = sum(1 for x, y in zip(hp, hq) if x[2] != y[2])
    assert tp[:2] == tq[:2] and nb[0] == nb[1] == asert(N, base(N)), (tp, tq, nb)
    assert nb[0] != compact(LIMIT) and target(nb[0]) < LIMIT // 2, f'{nb[0]:08x} 는 한계에 너무 가깝다'
    assert differ_bits >= 20 and P('getbestblockhash') != Q('getbestblockhash'), differ_bits
    bad = oracle(P, 1, N) or oracle(Q, 1, N)
    assert bad is None, bad
    P.stop(); Q.stop()
    return {'height': N, 'next_bits_P': f'{nb[0]:08x}', 'next_bits_Q': f'{nb[1]:08x}', 'limit_bits': f'{compact(LIMIT):08x}',
            'heights_with_different_bits': differ_bits, 'max_time_diff_s': max(abs(x[1] - y[1]) for x, y in zip(hp, hq))}


@check('S6 30일 지속 공격 — 늘 +600초를 찍어도 더 생기는 블록은 한 번 약 5개에서 멈춘다(노드와 같은 식)')
def _():
    # 메인넷 규모 수치: 1초에 H 해시, 앵커 난이도는 그 속도에서 120초/블록. 같은 난수열로 정직·공격을 돌린다.
    H = 2_000_000; anchor = compact(2 ** 256 // (H * SP)); lim = 2 ** 256 // 2
    def run(skew, days):
        r = random.Random(42); t = 0.0; h = 0; pt = 0; blocks = {}; coins = 0; issued = 0
        while t < days * 86400:
            b = asert(h, pt, anchor, 0, HL, lim); w = em.work(b)
            t += r.expovariate(1.0) * w / H
            h += 1; pt = int(t) + skew
            s = em.subsidy(w, issued, em.LAB); issued += s
            for d in (1, 7, 30):
                if t <= d * 86400: blocks[d] = h
            if t <= days * 86400: coins = issued
        return blocks, coins
    hb, hc = run(0, 30); ab, ac = run(FUT, 30)
    extra = {d: ab[d] - hb[d] for d in (1, 7, 30)}
    assert all(0 <= x <= 12 for x in extra.values()), extra
    assert abs(extra[30] - extra[1]) <= 6, extra            # 쌓이지 않는다
    return {'extra_blocks': extra, 'expected_once': FUT // SP, 'coins_honest_30d': hc / em.COIN, 'coins_attack_30d': ac / em.COIN,
            'coins_diff_pct': round((ac - hc) / hc * 100, 4)}


A.stop(); V.stop()
ok = all(r['ok'] for r in results)
OUT.write_text(json.dumps({'ok': ok, 'when': int(time.time()), 'results': results}, ensure_ascii=False, indent=1))
print('전체', 'PASS' if ok else 'FAIL', f'{sum(r["ok"] for r in results)}/{len(results)}')
sys.exit(0 if ok else 1)
