#!/usr/bin/env python3
"""tools/mac/check_sig.py 시험 — 맥 없이, 손으로 만든 최소 Mach-O 로 양성 1건·음성 여러 건.
사용: python3 -I tests/mac_sig_test.py   (빌드 결과물이 없어도 돈다)
"""
import hashlib, os, struct, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools', 'mac'))
import check_sig as C  # noqa: E402

PAGE = 4096


def build(body_len=3 * PAGE + 100, flags=C.CS_ADHOC, htype=2, sig=True, cd_magic=C.CSMAGIC_CD, limit_delta=0):
    """64비트 Mach-O 머리 + 본문 + (선택) LC_CODE_SIGNATURE 와 SuperBlob/CodeDirectory."""
    ncmds = 1 if sig else 0
    hdr = struct.pack('<IiiIIIII', 0xfeedfacf, 0x0100000c, 0, 2, ncmds, 16 if sig else 0, 0, 0)
    lc_len = 16 if sig else 0
    pre = hdr + b'\0' * lc_len + bytes((i * 7) & 0xff for i in range(body_len))
    dataoff = len(pre)
    if not sig:
        return pre
    limit = dataoff + limit_delta
    ncode = (limit + PAGE - 1) // PAGE
    hsize = 32 if htype == 2 else 20
    hfn = hashlib.sha256 if htype == 2 else hashlib.sha1
    cd_head = 0x58
    hashes = b''
    # 머리를 먼저 써 넣어야 페이지 해시가 맞는다 → LC 를 채운 뒤 해시를 계산한다
    total_cd = cd_head + ncode * hsize
    super_len = 12 + 8 + total_cd
    lc = struct.pack('<IIII', C.LC_CODE_SIGNATURE, 16, dataoff, super_len)
    pre = hdr + lc + pre[len(hdr) + lc_len:]
    for i in range(ncode):
        hashes += hfn(pre[i * PAGE:min((i + 1) * PAGE, limit)]).digest()[:hsize]
    cd = struct.pack('>IIIIIIIIIBBBBI', cd_magic, total_cd, 0x20400, flags, cd_head, 0, 0, ncode, limit,
                     hsize, htype, 0, 12, 0)
    cd = cd + b'\0' * (0x38 - len(cd)) + struct.pack('>Q', 0)
    cd = cd + b'\0' * (cd_head - len(cd)) + hashes
    blob = struct.pack('>III', C.CSMAGIC_EMBEDDED, super_len, 1) + struct.pack('>II', 0, 20) + cd
    return pre + blob


def zero_cmd(b):
    b = bytearray(b); struct.pack_into('<I', b, 32 + 4, 0); return bytes(b)


def long_cmds(b):
    b = bytearray(b); struct.pack_into('<I', b, 20, len(b) + 1); return bytes(b)


def _mut(b, fn):
    b = bytearray(b); dataoff, _ = struct.unpack_from('<II', b, 32 + 8); fn(b, dataoff); return bytes(b)


def blob_out(b):      # 항목 오프셋이 서명 영역 밖(파일 앞쪽 머리)을 가리킴
    return _mut(b, lambda x, d: struct.pack_into('>I', x, d + 12 + 4, 0))


def super_long(b):    # 서명 묶음 길이가 선언된 서명 영역보다 큼
    return _mut(b, lambda x, d: struct.pack_into('>I', x, d + 4, 10 ** 6))


def table_out(b):     # 페이지 해시 표 시작이 CodeDirectory 밖
    return _mut(b, lambda x, d: struct.pack_into('>I', x, d + 20 + 16, 10 ** 6))


def bad_page(b):      # 페이지 크기 2^40
    return _mut(b, lambda x, d: struct.pack_into('>B', x, d + 20 + 39, 40))


def huge_count(b):    # 항목 수가 터무니없이 큼
    return _mut(b, lambda x, d: struct.pack_into('>I', x, d + 8, 2 ** 31))


def run(name, data, want_ok, want_text=''):
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(data)
    try:
        e = C.check(f.name)
    finally:
        os.unlink(f.name)
    ok = (e is None) == want_ok and (want_ok or want_text in (e or ''))
    print(f'{"PASS" if ok else "FAIL"} {name}: {e or "유효"}')
    return ok


def main():
    good = build()
    flip = bytearray(good); flip[PAGE + 5] ^= 1
    res = [
        run('양성: 올바른 ad-hoc 서명', good, True),
        run('음성: 서명 뒤 본문 1바이트 변경', bytes(flip), False, '페이지 해시'),
        run('음성: 서명 없음', build(sig=False), False, '서명 없음'),
        run('음성: ad-hoc 아님(flags 0)', build(flags=0), False, 'ad-hoc'),
        run('음성: 모르는 해시 종류', build(htype=9), False, '해시 종류'),
        run('음성: CodeDirectory 없음', build(cd_magic=0x12345678), False, 'CodeDirectory'),
        run('음성: 서명 범위가 서명 시작과 다름', build(limit_delta=-PAGE), False, '서명 범위'),
        run('음성: 64비트 Mach-O 아님', b'\x7fELF' + b'\0' * 64, False, 'Mach-O'),
        run('음성: 서명이 파일 밖을 가리킴', good[:-40], False, '파일 밖'),
        run('음성: 머리만 있고 잘린 파일', good[:40], False, '명령 목록'),
        run('음성: 머리보다 짧은 파일', good[:20], False, '읽을 수 없는'),
        run('음성: 명령 크기 0(무한 반복 유도)', zero_cmd(good), False, '명령 크기'),
        run('음성: 명령 목록이 파일보다 김', long_cmds(good), False, '명령 목록'),
        run('음성: 항목이 서명 영역 밖을 가리킴', blob_out(good), False, '영역 밖'),
        run('음성: 서명 묶음 길이가 영역보다 큼', super_long(good), False, '서명 영역'),
        run('음성: 해시 표가 CodeDirectory 밖', table_out(good), False, 'CodeDirectory 밖'),
        run('음성: 페이지 크기 이상', bad_page(good), False, '페이지 크기'),
        run('음성: 항목 수가 터무니없음', huge_count(good), False, '항목 수'),
    ]
    print('전체 PASS' if all(res) else '실패 있음')
    return 0 if all(res) else 1


if __name__ == '__main__':
    sys.exit(main())
