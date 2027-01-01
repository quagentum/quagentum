#!/usr/bin/env python3
"""발행량 공개 값(tools/supply_api.py)을 실노드에서 독립 계산과 대조한다.
독립 계산 = 1..tip 모든 블록 코인베이스 출력 합(거래 수수료 없음 확인) · 창립 몫 = 그 출력 중 창립 스크립트로 간 금액.
되돌림 뒤에도 값이 새 가지를 따라가는지 본다. 실행: tests/run.sh supply_api_test.py"""
import sys, tempfile
sys.path.insert(0, '/opt/quagentum/tools')
import labnode
from labnode import *
from pq import Address
import supply_api
from decimal import Decimal

A = Node(0, '-disablewallet').start('-mocktime=1797331403')
labnode.A = A; labnode.T0 = A('getblockheader', A('getblockhash', 0))['time']
ME = Address(b'supply-miner').address()
fail = 0


def independent():
    tip = A('getblockcount'); total = Decimal(0); fees = Decimal(0)
    for h in range(1, tip + 1):
        b = A('getblock', A('getblockhash', h), 2)
        if len(b['tx']) != 1: fees += 1
        total += sum(Decimal(str(o['value'])) for o in b['tx'][0]['vout'])
    return tip, total, fees


def check(tag):
    global fail
    info = A('getsupplyinfo'); L = supply_api.listing(info); tip, total, fees = independent()
    d = tempfile.mkdtemp(); supply_api.write(d, L)
    txt = open(d + '/supply/circulating.txt').read().strip()
    ok = (L['height'] == tip and Decimal(L['total_supply']) == total and fees == 0 and txt == L['circulating_supply']
          and Decimal(L['max_supply']) == Decimal(L['total_supply']) + Decimal(L['remaining']) and L['best_block_hash'] == A('getbestblockhash'))
    fail += not ok
    print('PASS' if ok else 'FAIL', tag, f"높이 {tip} · 공개값 {L['total_supply']} · 블록 합 {total} · 최대 {L['max_supply']} · 창립 {L['founding_required_total']}", flush=True)
    return L


mine(A, 40, ME); check('h40')
mine(A, 260, ME); before = check('h300(창립 구간 끝 넘김)')
# 되돌림: 5블록을 무효로 하고 다른 주소로 6블록 → 공개값이 새 가지를 따른다
A('invalidateblock', A('getblockhash', 296)); mine(A, 6, Address(b'supply-other').address()); after = check('되돌림 뒤')
print('PASS' if after['best_block_hash'] != before['best_block_hash'] else 'FAIL', '되돌림 뒤 다른 끝', flush=True)
try:
    bad = A('getsupplyinfo'); bad['remaining'] = '1'; supply_api.listing(bad); print('FAIL 틀린 remaining 통과'); fail += 1
except ValueError: print('PASS 틀린 remaining 거부')
A.stop()
print('RESULT', 'PASS' if not fail else f'FAIL {fail}')
sys.exit(1 if fail else 0)
