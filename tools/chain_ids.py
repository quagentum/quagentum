#!/usr/bin/env python3
"""우리 4개 망(lab·labreg·qgtmtest·qgtm)의 식별값을 노드 소스에서 읽는다 — 값은 소스 한 곳에만 둔다.

읽는 것: kernel/chainparams.cpp(메시지 시작 바이트·P2P 포트·bech32 접두사), chainparamsbase.cpp(RPC 포트).
형식이 바뀌어 값을 못 뽑으면 ValueError 를 낸다(일부만 읽고 넘어가지 않는다).
"""
import re


class NetIdError(ValueError):
    pass


def die(msg):
    raise NetIdError(msg)


def ours(src):
    try:
        cp = (src / 'kernel' / 'chainparams.cpp').read_text()
        base = (src / 'chainparamsbase.cpp').read_text()
    except OSError as e:
        die('노드 소스를 못 읽음: %s' % e)
    m = re.search(r'MAGIC\{\{\s*(.*?)\}\};', cp, re.S)
    p = re.search(r'nDefaultPort = std::array<uint16_t, 4>\{([^}]*)\}', cp)
    h = re.search(r'bech32_hrp = std::array<const char\*, 4>\{([^}]*)\}', cp)
    if not (m and p and h):
        die('노드 소스에서 우리 망 값을 찾지 못함')
    magics = [''.join('%02x' % int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', g)) for g in re.findall(r'\{([^{}]*)\}', m.group(1))]
    ports = [int(x) for x in re.findall(r'\d+', p.group(1))]
    hrps = re.findall(r'"([^"]+)"', h.group(1))
    names = ['lab', 'labreg', 'qgtmtest', 'qgtm']            # CQuagentumParams::Net 순서
    rpc = {n: int(v) for n, v in re.findall(r'CBaseChainParams>\("(\w+)", (\d+)\)', base)}
    if not (len(magics) == len(ports) == len(hrps) == 4) or set(names) - set(rpc):
        die('우리 망 값이 4개가 아님: magic %d port %d hrp %d rpc %s' % (len(magics), len(ports), len(hrps), sorted(rpc)))
    for v in magics:
        if not re.fullmatch('[0-9a-f]{8}', v):
            die('메시지 시작 바이트가 4바이트가 아님: %s' % v)
    for v in ports + list(rpc.values()):
        if not 1024 <= v <= 65535:
            die('포트가 범위(1024~65535) 밖: %d' % v)
    return [dict(name=n, magic=magics[i], port=ports[i], rpc=rpc[n], hrp=hrps[i]) for i, n in enumerate(names)], rpc
