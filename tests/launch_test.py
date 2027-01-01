#!/usr/bin/env python3
"""메인넷 전 노드 작업 시험(실제 노드).
  - 4개 망(lab·labreg·qgtmtest·qgtm)이 각자 켜지고, 출시 값이 확정되지 않은 공개 망은 시작을 거부한다(확정된 망은 -allowprelaunch 없이 켜진다)
  - 망끼리 서로 연결되지 않는다(메시지 시작 바이트가 다르다)
  - Bitcoin 이 높이로 켠 규칙은 4개 망 모두 첫 블록부터 켜져 있다
  - 출시 시각 전에 켠 노드: 다시 켜도 된다 · 블록 틀을 주지 않는다 · 블록을 만들지도 받지도 않는다 · 시각이 되면 받는다
실행: tests/run.sh launch_test.py"""
import json, subprocess
import labnode
from labnode import *
from pq import Address

import atexit

failed = 0
STARTED = []                       # 이 시험이 띄운 노드 전부 — 실패해도 남기지 않는다
_start = Node.start


def _tracked_start(self, *more):
    STARTED.append(self)
    return _start(self, *more)


Node.start = _tracked_start


def kill_all():
    for n in STARTED:
        p = getattr(n, 'proc', None)
        if p and p.poll() is None:
            p.kill()
            p.wait(30)


atexit.register(kill_all)


def test(name):
    """실패하면 띄운 노드를 모두 죽이고 나머지 시험은 건너뛴다(앞 시험의 노드·포트가 뒤 시험을 오염시키지 않게)."""
    def deco(f):
        global failed
        t = time.time()
        if failed:
            print('SKIP', name, '| 앞 시험 실패', flush=True)
            return f
        try:
            print('PASS', name, '|', f() or '', f'({time.time() - t:.1f}s)', flush=True)
        except Exception as e:
            failed += 1
            kill_all()
            print('FAIL', name, '|', type(e).__name__, e, flush=True)
        return f
    return deco


PRELAUNCH = {'qgtm': ('-allowprelaunch',), 'qgtmtest': ('-allowprelaunch',)}
HRP = {'lab': 'qlab', 'labreg': 'qlabrt', 'qgtmtest': 'tqgtm', 'qgtm': 'qgtm'}


def refused(*args, chain, datadir=None):
    """노드가 시작을 거부하는지. 거부 사유(마지막 오류 줄)를 돌려준다."""
    d = datadir or DATA / f'refuse-{chain}-{len(args)}'
    d.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([BIN / 'bitcoind', *([f'-chain={chain}'] if chain else []), f'-datadir={d}', '-listen=0', '-server=0',
                        '-printtoconsole=0', *args], capture_output=True, text=True, timeout=120)
    assert r.returncode != 0, f'{chain} 가 시작을 거부하지 않음'
    return ' '.join(r.stderr.split())


LAUNCH = json.loads((ROOT / 'launch' / 'qgtm-launch.json').read_text())   # 정본 — 어느 망이 확정됐는지는 여기서만 읽는다


@test('출시 값이 확정되지 않은 공개 망은 시작하지 않고, 확정된 망은 -allowprelaunch 없이 켜진다')
def _():
    out = []
    for i, (chain, net) in enumerate((('qgtm', 'main'), ('qgtmtest', 'test'))):
        if not LAUNCH[net]['final']:
            why = refused(chain=chain)
            assert 'not final' in why, why
            out.append(f'{chain}: {why[:60]}')
        else:
            n = Node(30 + i, chain=chain).start()          # -allowprelaunch 없이
            assert n('getblockchaininfo')['chain'] == chain
            got = n('getblockhash', 0)
            assert got == LAUNCH[net]['hash'], (got, LAUNCH[net]['hash'])
            n.stop()
            out.append(f'{chain}: 확정·켜짐(첫 블록 {got[:12]})')
    why = refused(chain='')          # 망을 고르지 않으면 Bitcoin 으로 붙지 않는다
    assert 'post-quantum' in why, why
    return ' / '.join(out)


NODES = {}


@test('-allowprelaunch 노드는 이 컴퓨터 밖으로 나가지 못한다(4차 검토)')
def _():
    out = []
    for i, args in enumerate([('-listen=1', '-bind=0.0.0.0'), ('-listen=1', '-bind=0.0.0.1'), ('-addnode=8.8.8.8:29225',), ('-connect=1.2.3.4',),
                              ('-seednode=seed.example.com',), ('-externalip=1.2.3.4',), ('-proxy=127.0.0.1:9050',), ('-rpcbind=0.0.0.0', '-rpcallowip=0.0.0.0/0'), ('-rpcallowip=10.0.0.0/8',), ('-rpcallowip=127.0.0.1/0',), ('-rpcallowip=::1/64',)]):
        why = refused('-allowprelaunch', *args, chain='qgtm', datadir=DATA / f'prelaunch-out-{i}')
        assert 'keeps the node on this computer' in why, (args, why)
        out.append(args[-1].split('=')[0])
    # 반대 대조: 루프백만 쓰면 켜진다(아래 시험들이 이 상태로 돈다)
    return '거부 ' + ' '.join(out)


@test('4개 망이 각자 켜지고 이름·접두사가 맞다')
def _():
    for i, chain in enumerate(('lab', 'labreg', 'qgtmtest', 'qgtm')):
        n = Node(10 + i, *PRELAUNCH.get(chain, ()), chain=chain).start()
        NODES[chain] = n
        info = n('getblockchaininfo')
        assert info['chain'] == chain and info['blocks'] == 0, info
        a = Address(b'launch-' + chain.encode()).address(HRP[chain])
        assert n('validateaddress', a)['isvalid'], a
        for other, hrp in HRP.items():       # 다른 망 주소는 이 망에서 무효
            if other != chain:
                assert not n('validateaddress', Address(b'x').address(hrp))['isvalid'], (chain, hrp)
    hashes = {c: n('getblockhash', 0) for c, n in NODES.items()}
    assert len(set(hashes.values())) == 4, hashes
    return ', '.join(f'{c} {h[:12]}' for c, h in hashes.items())


@test('망끼리는 연결되지 않는다')
def _():
    names = list(NODES)
    tried = 0
    for a in names:
        for b in names:
            if a < b:
                NODES[a]('addnode', f'127.0.0.1:{NODES[b].p2p}', 'onetry')
                tried += 1
    time.sleep(5)
    for c, n in NODES.items():
        peers = [p for p in n('getpeerinfo') if p['version'] > 0]
        assert not peers, (c, peers)
    return f'{tried}쌍 시도, 핸드셰이크 0'


@test('Bitcoin 이 높이로 켠 규칙이 4개 망 모두 첫 블록부터 켜져 있다')
def _():
    for c, n in NODES.items():
        d = n('getdeploymentinfo')['deployments']
        for name in ('bip34', 'bip65', 'bip66', 'csv'):
            assert d[name]['type'] == 'buried' and d[name]['active'] and d[name]['height'] == 1, (c, name, d[name])
        assert d['segwit']['active'] and d['segwit']['height'] == 0, (c, d['segwit'])
        assert d['taproot']['active'], (c, d['taproot'])
        assert 'testdummy' not in d or not d['testdummy']['active'], (c, d.get('testdummy'))
    for n in NODES.values():
        n.stop()
    return '4개 망 × bip34·65·66·csv·segwit·taproot'


G = []


@test('출시 시각 전에 켠 노드는 다시 켜도 되고, 블록 틀을 주지 않는다')
def _():
    n = Node(20, chain='labreg')
    # labreg 는 시계를 바꿀 수 있어서, 첫 블록 시각(=출시 시각) 1시간 전을 흉내 낸다.
    probe = Node(21, chain='labreg').start()
    g = probe('getblockheader', probe('getblockhash', 0))['time']
    probe.stop()
    G.append(g)
    n.start(f'-mocktime={g - 3600}')
    n.stop()
    n.start(f'-mocktime={g - 3600}')       # WAM 의 실패는 «재시작» 이었다
    n.stop(kill=True)
    n.start(f'-mocktime={g - 3600}')       # 비정상 종료 뒤에도
    try:
        n('getblocktemplate', {'rules': ['segwit']})
        raise AssertionError('출시 전인데 블록 틀을 줌')
    except RpcError as e:
        assert e.code == -10 and 'not started' in str(e), (e.code, e)
        why = str(e)
    labnode.N = n
    return why


@test('출시 전에는 블록을 만들지도 받지도 않고, 출시 시각이 되면 받는다')
def _():
    n, g = labnode.N, G[0]
    addr = Address(b'launch-miner').address()
    try:
        n('generatetoaddress', 1, addr, 1000000)
        raise AssertionError('출시 전인데 블록을 만듦')
    except RpcError as e:
        made = str(e)
    assert n('getblockcount') == 0
    # 출시 뒤의 다른 노드가 캔 블록 1 을 출시 전 노드에 넣어 본다.
    b = Node(22, chain='labreg').start(f'-mocktime={g + 120}')
    h = b('generatetoaddress', 1, addr, 1000000)[0]
    raw = b('getblock', h, 0)
    b_time = [b('getblockheader', h)['time']]
    b.stop()
    res = n('submitblock', raw)
    assert res is not None and n('getblockcount') == 0, res
    # 경계: 블록 시각(g+120)이 «지금 + 600초» 를 넘지 않는 순간부터 받는다.
    assert b_time[0] == g + 120, b_time
    n('setmocktime', g + 120 - 600 - 1)
    assert n('submitblock', raw) is not None and n('getblockcount') == 0
    n('setmocktime', g + 120 - 600)
    after = n('submitblock', raw)
    assert after in (None, 'duplicate', 'inconclusive') and n('getblockcount') == 1, after
    # 이제 블록 틀이 나오고, 미래 시각 보호는 그대로다.
    n('setmocktime', g + 240)
    t = n('getblocktemplate', {'rules': ['segwit']})
    assert t['height'] == 2
    n.stop()
    # 원래 보호는 그대로: 첫 블록이 아닌 끝 블록이 «지금 + 600초» 보다 미래면 시작을 거부한다(시계가 틀린 컴퓨터).
    why = refused(f'-mocktime={g + 120 - 601}', chain='labreg', datadir=n.dir)
    assert 'from the future' in why, why
    n.start(f'-mocktime={g + 240}')
    assert n('getblockcount') == 1
    n.stop()
    return f'만들기 거절: {made[:50]} / 받기 거절: {res} → 출시 뒤 받음 / 미래 끝 블록 재시작 거부'


print('결과:', '모두 통과' if not failed else f'{failed}건 실패')
sys.exit(1 if failed else 0)
