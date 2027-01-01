#!/usr/bin/env python3
"""망의 노드 수를 센다 — 시작 노드부터 P2P 로 직접 접속(version 악수)하고 getaddr 로 받은 주소를 따라간다.

시작점: --seed 주소들 + (권장) 우리 노드의 주소록 전체(--rpcport/--cookie → getnodeaddresses 0).
  getaddr 응답은 노드가 첫 요청 때 만든 사본을 하루 가까이 그대로 준다(그래서 새로 들어온 노드가 늦게 보인다) —
  우리 노드 주소록은 RPC 로 지금 것을 읽으므로 이 지연이 없다. 실노드 시험에서 확인.
세는 것: «우리 망 식별값(magic)으로 악수에 성공한 노드» 수(reachable). 주소로만 들은 노드는 known 으로 따로 적는다
(받는 연결을 열지 않은 노드는 바깥에서 셀 수 없다 — 비트코인 노드 집계 사이트들도 같은 한계).
결과는 JSON 한 파일로 원자적으로 쓴다. 표준 라이브러리만. 외부로 나가는 것은 노드에 대한 P2P 접속뿐이다.

  python3 tools/node_count.py --chain qgtmtest --seed seed1.example:29245 --out nodes.json
"""
import argparse, concurrent.futures as cf, hashlib, ipaddress, json, os, pathlib, socket, struct, sys, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
dsha = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()
UA = b'/quagentum-nodecount:0.1/'


def netids(src):
    """망 식별값은 노드 소스(chainparams) 한 곳에서만 읽는다."""
    sys.path[:0] = [str(ROOT / 'tools')]
    import chain_ids
    return {n['name']: n for n in chain_ids.ours(pathlib.Path(src))[0]}


def varint(b, i):
    n = b[i]
    if n < 0xfd:
        return n, i + 1
    w = {0xfd: 2, 0xfe: 4, 0xff: 8}[n]
    return int.from_bytes(b[i + 1:i + 1 + w], 'little'), i + 1 + w


def ip16(host):
    a = ipaddress.ip_address(host)
    return (ipaddress.IPv6Address('::ffff:' + str(a)) if a.version == 4 else a).packed


def unip16(b):
    a = ipaddress.IPv6Address(b)
    return str(a.ipv4_mapped or a)


class Conn:
    def __init__(self, host, port, magic, timeout):
        self.magic, self.buf = magic, b''
        self.s = socket.create_connection((host, port), timeout)
        self.s.settimeout(timeout)
        me = struct.pack('<Q', 0) + ip16('::') + struct.pack('>H', 0)
        them = struct.pack('<Q', 0) + ip16(host) + struct.pack('>H', port)
        self.send('version', struct.pack('<iQq', 70016, 0, int(time.time())) + them + me + os.urandom(8) + bytes([len(UA)]) + UA + struct.pack('<i', 0) + b'\0')

    def send(self, cmd, p=b''):
        self.s.sendall(self.magic + cmd.encode().ljust(12, b'\0') + struct.pack('<I', len(p)) + dsha(p)[:4] + p)

    def recv(self):
        while True:
            if len(self.buf) >= 24:
                if self.buf[:4] != self.magic:
                    raise ConnectionError('다른 망')
                ln = struct.unpack('<I', self.buf[16:20])[0]
                if ln > 4_000_000:
                    raise ConnectionError('메시지가 너무 큼')
                if len(self.buf) >= 24 + ln:
                    cmd, pay = self.buf[4:16].rstrip(b'\0').decode('ascii', 'replace'), self.buf[24:24 + ln]
                    if dsha(pay)[:4] != self.buf[20:24]:
                        raise ConnectionError('체크섬 오류')
                    self.buf = self.buf[24 + ln:]
                    return cmd, pay
            d = self.s.recv(65536)
            if not d:
                raise ConnectionError('상대가 끊음')
            self.buf += d

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def parse_version(p):
    ver, services = struct.unpack('<iQ', p[:12])
    i = 12 + 8 + 26 + 26 + 8
    n, i = varint(p, i)
    ua = p[i:i + n].decode('utf-8', 'replace')[:80]
    height = struct.unpack('<i', p[i + n:i + n + 4])[0] if len(p) >= i + n + 4 else None
    return dict(version=ver, services=services, user_agent=ua, height=height)


def parse_addr(p):
    n, i = varint(p, 0)
    out = []
    for _ in range(min(n, 1000)):
        if i + 30 > len(p):
            break
        t, ip, port = struct.unpack('<I', p[i:i + 4])[0], unip16(p[i + 12:i + 28]), struct.unpack('>H', p[i + 28:i + 30])[0]
        out.append((ip, port, t)); i += 30
    return out


def probe(host, port, magic, timeout, wait):
    """한 노드에 접속해 악수하고 주소를 묻는다. 반환: (정보 또는 None, 들은 주소 목록, 실패 사유)."""
    try:
        c = Conn(host, port, magic, timeout)
    except OSError as e:
        return None, [], f'접속 실패: {type(e).__name__}'
    info, heard = None, []
    try:
        end = time.time() + timeout
        while info is None or not getattr(c, 'acked', False):
            if time.time() > end:
                return None, [], '악수 시간 초과'
            cmd, p = c.recv()
            if cmd == 'version':
                info = parse_version(p); c.send('verack')
            elif cmd == 'verack':
                c.acked = True
        c.send('getaddr')
        # 노드는 주소를 «평균 30초 간격»으로 모아 보낸다(받는 연결 쪽). 첫 묶음은 보통 노드 자신의 주소뿐이라
        # 자기 말고 다른 주소가 들어올 때까지 기다린다(최대 wait 초). 아는 주소가 정말 없으면 끝까지 기다린다.
        end = time.time() + wait
        c.s.settimeout(0.5)
        while time.time() < end and not any((ip, p_) != (host, port) for ip, p_, _ in heard):
            try:
                cmd, p = c.recv()
            except (socket.timeout, TimeoutError):
                continue
            if cmd == 'ping':
                c.send('pong', p)
            elif cmd == 'addr':
                heard += parse_addr(p)
        return info, heard, None
    except (OSError, ConnectionError, struct.error, ValueError, IndexError) as e:
        return info, heard, (f'악수 실패: {e}' if info is None else None)
    finally:
        c.close()


def routable(ip):
    a = ipaddress.ip_address(ip)
    return a.is_global and not a.is_multicast


def crawl(seeds, magic, private=False, timeout=5.0, wait=8.0, limit=5000, workers=16, max_age=3 * 3600, now=None):
    now = now or time.time()
    todo, seen, ok, bad, known = list(dict.fromkeys(seeds)), set(), {}, {}, {}
    with cf.ThreadPoolExecutor(workers) as ex:
        while todo and len(seen) < limit:
            batch = []
            while todo and len(seen) < limit:
                a = todo.pop(0)
                if a not in seen:
                    seen.add(a); batch.append(a)
            for a, (info, heard, err) in zip(batch, ex.map(lambda x: probe(x[0], x[1], magic, timeout, wait), batch)):
                if info is None:
                    bad[a] = err
                    continue
                ok[a] = info
                for ip, port, t in heard:
                    if not (private or routable(ip)) or not port:
                        continue
                    k = (ip, port)
                    if now - t <= max_age:          # 통계만: 최근에 들은 주소. 세는 것은 악수 성공뿐이라 오래된 주소도 따라가 본다
                        known[k] = max(known.get(k, 0), t)
                    if k not in seen:
                        todo.append(k)
    return ok, bad, known


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--chain', required=True)
    ap.add_argument('--src', default=str(ROOT / 'node/src'))
    ap.add_argument('--seed', action='append', required=True, help='host:port (여러 번)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--private', action='store_true', help='사설·루프백 주소도 따라간다(시험망 전용)')
    ap.add_argument('--timeout', type=float, default=5.0)
    ap.add_argument('--wait', type=float, default=90.0, help='getaddr 응답을 기다리는 최대 초(노드는 주소를 평균 30초 간격으로 보낸다)')
    ap.add_argument('--limit', type=int, default=5000)
    ap.add_argument('--rpcport', type=int, help='우리 노드 RPC(같은 서버) — 주소록 전체를 시작점에 더한다')
    ap.add_argument('--cookie')
    a = ap.parse_args()
    net = netids(a.src)[a.chain]
    seeds = []
    for s in a.seed:
        h, _, p = s.rpartition(':')
        for fam, *_, sa in socket.getaddrinfo(h.strip('[]'), int(p or net['port']), type=socket.SOCK_STREAM):
            seeds.append((sa[0], sa[1]))
    if a.rpcport:
        from rpc import Rpc
        for x in Rpc('127.0.0.1', a.rpcport, a.cookie)('getnodeaddresses', 0):
            if x.get('network') in ('ipv4', 'ipv6') and (a.private or routable(x['address'])):
                seeds.append((x['address'], int(x['port'])))
    t0 = time.time()
    ok, bad, known = crawl(seeds, bytes.fromhex(net['magic']), a.private, a.timeout, a.wait, a.limit)
    heights = sorted(i['height'] for i in ok.values() if i['height'] is not None)
    out = dict(chain=a.chain, magic=net['magic'], crawled_at=int(t0), seconds=round(time.time() - t0, 1),
               reachable=len(ok), tried=len(ok) + len(bad), heard_recently=len(known),
               median_height=heights[len(heights) // 2] if heights else None,
               user_agents=sorted({i['user_agent'] for i in ok.values()}),
               nodes=sorted([dict(addr=f'{h}:{p}', **i) for (h, p), i in ok.items()], key=lambda x: x['addr']),
               failed=sorted([dict(addr=f'{h}:{p}', reason=r) for (h, p), r in bad.items()], key=lambda x: x['addr']))
    tmp = a.out + '.tmp'
    pathlib.Path(tmp).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    os.replace(tmp, a.out)
    print(f"{a.chain}: 도달 {out['reachable']} · 시도 {out['tried']} · 최근 들은 주소 {out['heard_recently']} · {out['seconds']}초")


if __name__ == '__main__':
    main()
