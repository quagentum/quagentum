#!/usr/bin/env python3
"""Mach-O ad-hoc 서명 확인(맥 없이) — tools/mac/check_sig.py <파일>...

애플 실리콘은 서명이 없거나 내용과 맞지 않는 실행 파일을 죽인다. 리눅스에는 codesign 이 없으므로
서명(LC_CODE_SIGNATURE → CodeDirectory)이 적은 페이지별 해시를 파일 실제 바이트로 다시 계산해 대조한다.
strip 처럼 서명 뒤에 파일을 바꾸는 단계가 서명을 깨뜨렸는지를 이것으로 잡는다.
확인하지 못하는 것: 특수 슬롯(Info.plist·엔타이틀먼트 등 — ad-hoc 실행 파일엔 없다), 커널의 실제 판정.
"""
import hashlib, struct, sys

LC_CODE_SIGNATURE = 0x1d
CSMAGIC_EMBEDDED = 0xfade0cc0
CSMAGIC_CD = 0xfade0c02
CS_ADHOC = 0x2
HASHES = {1: hashlib.sha1, 2: hashlib.sha256}


def check(path):
    try:
        return _check(open(path, 'rb').read())
    except (struct.error, IndexError, OSError, ValueError, OverflowError, MemoryError) as e:   # 잘리거나 깨진 파일 — 통과로 치지 않는다
        return f'읽을 수 없는 구조: {e}'


def _check(b):
    magic, = struct.unpack_from('<I', b, 0)
    if magic != 0xfeedfacf:
        return f'64비트 Mach-O 가 아니다(magic {magic:#x})'
    ncmds, sizeofcmds = struct.unpack_from('<II', b, 16)
    off, sig, end = 32, None, 32 + sizeofcmds
    if end > len(b):
        return '명령 목록이 파일보다 길다'
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', b, off)
        if size < 8 or size % 8 or off + size > end:   # 크기 0 이면 같은 자리를 맴돈다
            return f'명령 크기가 이상하다({size}, 위치 {off})'
        if cmd == LC_CODE_SIGNATURE:
            sig = struct.unpack_from('<II', b, off + 8)
        off += size
    if not sig:
        return '서명 없음(LC_CODE_SIGNATURE)'
    dataoff, datasize = sig
    if dataoff + datasize > len(b):
        return '서명이 파일 밖을 가리킨다'
    # 모든 오프셋·길이는 «선언된 서명 영역» 안에서만 믿는다 — 파일 안 다른 곳을 가리키면 거부
    if datasize < 12:
        return '서명 영역이 너무 작다'
    m, slen, count = struct.unpack_from('>III', b, dataoff)
    if m != CSMAGIC_EMBEDDED:
        return f'서명 묶음 magic 이 다르다({m:#x})'
    if not 12 <= slen <= datasize:
        return f'서명 묶음 길이({slen})가 서명 영역({datasize}) 밖이다'
    if count == 0 or 12 + 8 * count > slen:
        return f'서명 묶음 항목 수가 이상하다({count})'
    cds = []
    for i in range(count):
        _typ, o = struct.unpack_from('>II', b, dataoff + 12 + 8 * i)
        if o < 12 + 8 * count or o + 8 > slen:
            return f'서명 묶음 {i}번째 항목이 영역 밖을 가리킨다({o})'
        bm, blen = struct.unpack_from('>II', b, dataoff + o)
        if blen < 8 or o + blen > slen:
            return f'서명 묶음 {i}번째 항목 길이가 영역 밖이다({blen})'
        if bm == CSMAGIC_CD:
            cds.append((dataoff + o, blen))
    if not cds:
        return 'CodeDirectory 없음'
    for cd, cdlen in cds:
        if cdlen < 0x2c:
            return f'CodeDirectory 가 너무 짧다({cdlen})'
        (_m, _len, ver, flags, hoff, _ioff, _nspecial, ncode, limit,
         hsize, htype, _plat, pagelog) = struct.unpack_from('>IIIIIIIIIBBBB', b, cd)
        if ver >= 0x20300:
            if cdlen < 0x40:
                return f'CodeDirectory 가 판({ver:#x})에 비해 짧다({cdlen})'
            limit64, = struct.unpack_from('>Q', b, cd + 0x38)
            limit = limit64 or limit
        if not flags & CS_ADHOC:
            return f'ad-hoc 서명이 아니다(flags {flags:#x})'
        if htype not in HASHES:
            return f'모르는 해시 종류 {htype}'
        if hsize != HASHES[htype]().digest_size:
            return f'해시 길이({hsize})가 종류와 맞지 않다'
        if not 9 <= pagelog <= 16:
            return f'페이지 크기(2^{pagelog})가 이상하다'
        if hoff + ncode * hsize > cdlen:
            return '페이지 해시 표가 CodeDirectory 밖으로 나간다'
        if limit != dataoff:
            return f'서명 범위({limit})가 서명 시작({dataoff})과 다르다 — 서명 뒤에 파일이 바뀌었다'
        ps = 1 << pagelog
        if ncode != (limit + ps - 1) // ps:
            return f'페이지 수가 맞지 않다({ncode})'
        for i in range(ncode):
            page = b[i * ps:min((i + 1) * ps, limit)]
            want = b[cd + hoff + i * hsize: cd + hoff + (i + 1) * hsize]
            if HASHES[htype](page).digest()[:hsize] != want:
                return f'{i}번째 페이지 해시가 다르다 — 서명 뒤에 내용이 바뀌었다'
    return None


if __name__ == '__main__':
    bad = 0
    for p in sys.argv[1:]:
        e = check(p)
        print(f'{"✓" if not e else "✗"} {p}{"" if not e else ": " + e}')
        bad |= bool(e)
    sys.exit(1 if bad or len(sys.argv) < 2 else 0)
