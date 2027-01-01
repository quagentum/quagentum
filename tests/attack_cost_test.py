#!/usr/bin/env python3
"""금액별 권장 확인 수 — 계산이 단조롭고, 모르는 값은 None 으로 남기며, 한도를 넘으면 «확인 수로 못 지킴» 이다."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
import attack_cost as C

H = 2_000_000
ks = [C.confirmations_for(a, H) for a in (1, 10, 50, 100)]
assert ks[0] == 2, ks                                    # 아주 작은 금액도 바닥(2) 아래로는 안 내려간다
assert all(a <= b for a, b in zip(ks, ks[1:])), ks       # 금액이 크면 확인 수가 줄지 않는다
assert C.confirmations_for(10, H * 10) <= C.confirmations_for(10, H)  # 망이 크면 덜 기다려도 된다
assert C.confirmations_for(10, 0) is None and C.confirmations_for(10, None) is None   # 모르면 0 으로 접지 않는다
assert C.confirmations_for(10_000, H) is None            # 한도(720) 넘음 = 한도로 막아야 함
k = C.confirmations_for(10, H)                            # 정의 그대로: k블록 비용 ≥ 금액×2, k-1 블록은 모자람
per = H * C.ATTACK_MULT * C.BLOCK_S / 3600 * C.USD_PER_HS_HOUR
assert per * k >= 20 > per * (k - 1), (k, per)
assert '못 지킴' in C.confirmation_table(H) and '| 10 |' in C.confirmation_table(H)
print('attack_cost 7/7 통과')
