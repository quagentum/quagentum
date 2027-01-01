#!/usr/bin/env python3
"""첫 블록의 시각과 난이도를 정하기 위한 모의. 난이도는 노드와 같은 식을 배정밀도로(기준 구현 asert_ref 와 대조), 보상은 정수 기준 구현(emission_ref)으로 계산한다.
낡음 = 첫 블록 시각이 실제 채굴 시작보다 얼마나 앞서 있나. 시작 난이도 = 첫 블록의 기대 해시 수."""
import math, random, statistics as st, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import asert_ref, emission_ref as E
LIMIT = 2**250 - 1
def compact(target):
    size = (target.bit_length() + 7) // 8; m = target >> 8*(size-3) if size > 3 else target << 8*(3-size)
    if m & 0x800000: m >>= 8; size += 1
    return size << 24 | m
def bits_for(work): return compact(min(LIMIT, 2**256 // work))
def next_bits(anchor, offset):
    x = offset/7200
    return compact(min(LIMIT, int(asert_ref.target(anchor)*2.**x))) if x < 300 else compact(LIMIT)
def run(rate, start_work, stale, hours, seed):
    """rate(시간) → 초당 해시. 돌려주는 값: (시각, 간격, 기대해시, 보상 sat)"""
    r = random.Random(seed); anchor = bits_for(start_work); t = 0.; h = 0; issued = 0; rows = []
    while t < hours*3600:
        bits = next_bits(anchor, (int(stale + t) if h else 0) - 120*h); w = E.work(bits)
        # 채굴력이 도중에 바뀌면 남은 시간을 다시 뽑는다(지수분포라 기억이 없다)
        begin = t
        while True:
            dt = r.expovariate(rate(t/3600)/w); edge = (math.floor(t/3600)+1)*3600
            if t + dt <= edge: t += dt; break
            t = edge + 1e-6
        h += 1; s = E.subsidy(w, issued, E.LAB); issued += s; rows.append((t, t-begin, w, s))
    return rows
def table(title, cases, n=30):
    print(f'\n[{title}]\n{"경우":<34}{"첫 1시간 블록":>10}{"첫날 블록":>9}{"첫날 최장 간격(분)":>14}{"첫날 발행":>10}')
    for name, rate, w, stale in cases:
        q = [run(rate, w, stale, 24, s) for s in range(n)]
        print(f'{name:<34}{st.mean(sum(x[0] <= 3600 for x in o) for o in q):>12.0f}{st.mean(map(len, q)):>12.0f}{st.mean(max(x[1] for x in o) for o in q)/60:>14.0f}{st.mean(sum(x[3] for x in o) for o in q)/1e8:>14.3f}')
if __name__ == '__main__':
    PC = 441; W = PC*120
    for w in (1024, W, W*10): assert abs(E.work(bits_for(w))/w - 1) < .001
    for i in range(300):                                  # 빠른 식과 기준 구현: 압축 형식에서 마지막 자리 1 안쪽
        a, o = bits_for(random.Random(i).randrange(1024, 10**8)), random.Random(-i).randrange(-50_000, 50_000)
        x, y = asert_ref.target(next_bits(a, o)), asert_ref.target(asert_ref.next_bits(a, o, 7200, LIMIT)); assert abs(x-y)*2**15 <= y, (a, o)
    table('시험용 PC 441 H/s 혼자, 시각은 정시', [(f'시작 난이도 {k}', lambda h: PC, w, 0) for k, w in (('최저 1,024', 1024), ('PC 의 1/4', W//4), ('PC 에 맞춤', W), ('PC 의 4배', W*4), ('PC 의 20배', W*20))])
    table('첫 블록 시각이 낡음, PC 혼자', [(f'{d}일 전, 난이도 {k}', lambda h: PC, w, d*86400) for d in (1, 4) for k, w in (('최저', 1024), ('PC 에 맞춤', W))])
    table('PC 에 맞춰 시작, 나중에 변화', [('3시간 뒤 10배 합류', lambda h: PC if h < 3 else PC*10, W, 0), ('3~9시간만 100배', lambda h: PC*100 if 3 <= h < 9 else PC, W, 0), ('시작부터 100배', lambda h: PC*100, W, 0)])
