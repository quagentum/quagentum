"""검증이 일부러 느린, 그러나 유효한 SLH-DSA-SHA2-128s 서명. 공격자는 자기 열쇠로 이런 서명을 만들 수 있다.
맨 위층만 진짜 열쇠로 서명하면 되고, 아래층은 인증 경로를 마음대로 정할 수 있어 해시 사슬이 긴 값을 골라낼 수 있다."""
import hashlib, os
N, D, HP, A, K = 16, 7, 9, 12, 14
WOTS, WPK, TREE, FTREE, FROOT, WPRF = 0, 1, 2, 3, 4, 5


class SlowSlh:
    def __init__(self, seed):     # seed = sk_seed | sk_prf | pk_seed (노드 도구와 같은 순서)
        self.sk, self.ps = seed[:16], seed[32:48]
        self.mid = hashlib.sha256(self.ps + b'\0' * 48)
        self.top = [[self.leaf(j) for j in range(512)]]
        for z in range(1, HP + 1):
            a = self.top[-1]; self.top.append([self.h(self.adr(D - 1, 0, TREE, 0, z, i), a[2 * i] + a[2 * i + 1]) for i in range(len(a) // 2)])
        self.root = self.top[-1][0]; self.pk = self.ps + self.root

    adr = staticmethod(lambda layer, tree, typ, kp, c, h: bytes([layer]) + tree.to_bytes(8, 'big') + bytes([typ]) + kp.to_bytes(4, 'big') + c.to_bytes(4, 'big') + h.to_bytes(4, 'big'))

    def h(self, adr, m):
        x = self.mid.copy(); x.update(adr + m); return x.digest()[:N]

    def chain(self, v, layer, tree, kp, c, a, b):
        for s in range(a, b):
            v = self.h(self.adr(layer, tree, WOTS, kp, c, s), v)
        return v

    def secret(self, kp, c):
        return self.h(self.adr(D - 1, 0, WPRF, kp, c, 0), self.sk)

    def leaf(self, kp):
        return self.h(self.adr(D - 1, 0, WPK, kp, 0, 0), b''.join(self.chain(self.secret(kp, c), D - 1, 0, kp, c, 0, 15) for c in range(35)))

    @staticmethod
    def digits(m):
        d = [x for b in m for x in (b >> 4, b & 15)]; s = 480 - sum(d)
        return d + [s >> 8, s >> 4 & 15, s & 15]

    def steps(self, m):
        return sum(15 - x for x in self.digits(m))

    def grind(self, make, tries):
        """make(16바이트) 의 결과 중 검증 때 해시를 가장 많이 시키는 것."""
        return max(((self.steps(v), x, v) for x in (os.urandom(16) for _ in range(tries)) for v in (make(x),)), key=lambda t: t[0])

    def sign(self, msg, tries=4096):
        R = os.urandom(16); inner = hashlib.sha256(R + self.pk + b'\0\0' + msg).digest(); seed = R + self.ps + inner
        dg = hashlib.sha256(seed + b'\0\0\0\0').digest()[:30]
        idx = [int.from_bytes(dg[:21], 'big') >> (168 - A * (i + 1)) & 4095 for i in range(K)]
        tree = int.from_bytes(dg[21:28], 'big') % 2 ** 54; kp = int.from_bytes(dg[28:30], 'big') % 512
        # FORS: 아무 값이나 넣고, 마지막 나무의 마지막 인증값을 골라 첫 층이 서명할 값을 정한다
        roots, parts = [], []
        for i in range(K):
            p = idx[i]; part = [os.urandom(16)]; n = self.h(self.adr(0, tree, FTREE, kp, 0, i * 4096 + p), part[0])
            for z in range(1, A + 1):
                a = self.adr(0, tree, FTREE, kp, z, (i * 4096 + p) >> z); bit = p >> (z - 1) & 1
                if i == K - 1 and z == A:
                    pre, fr = b''.join(roots), self.adr(0, tree, FROOT, kp, 0, 0)
                    total, s, m = self.grind(lambda x: self.h(fr, pre + self.h(a, x + n if bit else n + x)), tries // 2)
                else:
                    s = os.urandom(16); n = self.h(a, s + n if bit else n + s)
                part.append(s)
            roots.append(n); parts += part
        out = [R, *parts]
        for layer in range(D):
            d = self.digits(m)
            if layer == D - 1:
                assert tree == 0
                out += [self.chain(self.secret(kp, c), layer, 0, kp, c, 0, d[c]) for c in range(35)] + [self.top[z][(kp >> z) ^ 1] for z in range(HP)]
                break
            sig = [os.urandom(16) for _ in range(35)]
            n = self.h(self.adr(layer, tree, WPK, kp, 0, 0), b''.join(self.chain(sig[c], layer, tree, kp, c, d[c], 15) for c in range(35)))
            for z in range(1, HP):
                s = os.urandom(16); sig.append(s); n = self.h(self.adr(layer, tree, TREE, 0, z, kp >> z), s + n if kp >> (z - 1) & 1 else n + s)
            a = self.adr(layer, tree, TREE, 0, HP, 0)
            got, s, m = self.grind(lambda x: self.h(a, x + n if kp >> (HP - 1) & 1 else n + x), tries)
            total += got; out += sig + [s]; kp, tree = tree & 511, tree >> HP
        sig = b''.join(out); assert len(sig) == 7856
        return sig, total
