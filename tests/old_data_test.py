#!/usr/bin/env python3
"""옛 발행 규칙 노드가 만든 자료 폴더를 새 노드가 거부하고, 그 폴더를 바꾸지 않는지 실제 실행 파일 두 벌로 확인한다.
실행: tests/run.sh old_data_test.py   (옛 실행 파일은 build-oldrule/bin. 저장소에는 없으므로 all.sh 에는 넣지 않는다)"""
import labnode
from labnode import *
from pq import Address

NEW, OLD = labnode.BIN, ROOT / 'build-oldrule/bin'
ver = lambda b: hashlib.sha256((b / 'bitcoind').read_bytes()).hexdigest()
assert ver(NEW) != ver(OLD), '두 실행 파일이 같다'
ME, failed = Address(b'old-data').address(), 0


def files(d):
    """블록·체인 상태 파일의 지문. 로그와 잠금 파일은 켤 때마다 바뀌므로 뺀다."""
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.rglob('*')) if p.is_file() and p.suffix == '.dat' and p.parent.name == 'blocks'}


def refused(n, *more):
    log = n.dir / n.chain / 'debug.log'; at = log.stat().st_size if log.exists() else 0
    p = subprocess.run([NEW / 'bitcoind', f'-chain={n.chain}', f'-datadir={n.dir}', f'-bind=127.0.0.1:{n.p2p}', f'-rpcport={n.port}', '-listenonion=0', '-natpmp=0', '-dnsseed=0',
                        '-fixedseeds=0', '-rxcaches=1', '-rxthreads=1', '-dbcache=8', '-disablewallet', '-txindex=1', '-printtoconsole=0', *more], capture_output=True, text=True, timeout=90)
    return p.returncode, (p.stderr + p.stdout + log.read_bytes()[at:].decode(errors='replace'))


for i, (chain, count) in enumerate((('labreg', 5), ('lab', 0))):
    try:
        labnode.BIN = OLD; n = Node(i, '-disablewallet', '-maxtipage=999999999', chain=chain).start()
        if count: n('generatetoaddress', count, ME, 1000000)
        best, zero = n('getbestblockhash'), n('getblockhash', 0); assert n('getblockcount') == count; n.stop()
        labnode.BIN = NEW; fresh = Node(10 + i, '-disablewallet', '-maxtipage=999999999', chain=chain).start(); now = fresh('getblockhash', 0); fresh.stop()
        assert now != zero, '첫 블록이 같다'
        before = files(n.dir); assert before
        # 관문 둘: 상대 목록의 망 식별값, 그리고 안내대로 그 파일을 치워도 첫 블록
        why = []
        for gate in ('network magic', 'genesis'):
            rc, out = refused(n); hit = [l for l in out.splitlines() if gate in l.lower() and 'rror' in l]
            assert rc != 0 and hit, (gate, rc, [l for l in out.splitlines() if 'rror' in l][:4]); why.append(hit[0][:90])
            (n.dir / chain / 'peers.dat').unlink(missing_ok=True)
        assert files(n.dir) == before, '거부하면서 블록 파일을 바꿨다'
        labnode.BIN = OLD; n.start(); assert (n('getbestblockhash'), n('getblockhash', 0)) == (best, zero), '옛 노드로 다시 열리지 않는다'; n.stop()
        print('PASS', chain, '| 종료 코드', rc, '|', ' / '.join(why), flush=True)
    except Exception as e:
        failed += 1; print('FAIL', chain, '|', type(e).__name__, str(e)[:900], flush=True)
print('결과:', '모두 통과' if not failed else f'{failed}건 실패'); sys.exit(1 if failed else 0)
