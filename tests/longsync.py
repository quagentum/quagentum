#!/usr/bin/env python3
"""긴 체인 동기화 시험: 21,400블록(키 교체 10회, 21,291번부터 보상 0)을 만든 뒤 빈 노드가 처음부터 검증하며 따라온다.
실행: tests/run.sh longsync.py   결과: results/longsync.json"""
import json, os, pathlib, signal, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
from rpc import Rpc, RpcError
import emission_ref as em

DATA, COUNT = pathlib.Path(os.environ.get('LAB_DATA', '/data')), int(os.environ.get('COUNT', 21400))


def start(i, *extra):
    d = DATA / f's{i}'
    d.mkdir(parents=True)
    p = subprocess.Popen([ROOT / os.environ.get('LAB_BUILD', 'build-q') / 'bin/bitcoind', '-chain=labreg', f'-datadir={d}', f'-bind=127.0.0.1:{31100 + i}', f'-rpcport={32100 + i}', '-listenonion=0', '-natpmp=0',
                          '-dnsseed=0', '-fixedseeds=0', '-rxcaches=1', '-rxthreads=2', '-dbcache=16', '-par=1', '-disablewallet', '-printtoconsole=0', *extra])
    r = Rpc('127.0.0.1', 32100 + i, d / 'labreg/.cookie')
    for _ in range(300):
        try:
            r('getblockcount')
            return p, r
        except (OSError, RpcError, ValueError):
            time.sleep(0.2)
    raise SystemExit('노드가 뜨지 않음')


pa, a = start(0)
t0 = a('getblockheader', a('getblockhash', 0))['time']
# 쓸 사람이 없는 양자 내성 주소(아무 값이나 넣은 P2MR 루트). 시험 전용.
out = 'raw(5220' + '11' * 32 + ')'
desc = a('getdescriptorinfo', out)['descriptor']
t = time.time()
h = 0
while h < COUNT:
    h += 1
    a('setmocktime', t0 + 120 * h)
    a('generatetodescriptor', 1, desc, 1000000)
    if h % 2000 == 0:
        print(f'생성 {h} ({time.time() - t:.0f}s)', flush=True)
made = time.time() - t

# 체인 작업량을 최소 기준으로 줘서, 빈 노드가 사전 동기화(가짜 헤더 거르기)부터 거치게 한다.
work = a('getblockchaininfo')['chainwork']
pb, b = start(1, '-minimumchainwork=' + work, '-debug=net')
b('setmocktime', t0 + 120 * COUNT + 1)
t = time.time()
b('addnode', '127.0.0.1:31100', 'onetry')
last = -1
while b('getblockcount') < COUNT:
    n = b('getblockcount')
    if time.time() - t > 5400:
        raise SystemExit(f'시간 초과, 높이 {n}')
    if n // 4000 != last // 4000:
        print(f'동기화 {n}, 헤더 {b("getblockchaininfo")["headers"]} ({time.time() - t:.0f}s)', flush=True)
        last = n
    time.sleep(2)
took = time.time() - t
ok = a('getbestblockhash') == b('getbestblockhash')
keys = {a('getblockhash', 0)} | {a('getblockhash', k) for k in range(2048, COUNT - 64, 2048)}
res = {'time': time.strftime('%F %T'), 'ok': ok, 'blocks': COUNT, 'keys': len(keys), 'make_sec': round(made), 'sync_sec': round(took), 'headers_per_sec': round(COUNT / took, 1)}
log = (DATA / 's1/labreg/debug.log').read_text(errors='replace')
res['presync'] = 'Initial headers sync transition' in log
ok = ok and res['presync']
# 발행의 끝: 모든 블록의 누적 발행이 기준 계산과 같고, 총량을 넘지 않고, 보상 0 인 블록도 이어진다
issued, zero = 0, None
for k in range(1, COUNT + 1):
    h = b('getblockheader', b('getblockhash', k)); s = em.subsidy(em.work(int(h['bits'], 16)), issued, em.LABREG); issued += s
    if s == 0 and zero is None:
        zero = k
    if round(h['chainissued'] * em.COIN) != issued:
        raise SystemExit(f'누적 발행이 다름: 높이 {k}, 노드 {h["chainissued"]}, 기준 {issued}')
total = round(b('gettxoutsetinfo')['total_amount'] * em.COIN)
res.update(issued=issued, total=total, first_zero_reward=zero)
ok = ok and total == issued <= em.LABREG['supply'] and (COUNT < 21400 or zero is not None)
res['ok'] = ok
for p in (pa, pb):
    p.send_signal(signal.SIGTERM)
    p.wait(60)
(ROOT / 'results/longsync.json').write_text(json.dumps(res, ensure_ascii=False, indent=1))
print(res)
sys.exit(not ok)
