"""양자 내성 주소와 서명. 서명 계산은 노드와 같은 코드(quagentum-pq)가 하고, 주소 조립은 여기서 따로 한다."""
import hashlib, os, pathlib, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC, BUILD = ROOT / os.environ.get('LAB_SRC', 'node'), ROOT / os.environ.get('LAB_BUILD', 'build-q')
sys.path.insert(0, str(SRC / 'test/functional'))
from test_framework.key import TaggedHash, compute_xonly_pubkey, sign_schnorr
from test_framework.script import CScript, OP_2, OP_CHECKMLSIG, OP_CHECKSIGVERIFY, OP_CHECKSLHSIG, TaprootSignatureHash, ser_string
from test_framework.segwit_addr import encode_segwit_address

leaf_hash = lambda s, ver=0xc0: TaggedHash('TapLeaf', bytes([ver]) + ser_string(bytes(s)))
branch = lambda a, b: TaggedHash('TapBranch', min(a, b) + max(a, b))
_tool = None


def ask(*words):
    global _tool
    if _tool is None or _tool.poll() is not None:
        if not (BUILD / 'bin/quagentum-pq').is_file():
            sys.exit(f"{BUILD / 'bin/quagentum-pq'} 없음 — 노드와 서명 도구를 tools/build.sh 로 먼저 빌드한다(LAB_BUILD 로 다른 빌드 폴더)")
        _tool = subprocess.Popen([BUILD / 'bin/quagentum-pq'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    _tool.stdin.write(' '.join(w.hex() if isinstance(w, bytes) else w for w in words) + '\n'); _tool.stdin.flush()
    r = _tool.stdout.readline().strip()
    if r in ('', 'error'):
        raise ValueError('quagentum-pq: ' + words[0])
    return bytes.fromhex(r) if words[0] != 'verify' else r == '1'


class Address:
    """평소 = Schnorr 와 ML-DSA 둘 다, 비상 = SLH-DSA 하나."""
    def __init__(self, seed, leaves=None):
        part = lambda n, size: hashlib.shake_256(n.encode() + b'\0' + seed).digest(size)
        self.ec, self.ml, self.slh = part('schnorr', 32), part('ml', 32), part('slh', 48)
        self.leaves = leaves or {
            'everyday': CScript([compute_xonly_pubkey(self.ec)[0], OP_CHECKSIGVERIFY, ask('key', 'ml', self.ml), OP_CHECKMLSIG]),
            'emergency': CScript([ask('key', 'slh', self.slh), OP_CHECKSLHSIG])}
        h = {n: leaf_hash(s) for n, s in self.leaves.items()}
        if len(h) == 1:
            self.root, self.path = next(iter(h.values())), {n: b'' for n in h}
        else:
            a, b = h
            self.root, self.path = branch(h[a], h[b]), {a: h[b], b: h[a]}
        self.script = CScript([OP_2, self.root])

    def address(self, hrp='qlabrt'):
        return encode_segwit_address(hrp, 2, self.root)

    def sighash(self, tx, spent, leaf, scheme, hash_type=0, index=0):
        return TaprootSignatureHash(tx, spent, hash_type, index, scriptpath=True, leaf_script=self.leaves[leaf], codeseparator_pos=0xffffffff, key_version=scheme)

    def witness(self, leaf, sigs):
        return [*sigs, bytes(self.leaves[leaf]), b'\xc1' + self.path[leaf]]

    def sigs(self, tx, spent, leaf='everyday', index=0):
        h = lambda scheme: self.sighash(tx, spent, leaf, scheme, 0, index)
        if leaf == 'emergency':
            return [ask('sign', 'slh', self.slh, os.urandom(32), h(2))]
        return [ask('sign', 'ml', self.ml, os.urandom(32), h(1)), sign_schnorr(self.ec, h(0))]

    def sign(self, tx, spent, leaf='everyday', index=0):
        return self.witness(leaf, self.sigs(tx, spent, leaf, index))
