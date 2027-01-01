#!/usr/bin/env python3
"""발행 규칙 비교: F 고정 발행(1년 반감) · A 일한 만큼+1년마다 절반 · B 일한 만큼+발행량 기준 절반(빨라도 1년)
C 일한 만큼+남은 수량에 비례해 매 블록 조금씩(절반까지 빨라도 1년, Monero 식).
기준 PC 10 kH/s·100 W, 전기 0.1달러/kWh 는 가정이다. 1 PC 2시간 = 1개(첫 단계)."""
import math, random, sys
CAP=100_000_000; YB=262_800; DAY=720; C0=CAP/(2*YB); HPC=10_000; HCOIN=HPC*7200; USD_H=0.1*0.1  # 100W×0.1달러
def stage_issued(i): return min(60, int(math.floor(math.log2(CAP/(CAP-i))+1e-12))) if i<CAP else 60
def run(kind, pcs, years):
    i=0.; out=[]; first4=0.
    for d in range(years*365):
        n=pcs(d/365); s=stage_issued(i) if kind=='B' else math.log2(CAP/(CAP-i)) if kind=='C' else d//365
        cap=(C0 if kind!='C' else CAP*math.log(2)/YB)/2**s*DAY; work=n*HPC*86400/(HCOIN*2**s)
        e=cap if kind=='F' else min(cap,work)
        e=min(e,CAP-i); i+=e
        if d<4*365: first4+=e
        if (d+1)%365==0: out.append((i,e,n*24*USD_H/e if e else 0,e/n,s))
    return out,first4
P={'100대 유지':lambda y:100,'1,000대 유지':lambda y:1000,'5년간 100→1만대':lambda y:100*100**min(y/5,1),'3개월 뒤 10만대':lambda y:100 if y<.25 else 100_000}
def years():
    Y=30
    for name,f in P.items():
        print(f'\n[{name}]  (누적 만 개 | 1개당 전기세 달러 | PC 1대 하루)')
        for k in 'FABC':
            o,f4=run(k,f,Y)
            print(k,' '.join(f'{y}년:{o[y-1][0]/1e4:,.0f}|{o[y-1][2]:.4f}|{o[y-1][3]:.2f}' for y in (1,2,3,5,7,10,20,30)),f'제안자3%(4년)={f4*.03/1e4:,.1f}만')
def shock(kind, f, hours, seed, genesis_age=0):
    """블록 단위. 난이도는 노드와 같은 식(ASERT, 반감기 7200초). 원래 PC 1대의 하루 수입과 블록 간격을 본다."""
    r=random.Random(seed); anchor=f(0)*HPC*120; minw=64.; t=0.; h=0; rows=[]; n0=0
    if genesis_age: anchor=minw
    while t<hours*3600:
        w=max(minw, anchor*2**(-((t+genesis_age)-120*h)/7200)); H=f(t/3600)*HPC
        dt=r.expovariate(H/w); t+=dt; h+=1
        rew=C0 if kind=='F' else min(C0,w/HCOIN)
        rows.append((t,dt,rew,H))
    return rows
def shocks():
    cases={'10배가 하루 왔다 떠남':lambda h:1000 if not 24<=h<48 else 10000,'절반이 갑자기 떠남':lambda h:1000 if h<24 else 500,'90%가 갑자기 떠남':lambda h:1000 if h<24 else 100}
    for name,f in cases.items():
        print(f'\n[{name}]')
        for k in 'FA':
            a={}
            for s in range(20):
                for t,dt,rew,H in shock(k,f,96,s):
                    x=a.setdefault(int(t//3600)//24,[0,0.,0.,0.]); x[0]+=1; x[1]+=rew; x[2]+=rew/(H/HPC)
                    x[3]=max(x[3],dt)
            print(k,' '.join(f'{d+1}일째: 블록 {v[0]/20:.0f}, 발행 {v[1]/20:,.0f}, PC당 {v[2]/20:.2f}, 최장간격 {v[3]/60:.0f}분' for d,v in sorted(a.items())))
    print('\n[제네시스가 4일 오래된 채 PC 1대로 시작 — 첫 1시간]')
    for k in 'FA':
        q=[shock(k,lambda h:1,1,s,4*86400) for s in range(10)]
        print(k,f'블록 {sum(map(len,q))/10:.0f}, 받은 코인 {sum(x[2] for o in q for x in o)/10:,.4f}')
if __name__=='__main__':
    # 자체 확인: 상한 합, 단계 경계, 1대 2시간=1개
    assert abs(sum(C0/2**k*YB for k in range(60))-CAP)<1
    assert [stage_issued(x) for x in (0,49_999_999,50_000_000,75_000_000,87_500_000)]==[0,0,1,2,3]
    o,_=run('A',P['1,000대 유지'],1); assert abs(o[0][3]-12)<1e-9 and abs(o[0][2]-0.02)<1e-9
    for k in 'FABC':
        for f in P.values(): assert run(k,f,30)[0][-1][0]<=CAP+1
    # C: 상한으로만 나와도 1년에 정확히 절반
    o,_=run('C',lambda y:10**9,1); assert abs(o[0][0]/CAP-.5)<.001,o
    print(f'첫 단계 블록 상한 {C0:.6f}개, 하루 상한 {C0*DAY:,.0f}개, 상한에 닿는 PC {C0*DAY/12:,.0f}대')
    (years if sys.argv[1]=='years' else shocks)()
