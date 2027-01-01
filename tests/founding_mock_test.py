#!/usr/bin/env python3
"""창립 몫 모의 실행: 창립 몫 키 «셋 중 둘»을 오프라인 기기 셋에서 만들고, 파일만 옮겨 받고·쓰기까지.
보관자 기기 K_A·K_B·K_C = 망에 한 번도 붙지 않은 노드(각자 지갑). N = 망에 붙은 노드(지갑 없음, 감시·전송만).
labreg 의 실제 창립 루트는 공개 문자열로 고정이라 바꿀 수 없다 — 그래서 «몫 수령»은 N 이 블록 보상(코인베이스)을
기간 0 주소로 받게 해 같은 성숙 규칙(100블록)을 거친다. 실행: tests/run.sh founding_mock_test.py"""
import os, re, subprocess, sys, tempfile
import labnode
from labnode import *

KIT = ROOT / 'tools/founding_kit.py'
W = pathlib.Path(tempfile.mkdtemp(dir='/data'))
fail = 0


def ok(cond, name, info=''):
    global fail
    fail += not cond
    print('PASS' if cond else 'FAIL', name, '|', info, flush=True)


def kit(node, *args):
    r = subprocess.run([sys.executable, '-B', str(KIT), args[0], '--chain', 'labreg', '--rpcport', str(node.port), '--cookie', str(node.dir / 'labreg' / '.cookie'), *args[1:]],
                       capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


OFF = ('-connect=0', '-maxconnections=0')
N = Node(0, '-disablewallet').start('-mocktime=1797331403')
labnode.A = N; labnode.T0 = N('getblockheader', N('getblockhash', 0))['time']
K = {h: Node(i, *OFF).start('-mocktime=1797331403') for i, h in ((1, 'A'), (2, 'B'), (3, 'C'))}
for n in K.values():
    n('createwallet', 'w')
ok(all(n('getconnectioncount') == 0 for n in K.values()), '보관자 기기 셋 모두 연결 0')

# 1) 보관자마다 자기 기기에서 키 48개
for h, n in K.items():
    rc, out = kit(n, 'keys', '--holder', h, str(W / f'{h}.keys'))
    ok(rc == 0, f'보관자 {h} 키 파일', out)
    ok(not re.search(r'[0-9a-f]{64}', out), f'보관자 {h} 화면에 키 전체 없음')
ON = Node(4).start('-mocktime=1797331403'); ON('createwallet', 'w'); link(ON, N)
rc, out = kit(ON, 'keys', '--holder', 'A', str(W / 'bad.keys'))
ok(rc != 0 and '망에 붙어' in out and not os.path.exists(W / 'bad.keys'), '망에 붙은 노드에서는 키를 만들지 않음', out[-60:])
link(ON, N, False); ON.stop()

# 2) 조합(K_A 기기) → 다른 사람이 K_B 기기에서 처음부터 다시 만들어 대조
files = [str(W / f'{h}.keys') for h in 'ABC']
rc, out = kit(K['A'], 'combine', *files, str(W / 'roots.txt'), str(W / 'descs.txt')); ok(rc == 0, '루트·설명자 파일', out)
rc, out = kit(K['B'], 'verify', *files, str(W / 'roots.txt'), str(W / 'descs.txt')); ok(rc == 0 and '일치' in out, '다른 기기에서 다시 만들어 일치', out)
roots = [l for l in open(W / 'roots.txt').read().split('\n') if l and not l.startswith('#')]
ok(len(roots) == 48 and len(set(roots)) == 48 and all(re.fullmatch('[0-9a-f]{64}', r) for r in roots), '루트 48개·서로 다름·64자리(launch_freeze --roots 형식)')

# 변조 거부: 키 파일 한 글자·순서·중복
t = open(W / 'B.keys').read(); i = t.index('key5=') + 10
open(W / 'B-bad.keys', 'w').write(t[:i] + ('0' if t[i] != '0' else '1') + t[i + 1:])
rc, out = kit(K['A'], 'combine', files[0], str(W / 'B-bad.keys'), files[2], str(W / 'r2'), str(W / 'd2')); ok(rc != 0 and 'sha256' in out, '한 글자 바뀐 키 파일 거부', out[-60:])
rc, out = kit(K['A'], 'combine', files[1], files[0], files[2], str(W / 'r2'), str(W / 'd2')); ok(rc != 0, '보관자 순서 바뀜 거부', out[-60:])
rc, out = kit(K['A'], 'combine', files[0], files[0], files[2], str(W / 'r2'), str(W / 'd2')); ok(rc != 0, '같은 보관자 파일 두 번 거부', out[-60:])
rc, out = kit(K['C'], 'verify', *files, str(W / 'roots.txt'), str(W / 'd2') if os.path.exists(W / 'd2') else str(W / 'roots.txt')); ok(rc != 0, '다른 설명자 파일이면 불일치')

# 3) 몫 수령: 기간 0 주소로 코인베이스 → 100블록 성숙
line0 = open(W / 'descs.txt').read().split('\n')[1].split(' ', 2); addr0, desc0 = line0[1], line0[2]
ok(N('validateaddress', addr0)['witness_program'] == roots[0], '기간 0 주소 = 루트 0')
from pq import Address
OTHER = Address(b'founding-mock-miner').address()
settime([N], T0 + 120); N('generatetoaddress', 1, addr0, 1000000)
cb = N('getblock', N('getbestblockhash'), 2)['tx'][0]; vout = next(o['n'] for o in cb['vout'] if o['scriptPubKey'].get('address') == addr0)
amount = next(o['value'] for o in cb['vout'] if o['n'] == vout)
coin = {'txid': cb['txid'], 'vout': vout}
dest = Address(b'founding-mock-dest').address()


def psbt(lock=0):
    raw = N('createpsbt', [coin], {dest: round(amount - 0.001, 8)}, lock)
    return N('utxoupdatepsbt', raw, [desc0])


def through(n, p):
    """파일로만 옮긴다: 쓰고 → 다른 기기가 읽어 서명 → 다시 파일"""
    f = W / f'psbt-{n.i}.txt'; f.write_text(p)
    r = n('walletprocesspsbt', f.read_text()); f.write_text(r['psbt']); return r


early = psbt(); s1 = through(K['A'], early); s2 = through(K['C'], s1['psbt'])
ok(s2['complete'], 'A·C 두 서명으로 완성(성숙 전)')
ok(N('testmempoolaccept', [s2['hex']])[0].get('reject-reason') == 'bad-txns-premature-spend-of-coinbase', '성숙 전에는 거부(코인베이스 100블록)', N('testmempoolaccept', [s2['hex']])[0].get('reject-reason'))
mine(N, 100, OTHER)
one = through(K['B'], psbt()); ok(not one['complete'], 'B 혼자는 완성 안 됨')
solo = K['A']('walletprocesspsbt', psbt()); ok(not solo['complete'], 'A 혼자(잠금 없음)는 완성 안 됨')
late = K['A']('walletprocesspsbt', psbt(lock=499_999_999)); r = N('testmempoolaccept', [late['hex']])[0] if late['complete'] else {}
ok(late['complete'] and r.get('reject-reason') == 'non-final', 'A 혼자 환불 길은 높이 499,999,999 전까지 non-final(2분 블록 약 1,900년 — 사실상 없음)', r.get('reject-reason'))
two = through(K['C'], through(K['B'], psbt())['psbt'])
ok(two['complete'], 'B·C 두 서명으로 완성')
txid = N('sendrawtransaction', two['hex']); mine(N, 1, OTHER)
ok(N('getrawtransaction', txid, 1).get('confirmations', 0) == 1, '전송·확정', f'{amount} → 1 확정')
ok(all(n('getconnectioncount') == 0 for n in K.values()), '끝까지 보관자 기기 연결 0')
for n in (N, *K.values()):
    n.stop()
print('RESULT', 'PASS' if not fail else f'FAIL {fail}')
sys.exit(1 if fail else 0)
