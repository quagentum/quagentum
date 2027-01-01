import ctypes as C, pathlib, sys
_P=pathlib.Path(__file__).resolve().parent.parent/'lib'/('work.dll' if sys.platform=='win32' else 'libwork.so')
if not _P.is_file(): sys.exit(f'{_P} 없음 — 해시 라이브러리를 tools/build_lib.sh 로 먼저 만든다(tools/build.sh 도 만든다)')
L=C.CDLL(str(_P))
L.wl_open.restype=C.c_void_p; L.wl_open.argtypes=[C.c_char_p,C.c_int,C.c_int]
L.wl_close.argtypes=L.wl_stop.argtypes=[C.c_void_p]; L.wl_hash.argtypes=[C.c_void_p,C.c_char_p,C.c_int,C.c_char_p]
L.wl_done.argtypes=[C.c_void_p]; L.wl_done.restype=C.c_uint64
L.wl_grind.argtypes=[C.c_void_p,C.c_char_p,C.c_char_p,C.c_uint32,C.c_uint32]; L.wl_grind.restype=C.c_int64
class Work:
    def __init__(s,key,full=False,threads=1):
        s.p=L.wl_open(key,int(full),threads)
        if not s.p: raise MemoryError('RandomX 메모리 확보 실패')
    def hash(s,d): o=C.create_string_buffer(32); L.wl_hash(s.p,d,len(d),o); return o.raw
    def grind(s,h,target,start=0,count=2**32-1): r=L.wl_grind(s.p,h,target.to_bytes(32,'little'),start,count); return None if r<0 else r
    def stop(s): L.wl_stop(s.p)
    @property
    def done(s): return L.wl_done(s.p)
    def close(s): L.wl_close(s.p); s.p=None
