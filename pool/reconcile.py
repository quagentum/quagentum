#!/usr/bin/env python3
"""풀 장부 ↔ 체인 대조(매일). 장부가 말하는 돈이 체인에 실제로 있는지 하나씩 본다.

  1) confirmed 블록: 주 체인에 있고(확인 ≥ 성숙), 코인베이스가 풀 스크립트로 장부의 보상액을 정확히 받았다
  2) orphan 블록: 정말 주 체인 밖이다(주 체인에 있는데 orphan 이면 회원 몫을 떼먹은 것)
  3) 블록마다 적립 합 + 수수료 = 보상
  4) sent 지급: 그 txid 가 주 체인에 있고, 출력이 장부 항목(주소·금액)과 정확히 같다. 장부에 없는 출력으로 돈이 나가지 않았다
  5) 지급 합 ≤ confirmed 적립 합(주소별) — 번 것보다 많이 준 회원이 없다
  6) 지갑에 있는 «pool-payout:» 송금이 전부 장부에 있다(장부 밖 지급 0)
  7) reserved 가 오래(1시간↑) 남아 있지 않다(지급 중 멈춘 것)

못 읽으면 «일치» 로 접지 않는다: 종료 코드 2. 어긋나면 1, 모두 맞으면 0.
쓰임: reconcile.py --rpc 127.0.0.1:P --cookie … --wallet pool --db pool.db --address <풀 주소> [--maturity 100]
"""
import argparse, json, os, sqlite3, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..', 'sdk', 'python')]
from qgtm import Qgtm, to_sat  # noqa: E402

COMMENT = 'pool-payout:'


def reconcile(db_path, node, pool_script, maturity=100, now=None, stale_s=3600):
    now = now or time.time()
    db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    bad = []
    q = lambda sql, *a: db.execute(sql, a).fetchall()
    for bid, h, reward, fee, state in q("SELECT id, hash, reward, fee, state FROM blocks WHERE state IN ('confirmed','orphan')"):
        hdr = node.rpc('getblockheader', h, wallet=False)
        if state == 'orphan':
            if hdr['confirmations'] >= 0:
                bad.append(f'블록 {h[:16]} 은 장부에 orphan 인데 주 체인에 있다')
            continue
        if hdr['confirmations'] < maturity:
            bad.append(f'블록 {h[:16]} 은 confirmed 인데 확인 {hdr["confirmations"]}')
            continue
        cb = node.rpc('getblock', h, 2, wallet=False)['tx'][0]
        got = sum(to_sat(o['value']) for o in cb['vout'] if o['scriptPubKey']['hex'] == pool_script)
        if got != reward:
            bad.append(f'블록 {h[:16]} 풀 출력 {got} ≠ 장부 보상 {reward}')
    for bid, reward, fee, s in q('SELECT b.id, b.reward, b.fee, coalesce(sum(c.amount),0) FROM blocks b LEFT JOIN credits c ON c.block_id=b.id GROUP BY b.id'):
        if s + fee != reward:
            bad.append(f'블록 id {bid}: 적립 {s} + 수수료 {fee} ≠ 보상 {reward}')
    ledger_txids = set()
    for pid, txid, items, total, at, state in q('SELECT id, txid, items, total, at, state FROM payouts'):
        items = dict(q('SELECT address, amount FROM payout_items WHERE payout_id=?', pid))
        if sum(items.values()) != total:
            bad.append(f'지급 {pid}: 항목 합 ≠ total')
        if state == 'reserved':
            if now - at > stale_s:
                bad.append(f'지급 {pid}: {int((now - at) / 60)}분째 예약만 남음(지급 중 멈춤)')
            continue
        ledger_txids.add(txid)
        try:
            tx = node.rpc('getrawtransaction', txid, 1, wallet=False)
        except Exception as e:
            bad.append(f'지급 {pid}: 거래 {txid[:16]} 를 체인에서 못 찾음 ({e})'); continue
        if tx.get('confirmations', 0) < 1:
            bad.append(f'지급 {pid}: 거래가 아직 블록에 없음'); continue
        outs = {}
        for o in tx['vout']:
            a = o['scriptPubKey'].get('address')
            outs[a] = outs.get(a, 0) + to_sat(o['value'])
        for a, v in items.items():
            if outs.get(a) != v:
                bad.append(f'지급 {pid}: {a[:14]}… 장부 {v} ≠ 체인 {outs.get(a)}')
        mine = {a for a in outs if node.rpc('getaddressinfo', a).get('ismine')}
        extra = set(outs) - set(items) - mine
        if extra:
            bad.append(f'지급 {pid}: 장부에 없는 출력 {len(extra)}개')
    earned = dict(q("SELECT address, sum(amount) FROM credits JOIN blocks ON blocks.id=credits.block_id WHERE state='confirmed' GROUP BY address"))
    for a, paid in q('SELECT address, sum(amount) FROM payout_items GROUP BY address'):
        if paid > earned.get(a, 0):
            bad.append(f'{a[:14]}… 번 것 {earned.get(a, 0)} 보다 많이 지급 {paid}')
    for t in node.rpc('listtransactions', '*', 100_000, 0, True):
        if t.get('category') == 'send' and str(t.get('comment', '')).startswith(COMMENT) and t['txid'] not in ledger_txids \
                and t.get('confirmations', 0) >= 0 and not t.get('abandoned'):
            pid = t['comment'][len(COMMENT):]
            if not q("SELECT 1 FROM payouts WHERE id=? AND state='reserved'", pid):
                bad.append(f'지갑의 지급 {t["txid"][:16]}({t["comment"]})이 장부에 없다')
    return sorted(set(bad))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--rpc', required=True); p.add_argument('--cookie', required=True); p.add_argument('--wallet', required=True)
    p.add_argument('--db', required=True); p.add_argument('--address', required=True); p.add_argument('--maturity', type=int, default=100)
    a = p.parse_args(argv)
    host, port = a.rpc.rsplit(':', 1)
    try:
        node = Qgtm(int(port), a.cookie, wallet=a.wallet, host=host)
        script = node.rpc('validateaddress', a.address, wallet=False)['scriptPubKey']
        bad = reconcile(a.db, node, script, a.maturity)
    except Exception as e:
        print(f'❔ 대조 못 함: {e.__class__.__name__}: {e}', flush=True)
        return 2
    for b in bad:
        print('🔴', b)
    print('✅ 장부와 체인 일치' if not bad else f'🔴 어긋남 {len(bad)}건', flush=True)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
