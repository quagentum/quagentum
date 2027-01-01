#!/usr/bin/env python3
"""깊은 되돌림(reorg) 경보 — 노드 하나를 주기적으로 보고, 체인이 몇 블록 되돌려졌는지 잰다.

무엇을 보나:
  1) 되돌림: 지난번 끝 블록이 더는 주 체인에 없으면, 그 블록에서 거슬러 올라가 갈림점을 찾고
     «끊긴 블록 수» = 깊이를 잰다.
  2) 경쟁 가지: getchaintips 의 valid-fork/valid-headers 가지가 길면, 아직 이기지 못한 숨은 체인이
     공개된 것이다(51% 공격의 전조). 가지 하나당 한 번만 알린다.

경보 단계(AIC 확인 수 표와 맞춘다 — 소액은 2확인이라 2블록 되돌림부터 이미 «확인된 결제»가 뒤집힐 수 있다):
  --warn (기본 2) 이상 → ⚠️, --crit (기본 6) 이상 → 🔴.
노드를 못 읽으면 「되돌림 없음」으로 접지 않는다 — 연속 실패 3회째에 알린다.

쓰임:
  python3 -I tools/reorg_watch.py --rpc 127.0.0.1:29332 --cookie /data/labreg/.cookie --state /var/lib/quagentum-reorg/state.json [--once] [--dry]
"""
import argparse, json, os, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rpc import Rpc  # noqa: E402

FORK_STATUSES = {'valid-fork', 'valid-headers', 'headers-only'}


def find_fork(rpc, old_tip, limit=10000):
    """old_tip 에서 거슬러 올라가 주 체인에 있는 첫 조상(갈림점)을 찾는다 → (갈림점 높이, 끊긴 블록 수)."""
    h = rpc('getblockheader', old_tip)
    old_height = h['height']
    steps = 0
    while h['confirmations'] < 0:  # 주 체인 밖이면 -1
        h = rpc('getblockheader', h['previousblockhash'])
        steps += 1
        if steps > limit:
            raise RuntimeError('갈림점을 찾지 못함(한도 초과)')
    return h['height'], old_height - h['height']


def level(depth, warn, crit):
    return 'crit' if depth >= crit else 'warn' if depth >= warn else None


def check(rpc, state, warn, crit):
    """한 번 보고 사건 목록을 돌려준다. state 를 갱신한다."""
    events = []
    tip = rpc('getbestblockhash')
    height = rpc('getblockcount')
    last = state.get('tip')
    if last and last != tip:
        try:
            fork_h, depth = find_fork(rpc, last)
        except Exception as e:  # 지난 끝 블록을 노드가 모른다(데이터 초기화 등) — 깊이를 모른다고 알린다
            events.append({'kind': 'reorg-unknown', 'level': 'warn', 'msg': f'지난 끝 블록을 노드가 모름 ({e.__class__.__name__})'})
        else:
            if depth > 0:
                lv = level(depth, warn, crit)
                events.append({'kind': 'reorg', 'level': lv, 'depth': depth, 'fork_height': fork_h,
                               'old_height': state.get('height'), 'new_height': height,
                               'msg': f'{depth}블록 되돌림 (갈림점 {fork_h}, {state.get("height")} → {height})'})
                state['max_depth'] = max(state.get('max_depth', 0), depth)
    seen = set(state.get('forks_seen', []))
    if last and events and events[-1]['kind'] == 'reorg':
        seen.add(last)  # 방금 되돌려진 옛 가지는 «경쟁 가지»로 또 알리지 않는다(같은 사건)
    for t in rpc('getchaintips'):
        if t['status'] in FORK_STATUSES and t['branchlen'] >= warn and t['hash'] not in seen:
            seen.add(t['hash'])
            events.append({'kind': 'fork', 'level': level(t['branchlen'], warn, crit), 'branchlen': t['branchlen'],
                           'height': t['height'], 'status': t['status'],
                           'msg': f'경쟁 가지 {t["branchlen"]}블록 ({t["status"]}, 높이 {t["height"]})'})
    state.update(tip=tip, height=height, forks_seen=sorted(seen)[-500:], fails=0,
                 checked_at=int(time.time()))
    return events


def notify(text, a):
    """알림: --notify-cmd 가 있으면 그 명령의 마지막 인자로 글을 넘기고, 없으면 표준 출력에 적는다."""
    if a.dry:
        print('[DRY 알림]', text.splitlines()[0]); return 0
    if not a.notify_cmd:
        print(text, flush=True); return 0
    return subprocess.run([*a.notify_cmd.split(), text], stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode


def save(path, state):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w') as fh:
        json.dump(state, fh)
    os.replace(tmp, path)


def run_once(a, rpc):
    try:
        state = json.load(open(a.state))
    except FileNotFoundError:
        state = {}
    try:
        events = check(rpc, state, a.warn, a.crit)
    except Exception as e:
        state['fails'] = state.get('fails', 0) + 1
        save(a.state, state)
        print(f'노드 읽기 실패 {e.__class__.__name__} (연속 {state["fails"]}회)', flush=True)
        if state['fails'] == 3:
            notify(f'⚠️ 되돌림 감시: 노드를 {state["fails"]}회 연속 못 읽음 — 이 동안의 되돌림은 확인되지 않았다 ({a.label})', a)
        return [{'kind': 'read-fail', 'level': None}]
    save(a.state, state)
    for ev in events:
        print(json.dumps(ev, ensure_ascii=False), flush=True)
        if ev['level']:
            mark = '🔴' if ev['level'] == 'crit' else '⚠️'
            notify(f'{mark} 코인 체인 {ev["msg"]} — {a.label}\n'
                   f'소액 결제는 {a.warn}확인, 깊이 {a.crit} 이상은 고액 확인 수도 위협한다. 직거래소 정지 스위치 검토.', a)
    return events


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--rpc', required=True, help='host:port')
    p.add_argument('--cookie', required=True)
    p.add_argument('--state', required=True)
    p.add_argument('--warn', type=int, default=2)
    p.add_argument('--crit', type=int, default=6)
    p.add_argument('--interval', type=int, default=30)
    p.add_argument('--label', default='노드')
    p.add_argument('--once', action='store_true')
    p.add_argument('--dry', action='store_true')
    p.add_argument('--notify-cmd', default='', help='알림 명령(예: «notify-send»). 글이 마지막 인자로 붙는다. 없으면 표준 출력')
    a = p.parse_args(argv)
    host, port = a.rpc.rsplit(':', 1)
    rpc = Rpc(host, int(port), a.cookie)
    if a.once:
        ev = run_once(a, rpc)
        return 2 if any(e['kind'] == 'read-fail' for e in ev) else 0
    while True:
        run_once(a, rpc)
        time.sleep(a.interval)


if __name__ == '__main__':
    sys.exit(main())
