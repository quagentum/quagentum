#!/usr/bin/env python3
"""ASERT 독립 계산(부동소수 대신 고정밀 십진수). asert_ref.py 앵커bits 오프셋초 반감기"""
import sys; from decimal import Decimal as D, getcontext; getcontext().prec=90
def target(b): return (b&0x7fffff)<<(8*((b>>24)-3))
def compact(t):
    n=(t.bit_length()+7)//8; m=t>>(8*(n-3)) if n>3 else t<<(8*(3-n))
    if m&0x800000: m>>=8; n+=1
    return n<<24|m
def next_bits(anchor,offset,half=7200,limit=None):
    t=int(D(target(anchor))*D(2)**(D(offset)/D(half)))
    return compact(min(t,limit) if limit else t)
if __name__=='__main__': print(f'{next_bits(int(sys.argv[1],16),int(sys.argv[2]),int(sys.argv[3])):08x}')
