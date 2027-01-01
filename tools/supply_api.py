#!/usr/bin/env python3
"""발행량 공개 API 의 값 — 노드 getsupplyinfo 하나에서만 만든다(손으로 적은 수 없음).
쓰기: <노드 cli> getsupplyinfo | python3 tools/supply_api.py <내보낼 폴더>
  → supply.json(전체) · supply/total.txt · supply/circulating.txt · supply/max.txt (상장 사이트가 숫자 하나만 읽는 형식)
유통량 정의: 지금까지 발행된 코인 전부(issued). 잠긴 몫·회사 보유분이 따로 없으므로 빼는 것이 없다.
창립 몫(founding)은 발행량 안에 들어 있고 그 합계를 따로 적는다."""
import json, os, sys
from decimal import Decimal

SCHEMA = 1


def listing(info):
    # 소수 8자리 고정 문자열(1 QGTM = 10^8 단위) — 같은 값이 «2592.9296771»·«2592.92967710» 두 모양으로 나가지 않게
    d = lambda k: Decimal(str(k)).quantize(Decimal('0.00000001'))
    issued, mx = d(info['issued']), d(info['max_supply'])
    if d(info['remaining']) != mx - issued:
        raise ValueError('remaining != max_supply - issued')
    if not (0 <= issued <= mx):
        raise ValueError('issued out of range')
    f = info['founding']
    return {
        'schema_version': SCHEMA, 'ticker': 'QGTM', 'height': info['height'], 'best_block_hash': info['bestblockhash'],
        'max_supply': str(mx), 'total_supply': str(issued), 'circulating_supply': str(issued), 'remaining': str(mx - issued),
        'founding_required_total': str(d(f['required_total'])), 'next_block_subsidy': str(d(info['next_block_subsidy'])),
        'rule': info['rule'], 'source': 'getsupplyinfo',
    }


def write(out, L):
    os.makedirs(os.path.join(out, 'supply'), exist_ok=True)
    tmp = lambda p, s: (open(p + '.tmp', 'w').write(s), os.replace(p + '.tmp', p))
    for k, f in (('total_supply', 'total'), ('circulating_supply', 'circulating'), ('max_supply', 'max')):
        tmp(os.path.join(out, 'supply', f + '.txt'), L[k] + '\n')
    tmp(os.path.join(out, 'supply.json'), json.dumps(L, indent=1) + '\n')


if __name__ == '__main__':
    L = listing(json.load(sys.stdin)); write(sys.argv[1], L); print(json.dumps(L))
