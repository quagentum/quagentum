#!/usr/bin/env python3
"""채굴기가 도는 중에 받을 주소 파일을 바꾸면, 다시 켜지 않고 다음 블록부터 새 주소로 받는다.
한 주소는 한 번만 받는다: 파일이 그대로면 기다리고, 그 블록이 되돌려지면 같은 주소로 다시 캔다. 실행: tests/run.sh address_file.py"""
from labnode import *

A, B = (Node(i).start('-mocktime=1797331403') for i in range(2))
T = A('getblockheader', A('getblockhash', 0))['time']
A('createwallet', 'w'); B('addnode', f'127.0.0.1:{A.p2p}', 'onetry')
until(lambda: sum(p['version'] > 0 for p in A('getpeerinfo')) > 0, 30, '연결')
to = pathlib.Path('/data/to'); used = [A('getnewaddress') for _ in range(3)]
height = lambda: A('getblockcount')
tick = lambda: settime([A, B], max(T + 120 * (height() + 1), A('getblockheader', A('getbestblockhash'))['time'] + 1))
to.write_text(used[0]); tick(); log = open('/data/m.log', 'w')
m = subprocess.Popen([sys.executable, ROOT / 'miner/agent_miner.py', '--address-file', to, '--rpcport', str(A.port), '--cookie', str(A.dir / 'labreg/.cookie'), '--cpu', '50', '--interval', '1', '--maxload', '100', '--mindisk', '1', '--minmem', '50'], stdout=log, stderr=log)
paid = lambda h: A('getblock', A('getblockhash', h), 2)['tx'][0]['vout'][0]['scriptPubKey']['address']
try:
    for a in used:
        to.with_suffix('.new').write_text(a + '\n'); to.with_suffix('.new').replace(to)
        until(lambda: tick() or (height() and paid(height()) == a), 40, "새 주소로 채굴")
        assert m.poll() is None
        h = height()                      # 파일을 바꾸지 않는 동안(간격 1초짜리 시도가 여러 번 들어갈 시간) 새 블록이 없어야 한다
        for _ in range(12): tick(); time.sleep(1)
        assert height() == h and '새 보상 주소를 기다리는 중' in open('/data/m.log').read(), (h, height())
    seq = [paid(h) for h in range(1, height() + 1)]
    order = [used.index(x) for x in seq]
    assert order == [0, 1, 2], order
    print('PASS 블록마다 받은 주소 순번(주소마다 한 번)', order)
    top = height(); gone = A('getblockhash', top)
    for n in (A, B): n('invalidateblock', gone)
    until(lambda: tick() or (height() >= top and A('getblockhash', top) != gone), 60, '되돌려진 뒤 다시 채굴')
    assert paid(top) == used[2]; print('PASS 되돌려진 블록의 주소로 다시 채굴')
finally:
    m.terminate(); m.wait(30); log.close()
    if m.returncode or sys.exc_info()[0]: print(open('/data/m.log').read()[-600:])
    for n in (A, B): n.stop()
assert m.returncode == 0
