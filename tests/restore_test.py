#!/usr/bin/env python3
"""다른 기기 복구 예행 — «옛 기기»의 지갑을 백업 파일·씨앗으로 «새 기기»에 되살린다.

기기 = 서로 다른 컨테이너. 바깥과 끊긴 docker 망 하나로 «망 노드»에만 이어진다.
- 망 노드(net)  : 시험망 체인을 가진 노드. 채굴·확인 담당
- 옛 기기(old)  : 지갑 만들고 암호 걸고 받고 보낸 뒤 백업 파일 + 씨앗 파일을 남긴다. 그 다음 기기를 통째로 지운다
- 새 기기(new)  : 깨끗한 우분투 22.04 에 «공개 묶음(tar.gz)»만 풀어서 쓴다(빌드 폴더 없음). 백업 파일로 복구
- 새 기기2(new2): 같은 방식, 씨앗 문자열만으로 복구
판정: 잔액·거래 수·먼 주소(미리 만드는 20개 밖) 소유·암호·보내기가 옛 기기와 같다. 손상 백업·틀린 씨앗·틀린 암호는 거부.

  python3 tests/restore_test.py [묶음.tar.gz]   (호스트에서 실행 — docker 만 부른다)
"""
import glob, json, os, pathlib, shutil, subprocess, sys, tempfile, time
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
NET, SUB = 'c02net', '10.98.0.0/29'
IP = dict(net='10.98.0.2', old='10.98.0.3', new='10.98.0.4', new2='10.98.0.5')
UBUNTU = 'ubuntu@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f'   # 묶음을 만든 이미지와 같은 기반(jammy)
PASS_OK, PASS_BAD = 'correct horse battery staple', 'wrong words'
P2P = 41200
results = []


def sh(*a, check=True, inp=None):
    r = subprocess.run(a, capture_output=True, text=True, input=inp, timeout=600)
    if check and r.returncode:
        raise RuntimeError(f'{a[:4]}… → {r.returncode}: {r.stderr.strip()[-500:]}')
    return r


def step(name, ok, detail=''):
    results.append(dict(name=name, ok=bool(ok), detail=str(detail)[:600]))
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {str(detail)[:300]}' if detail else ''), flush=True)


class Dev:
    """기기 하나 = 컨테이너 하나. cli 는 그 기기 안의 bitcoin-cli."""
    def __init__(self, name, image, binpath, mounts=(), setup=None):
        self.name, self.c, self.bin = name, f'quagentum-restore-{name}', binpath
        sh('docker', 'rm', '-f', self.c, check=False)
        args = ['docker', 'run', '-d', '--name', self.c, '--network', NET, '--ip', IP[name], '--cpus', '1', '--memory', '700m', '--memory-swap', '1g',
                '--cpu-shares', '256', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--user', '10777:10777',
                '--tmpfs', '/data:size=300m,uid=10777,mode=700', '--tmpfs', '/home/u:size=200m,uid=10777,mode=700,exec', '-e', 'HOME=/home/u']
        for m in mounts:
            args += ['-v', m]
        sh(*args, image, 'sleep', 'infinity')
        if setup:
            sh('docker', 'exec', self.c, 'sh', '-c', setup)
        sh('docker', 'exec', '-d', self.c, f'{self.bin}/bitcoind', '-chain=labreg', '-datadir=/data', f'-bind={IP[name]}:{P2P}', '-listen=1', '-discover=0',
           '-dnsseed=0', '-fixedseeds=0', '-listenonion=0', '-natpmp=0', '-rxcaches=1', '-rxthreads=1', '-dbcache=8', '-par=1', '-fallbackfee=0.0001',
           '-maxmempool=20', '-printtoconsole=0')
        self.until(lambda: self.cli('getblockcount') >= 0, 120, '시작')

    def cli(self, *a, wallet=None, check=True, raw=False):
        r = sh('docker', 'exec', self.c, f'{self.bin}/bitcoin-cli', '-chain=labreg', '-datadir=/data', *([f'-rpcwallet={wallet}'] if wallet else []), *(json.dumps(x) if isinstance(x, (list, dict)) else str(x) for x in a), check=check)
        if raw or not check:
            return r
        out = r.stdout.strip()
        try:
            return json.loads(out, parse_float=Decimal)
        except ValueError:
            return out

    def until(self, f, sec, what):
        end = time.time() + sec
        while time.time() < end:
            try:
                if f():
                    return
            except (RuntimeError, ValueError, KeyError, TypeError):
                pass
            time.sleep(0.5)
        raise AssertionError(f'{self.name}: 시간 초과 {what}')

    def gone(self):
        sh('docker', 'rm', '-f', self.c, check=False)


def mine(net, n, addr):
    net.cli('generatetoaddress', n, addr, 1000000)


def same(*devs):
    devs[0].until(lambda: len({d.cli('getbestblockhash') for d in devs}) == 1, 180, '같은 끝')


def link(a, b):
    a.cli('addnode', f'{IP[b.name]}:{P2P}', 'add')
    a.until(lambda: a.cli('getconnectioncount') >= 1, 60, f'{b.name} 연결')


def bal(d, w):
    return d.cli('getbalances', wallet=w)['mine']['trusted']


def main():
    bundle = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(str(ROOT / '.repro/*/a/dist/*-linux-x86_64.tar.gz')))[-1]).resolve()
    work = pathlib.Path(tempfile.mkdtemp(prefix='qgtm-restore-'))   # TMPDIR 을 따른다
    os.chmod(work, 0o755)
    (work / 'carry').mkdir(mode=0o777); os.chmod(work / 'carry', 0o777)     # 옛 기기에서 가져온 파일(USB 대신)
    name = bundle.name[:-len('.tar.gz')]
    print('묶음', bundle.name, flush=True)
    sh('docker', 'network', 'rm', NET, check=False)
    sh('docker', 'network', 'create', '--internal', '--subnet', SUB, NET)
    devs = []
    try:
        lab = '/opt/quagentum/build-q/bin'
        net = Dev('net', 'quagentum-run:1', lab, [f'{ROOT}:/opt/quagentum:ro']); devs.append(net)
        old = Dev('old', 'quagentum-run:1', lab, [f'{ROOT}:/opt/quagentum:ro', f'{work}/carry:/carry']); devs.append(old)
        link(old, net)
        net.cli('createwallet', 'n'); na = net.cli('getnewaddress', wallet='n')
        mine(net, 120, na); same(net, old)

        # 옛 기기: 지갑 → 암호 → 받기(가까운 주소·먼 주소) → 보내기
        old.cli('createwallet', 'w'); old.cli('encryptwallet', PASS_OK, wallet='w')
        near = old.cli('getnewaddress', wallet='w')
        far = [old.cli('getnewaddress', wallet='w') for _ in range(45)][-1]          # 미리 만드는 20개 밖
        for a, v in ((near, 12.5), (far, 3.25), (near, 0.75)):
            net.cli('sendtoaddress', a, v, wallet='n')
        mine(net, 1, na); same(net, old)
        old.cli('walletpassphrase', PASS_OK, 600, wallet='w')
        sent = old.cli('sendtoaddress', na, 1.5, wallet='w')
        old.until(lambda: sent in net.cli('getrawmempool'), 60, '보낸 거래 전파')
        mine(net, 1, na); same(net, old)
        before = dict(balance=bal(old, 'w'), txs=len(old.cli('listtransactions', '*', 1000, wallet='w')), near=near, far=far)
        old.cli('backupwallet', '/carry/backup.dat', wallet='w')
        seed = old.cli('exportpqseed', wallet='w')['seed']
        (work / 'carry/seed.txt').write_text(seed + '\n')
        step('옛 기기: 암호 건 지갑, 받기 3(16.5)·보내기 1(1.5) → 15 − 수수료', Decimal('14.99') < before['balance'] < Decimal('15'), before)
        old.cli('walletlock', wallet='w')
        old.gone(); devs.remove(old)
        step('옛 기기를 통째로 지움(자료 폴더 포함)', sh('docker', 'inspect', old.c, check=False).returncode != 0)

        # 새 기기: 깨끗한 우분투 + 공개 묶음만
        setup = f'cd /home/u && tar xzf /bundle/{bundle.name} && cd {name} && sha256sum -c --quiet MANIFEST.sha256'
        new = Dev('new', UBUNTU, f'/home/u/{name}/build/bin', [f'{bundle.parent}:/bundle:ro', f'{work}/carry:/carry:ro'], setup); devs.append(new)
        step('새 기기: 묶음 파일 목록 대조(MANIFEST) 통과·빌드 폴더 없음', sh('docker', 'exec', new.c, 'test', '!', '-e', '/opt/quagentum', check=False).returncode == 0)
        link(new, net); same(net, new)
        bad = work / 'carry/broken.dat'
        shutil.copy(work / 'carry/backup.dat', bad); b = bytearray(bad.read_bytes()); mid = len(b) // 2
        for i in range(mid, mid + 64):
            b[i] ^= 0xff
        bad.write_bytes(bytes(b)); os.chmod(bad, 0o644)
        r = new.cli('restorewallet', 'x', '/carry/broken.dat', check=False)
        step('손상된 백업 파일은 복구 거부', r.returncode != 0 and 'x' not in (new.cli('listwallets') or []), r.stderr.strip()[-200:])
        new.cli('restorewallet', 'r', '/carry/backup.dat')
        after = dict(balance=bal(new, 'r'), txs=len(new.cli('listtransactions', '*', 1000, wallet='r')),
                     near=new.cli('getaddressinfo', near, wallet='r')['ismine'], far=new.cli('getaddressinfo', far, wallet='r')['ismine'])
        step('백업 파일 복구: 잔액·거래 수·가까운/먼 주소 소유 = 옛 기기', after['balance'] == before['balance'] and after['txs'] == before['txs'] and after['near'] and after['far'], dict(before=before, after=after))
        r = new.cli('walletpassphrase', PASS_BAD, 60, wallet='r', check=False)
        step('틀린 암호는 거부(복구해도 암호는 그대로)', r.returncode != 0, r.stderr.strip()[-120:])
        r = new.cli('sendtoaddress', na, 1, wallet='r', check=False)
        step('잠긴 채로는 보내기 거부', r.returncode != 0, r.stderr.strip()[-120:])
        new.cli('walletpassphrase', PASS_OK, 600, wallet='r')
        tx = new.cli('sendtoaddress', na, 2, wallet='r')
        new.until(lambda: tx in net.cli('getrawmempool'), 60, '새 기기 거래 전파')
        mine(net, 1, na); same(net, new)
        conf = net.cli('gettransaction', tx, wallet='n')['confirmations']
        left = bal(new, 'r')
        step('복구한 지갑으로 보내기 → 망에서 확인', conf >= 1 and before['balance'] - Decimal(2) - left < Decimal('0.001'), dict(conf=conf, left=left))

        # 새 기기2: 씨앗 문자열만으로
        new2 = Dev('new2', UBUNTU, f'/home/u/{name}/build/bin', [f'{bundle.parent}:/bundle:ro', f'{work}/carry:/carry:ro'], setup); devs.append(new2)
        link(new2, net); same(net, new2)
        new2.cli('createwallet', 's', 'false', 'true')
        wrong = seed[:-1] + ('q' if seed[-1] != 'q' else 'p')
        r = new2.cli('importpqseed', wrong, wallet='s', check=False)
        step('한 글자 틀린 씨앗은 거부', r.returncode != 0, r.stderr.strip()[-120:])
        new2.cli('importpqseed', pathlib.Path(work / 'carry/seed.txt').read_text().strip(), wallet='s')
        n = 0
        while bal(new2, 's') != left and n < 5:
            n += 1; new2.cli('keypoolrefill', 20 * (n + 1) + 40, wallet='s'); new2.cli('rescanblockchain', wallet='s')
        step('씨앗만으로 복구: 잔액 = 지금 잔액(먼 주소까지 다시 찾기)', bal(new2, 's') == left and new2.cli('getaddressinfo', far, wallet='s')['ismine'], dict(left=left, got=bal(new2, 's'), rescans=n))
        out = new2.cli('sendall', [na], wallet='s')
        new2.until(lambda: out['txid'] in net.cli('getrawmempool'), 60, '전부 보내기 전파')
        mine(net, 1, na); same(net, new2, new)
        step('씨앗 복구 지갑으로 전부 보내기 → 두 복구 지갑 모두 잔액 0', out['complete'] and bal(new2, 's') == 0 and bal(new, 'r') == 0, out)
    finally:
        for k in IP:                      # 만들다 실패한 기기도 지운다(devs 에 들어가기 전 실패)
            sh('docker', 'rm', '-f', f'quagentum-restore-{k}', check=False)
        sh('docker', 'network', 'rm', NET, check=False)
        shutil.rmtree(work, ignore_errors=True)
    rep = dict(test='restore_test', bundle=bundle.name, at=int(time.time()), passed=sum(r['ok'] for r in results), total=len(results), results=results)
    (ROOT / 'results/restore_test.json').write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    print(f"결과 {rep['passed']}/{rep['total']}")
    sys.exit(0 if rep['passed'] == rep['total'] else 1)


if __name__ == '__main__':
    main()
