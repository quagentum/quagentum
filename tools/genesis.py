#!/usr/bin/env python3
"""노드 코드를 쓰지 않고 첫 블록을 만들거나(--mine) 검산한다.  genesis.py TEXT TIME BITS [NONCE]"""
import sys, struct, hashlib, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from worklib import Work
d=lambda b:hashlib.sha256(hashlib.sha256(b).digest()).digest()
def push(b): return (bytes([len(b)]) if len(b)<76 else b'\x4c'+bytes([len(b)]))+b
def target(bits): return (bits&0x7fffff)<<(8*((bits>>24)-3))
def build(text,time,bits,nonce=0):
    sig=push(struct.pack('<I',486604799))+push(b'\x04')+push(text.encode())
    tx=struct.pack('<i',1)+b'\x01'+b'\0'*32+b'\xff'*4+bytes([len(sig)])+sig+b'\xff'*4+b'\x01'+struct.pack('<q',0)+b'\x01\x6a'+b'\0'*4
    return struct.pack('<i',4)+b'\0'*32+d(tx)+struct.pack('<III',time,bits,nonce)
if __name__=='__main__':
    text,time,bits=sys.argv[1],int(sys.argv[2]),int(sys.argv[3],16); w=Work(b'\0'*32,threads=2)
    n=int(sys.argv[4]) if len(sys.argv)>4 else w.grind(build(text,time,bits),target(bits))
    h=build(text,time,bits,n); pw=w.hash(h)
    print('nonce',n); print('hash',d(h)[::-1].hex()); print('pow',pw[::-1].hex()); print('pow_ok',int.from_bytes(pw,'little')<=target(bits))
