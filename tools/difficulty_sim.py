#!/usr/bin/env python3
"""난이도 방식 비교. 정수/실수 근사로 블록 시간을 지수분포로 뽑는다. 목표 T=120초."""
import random, statistics as st, sys
T=120.0
def asert(hl):
    def f(ts,diffs,d0):
        h=len(ts)-1
        return d0*2**(-((ts[-1]-ts[0])-T*h)/hl)
    return f
def lwma(N):
    def f(ts,diffs,d0):
        n=min(N,len(ts)-1)
        if n<3: return d0
        s=0;
        for i in range(1,n+1):
            j=len(ts)-1-n+i
            s+=i*max(-6*T,min(6*T,ts[j]-ts[j-1]))
        avg=sum(diffs[-n:])/n
        return avg*T*(n*(n+1)/2)/max(s,n*(n+1)/2*T/20)
    return f
def run(algo,hr,n,seed):
    """hr(t,d)->시간당 해시력 배수. d0=1 이 해시력 1 에서 120초."""
    r=random.Random(seed); ts=[0.0]; df=[1.0]; sol=[]
    for i in range(n):
        d=max(algo(ts,df,1.0),1e-6)
        s=r.expovariate(hr(i,d)/(d*T)); ts.append(ts[-1]+s); df.append(d); sol.append(s)
    return ts,df,sol
def recover(df,start,target):
    for i in range(start,len(df)):
        if abs(df[i]/target-1)<.25: return i-start
    return None
algos={'ASERT 1h':asert(3600),'ASERT 2h':asert(7200),'ASERT 3h':asert(10800),'ASERT 6h':asert(21600),'ASERT 12h':asert(43200),'ASERT 48h':asert(172800),'LWMA 60':lwma(60),'LWMA 90':lwma(90)}
print(f"{'방식':10} | 안정 평균s 난이도흔들림% | x10: 회복블록 회복분 | /10: 회복블록 회복분 최장블록분 | 단타채굴: 평균s 이득%")
for name,a in algos.items():
    sm=[];cv=[];ub=[];ut=[];db=[];dt=[];dm=[];hm=[];hg=[]
    for seed in range(30):
        _,df,s=run(a,lambda i,d:1,3000,seed); sm.append(st.mean(s[500:])); cv.append(st.pstdev(df[500:])/st.mean(df[500:])*100)
        ts,df,s=run(a,lambda i,d:1 if i<500 else 10,2500,seed); k=recover(df,501,10); 
        if k is not None: ub.append(k); ut.append((ts[501+k]-ts[500])/60)
        ts,df,s=run(a,lambda i,d:1 if i<500 else .1,2500,seed); k=recover(df,501,.1); dm.append(max(s[500:900])/60)
        if k is not None: db.append(k); dt.append((ts[501+k]-ts[500])/60)
        # 난이도가 평균보다 10% 낮을 때만 3배 해시력이 들어왔다 나감
        ts,df,s=run(a,lambda i,d:4 if d<1.3 else 1,3000,seed); hm.append(st.mean(s[500:]))
        on=[d for d in df[501:] if d<1.3]; allm=st.mean(df[501:]); hg.append((allm/st.mean(on)-1)*100 if on else 0)
    m=lambda x: st.median(x) if x else float("nan")  # nan = 시험 구간 안에 회복 못함
    print(f"{name:10} | {m(sm):7.1f} {m(cv):6.1f} | {m(ub):5.0f} {m(ut):7.0f} | {m(db):5.0f} {m(dt):8.0f} {m(dm):7.0f} | {m(hm):6.1f} {m(hg):6.1f}")
