#!/usr/bin/env python3
"""노드에 들어가는 서명 라이브러리(빌드된 그대로)를 NIST ACVP·Wycheproof 벡터와 대조한다.  tests/pq_vectors.sh"""
import collections, ctypes as C, gzip, json, pathlib, sys
L = C.CDLL(sys.argv[1])
d = json.loads(gzip.decompress((pathlib.Path(__file__).parent / 'pq/vectors.json.gz').read_bytes()))
Z = C.c_size_t; slh = C.byref(C.c_char.in_dll(L, 'slh_dsa_sha2_128s'))
for f in ('slh_sign', 'slh_sign_internal'): getattr(L, f).restype = Z
b = bytes.fromhex; SIG = {'ml': 2420, 'slh': 7856}; PK = {'ml': 1312, 'slh': 32}; SK = {'ml': 2560, 'slh': 64}


def keygen(c):
    pk, sk, s = C.create_string_buffer(PK[c['alg']]), C.create_string_buffer(SK[c['alg']]), b(c['seed'])
    r = L.quagentum_mldsa44_keypair_internal(pk, sk, s) if c['alg'] == 'ml' else L.slh_keygen_internal(sk, pk, s[:16], s[16:32], s[32:], slh)
    return r == 0 and pk.raw == b(c['pk']) and sk.raw == b(c['sk'])


def prefix(c):
    return b'' if c['api'] == 'internal' else bytes([0, len(b(c['ctx']))]) + b(c['ctx'])


def sign(c):
    out, m, pre = C.create_string_buffer(SIG[c['alg']]), b(c['msg']), prefix(c)
    if c['alg'] == 'ml':
        r = L.quagentum_mldsa44_signature_internal(out, m, Z(len(m)), pre, Z(len(pre)), b(c['rnd']) or bytes(32), b(c['sk']), int(c['mu'])) == 0
    else:
        rnd = b(c['rnd']) or b(c['pk'])[:16]   # 무작위 값이 없는 벡터는 표준대로 pk_seed 를 쓴다
        r = (L.slh_sign_internal(out, m, Z(len(m)), b(c['sk']), rnd, slh) if c['api'] == 'internal' else L.slh_sign(out, m, Z(len(m)), b(c['ctx']), Z(len(b(c['ctx']))), b(c['sk']), rnd, slh)) == SIG['slh']
    return r and out.raw == b(c['sig'])


def verify(c):
    s, m, pk, ctx = b(c['sig']), b(c['msg']), b(c['pk']), b(c['ctx'])
    if len(s) != SIG[c['alg']] or len(pk) != PK[c['alg']]:
        return False            # 노드의 PQVerify 도 라이브러리를 부르기 전에 길이로 거른다
    if c['alg'] == 'slh':
        return (L.slh_verify_internal(m, Z(len(m)), s, Z(len(s)), pk, slh) if c['api'] == 'internal' else L.slh_verify(m, Z(len(m)), s, Z(len(s)), ctx, Z(len(ctx)), pk, slh)) == 1
    if c['api'] == 'internal':
        return L.quagentum_mldsa44_verify_internal(s, m, Z(len(m)), None, Z(0), pk, int(c['mu'])) == 0
    return L.quagentum_mldsa44_verify(s, m, Z(len(m)), ctx, Z(len(ctx)), pk) == 0


good, bad, neg = collections.Counter(), [], 0
for c in d['cases']:
    if c['kind'] == 'sigVer':
        ok = verify(c) == c['ok']; neg += not c['ok']
    else:
        ok = keygen(c) if c['kind'] == 'keyGen' else sign(c) and verify(c)
    if ok: good[c['set']] += 1
    else: bad.append((c['set'], c['id']))
for k, n in d['used'].items(): print(f'{good[k]}/{n}', k)
for k, n in d['skipped'].items(): print(f'뺌 {n}', k)
assert len(d['cases']) == sum(d['used'].values()) and neg > 50
print('거부해야 할 것', neg, '| 실패', len(bad), bad[:10]); sys.exit(1 if bad else 0)
