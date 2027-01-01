#!/usr/bin/env python3
"""NIST ACVP 와 Wycheproof 원본에서 우리가 쓰는 두 방식만 골라 tests/pq/vectors.json.gz 로 묶는다.
pq_vectors.py 원본폴더   (원본: usnistgov/ACVP-Server gen-val/json-files/*/internalProjection.json, C2SP/wycheproof testvectors_v1)"""
import collections, gzip, hashlib, json, pathlib, sys
src = pathlib.Path(sys.argv[1]); out = pathlib.Path(__file__).resolve().parent.parent / 'tests/pq/vectors.json.gz'
SETS = {'ML-DSA-44': 'ml', 'SLH-DSA-SHA2-128s': 'slh'}
used, skipped, files, cases = collections.Counter(), collections.Counter(), {}, []
read = lambda p: (files.__setitem__(p.name, hashlib.sha256(p.read_bytes()).hexdigest()), json.loads(p.read_bytes()))[1]
for p in sorted(src.glob('*-FIPS20?.json')):
    kind = p.name.split('-')[2]
    for g in read(p)['testGroups']:
        if g['parameterSet'] not in SETS:
            continue
        label = f"NIST {g['parameterSet']} {kind} {g.get('signatureInterface', '')} {g.get('preHash', '')}{' mu' if g.get('externalMu') else ''}".strip()
        if g.get('preHash') == 'preHash':   # 우리 코인은 해시를 먼저 하는 변형(HashML-DSA 등)을 쓰지 않는다
            skipped[label] += len(g['tests']); continue
        for t in g['tests']:
            used[label] += 1
            c = {'set': label, 'id': t['tcId'], 'alg': SETS[g['parameterSet']], 'kind': kind, 'api': g.get('signatureInterface'), 'mu': bool(g.get('externalMu'))}
            if kind == 'keyGen':
                c |= {'seed': t.get('seed') or t['skSeed'] + t['skPrf'] + t['pkSeed'], 'pk': t['pk'], 'sk': t['sk']}
            else:
                c |= {'msg': t['mu'] if g.get('externalMu') else t['message'], 'ctx': t.get('context', ''), 'pk': t['pk'], 'sig': t['signature']}
            if kind == 'sigGen':
                c |= {'sk': t['sk'], 'rnd': t.get('rnd') or t.get('additionalRandomness') or ''}
            if kind == 'sigVer':
                c['ok'] = t['testPassed']
            cases.append(c)
for g in read(src / 'w_mldsa_44_verify_test.json')['testGroups']:
    for t in g['tests']:
        used['Wycheproof ML-DSA-44 verify'] += 1
        cases.append({'set': 'Wycheproof ML-DSA-44 verify', 'id': t['tcId'], 'alg': 'ml', 'kind': 'sigVer', 'api': 'external', 'mu': False, 'msg': t['msg'], 'ctx': t.get('ctx', ''), 'pk': g['publicKey'], 'sig': t['sig'], 'ok': t['result'] == 'valid'})
out.parent.mkdir(exist_ok=True)
out.write_bytes(gzip.compress(json.dumps({'files_sha256': files, 'used': used, 'skipped': skipped, 'cases': cases}).encode(), 9, mtime=0))
print(json.dumps({'used': used, 'skipped': skipped, 'cases': len(cases), 'bytes': out.stat().st_size}, indent=1))
