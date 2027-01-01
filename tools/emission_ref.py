#!/usr/bin/env python3
"""발행 규칙 기준 구현(정수만). 노드의 GetWorkSubsidy 와 같은 값이어야 한다.
  몫   = min(상한, 기대해시 × 단위보상 ÷ 단위해시)      (내림)
  보상 = 몫 × (총량 − 누적발행) ÷ 총량                  (내림)
누적발행은 각 블록이 받을 수 있었던 보상의 합이다(덜 받아 가도 되살리지 않음). 제네시스는 0.
사용: emission_ref.py check | vectors"""
import random, sys
from fractions import Fraction
COIN=10**8
LAB=dict(supply=100_000_000*COIN, cap=26_375_428_708, unit=COIN, hashes=72_000_000)
LABREG=dict(supply=10_000*COIN, cap=20*COIN, unit=5*COIN, hashes=1)
def work(bits):
    """압축 목표값 → 기대 해시 수. 잘못된 값은 0 (GetBitsProof 와 같음)."""
    e=bits>>24; m=bits&0x7fffff; t=m>>(8*(3-e)) if e<=3 else m<<(8*(e-3))
    w=m>>(8*(3-e)) if e<=3 else m
    if t==0 or (w and bits&0x800000) or (w and (e>34 or (w>0xff and e>33) or (w>0xffff and e>32))): return 0
    return 2**256//(t+1)
def subsidy(w, issued, p):
    if not 0<=issued<=p['supply']: raise ValueError
    return min(p['cap'], w*p['unit']//p['hashes'])*(p['supply']-issued)//p['supply']
def check():
    p=LAB; r=random.Random(1)
    assert 60*60*2*10_000==p['hashes'] and subsidy(p['hashes'],0,p)==COIN                       # PC 1대 2시간 = 1개
    i=0
    for _ in range(262_800): i+=subsidy(2**255,i,p)
    assert abs(i-p['supply']//2)<COIN, i; year=i                                               # 상한으로만 1년 = 절반
    n=262_800
    while True:
        s=subsidy(2**255,i,p)
        if s==0: break
        i+=s; n+=1
        assert i<p['supply']
    print(f'가장 빠른 발행: 1년 {year/COIN:,.4f}개, {n:,}블록(약 {n/262800:.1f}년)에 멈춤, 총 {i/COIN:,.8f}개')
    for q in (LAB,LABREG):
        for _ in range(200_000):
            w=r.randrange(2**r.randrange(1,256)); a=r.randrange(q['supply']+1); s=subsidy(w,a,q)
            exact=min(Fraction(q['cap']),Fraction(w*q['unit'],q['hashes']))*(q['supply']-a)/q['supply']
            assert 0<=s<=q['supply']-a and 0<=exact-s<2 and s<=subsidy(w+1,a,q) and (a==0 or s<=subsidy(w,a-1,q))
    # 지금 노드 값의 한계: JS 정수로 다룰 수 있는 블록 보상인지
    assert p['cap']<2**53
    print('성질 40만 건 통과: 음수 없음, 남은 수량 초과 없음, 해시가 늘면 줄지 않음, 발행이 늘면 늘지 않음')
def vectors():
    r=random.Random(7); B=[0x207fffff,0x2003ffff,0x1f00ffff,0x1e0377ae,0x1d00ffff,0x1b0404cb,0x170331db,0x01003456,0x04923456,0,0xff123456,0x03000001,0x1d800001]
    B+=[(r.randrange(3,33)<<24)|r.randrange(0x800000) for _ in range(400)]
    for k,q in enumerate((LAB,LABREG)):
        for b in B:
            for a in (0,1,q['supply']//2,q['supply']-1,q['supply'],r.randrange(q['supply'])): print(k,b,a,subsidy(work(b),a,q))
if __name__=='__main__': {'check':check,'vectors':vectors}[sys.argv[1]]()
