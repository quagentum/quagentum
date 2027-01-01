#!/usr/bin/env python3
"""코인 망 감시 — 노드 하나를 보고 «지금 망이 건강한가» 를 항목별로 잰다.

항목(각각 따로 판정한다 — 하나를 못 재면 그 항목만 «못 잼» 으로 남기고 초록으로 접지 않는다):
  height        끝 블록이 stall 초 넘게 안 바뀜 → ⚠️, 2배 넘게 → 🔴
  interval      최근 N블록 간격의 중앙값이 목표(120초)의 3배 이상 → ⚠️ (채굴력이 빠졌다)
  hashrate      채굴력 급변: 최근 30블록 추정 ÷ 최근 720블록 추정 ≥ 3 또는 ≤ 1/3 → ⚠️, 10배 → 🔴
                (갑자기 늘면 누군가 큰 채굴력을 들고 들어온 것 — 과반 공격의 전조일 수 있다)
  peers         연결 수 < min_peers → ⚠️, 0 → 🔴
  clock         노드가 보는 피어 시계 차이(timeoffset) |값| ≥ 60초 → ⚠️, 600초 → 🔴
  disk          데이터 폴더 여유 < 10% → ⚠️, < 5% → 🔴
  concentration 최근 N블록 중 한 주소가 캔 몫 ≥ 40% → ⚠️, ≥ 50% → 🔴 (창립 출력은 빼고 센다)
되돌림은 reorg_watch.py 가 맡는다(같은 상태 파일을 쓰지 않는다).

알림은 상태가 «바뀔 때만» 보낸다(같은 경보를 매번 다시 보내지 않는다). 노드를 못 읽으면 3회째에 알린다.
쓰임:
  python3 -I tools/chain_watch.py --rpc 127.0.0.1:29332 --cookie /data/labreg/.cookie --datadir /data \
      --state /var/lib/quagentum-chain/state.json [--once] [--dry] [--json]
"""
import argparse, json, os, shutil, statistics, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rpc import Rpc  # noqa: E402
import attack_cost  # noqa: E402

TARGET_S = 120
DEFAULTS = dict(stall=1800, window=30, long_window=720, interval_mult=3.0, swing=3.0, swing_crit=10.0,
                min_peers=2, clock_warn=60, clock_crit=600, disk_warn=10.0, disk_crit=5.0,
                conc_window=100, conc_warn=0.40, conc_crit=0.50, conc_min_blocks=20)


def _lv(bad, crit):
    return 'crit' if crit else 'warn' if bad else 'ok'


def miner_of(block, founding_scripts):
    """코인베이스에서 창립 출력·0원 출력(약속 등)을 뺀 가장 큰 출력의 스크립트 = 캔 사람."""
    outs = [o for o in block['tx'][0]['vout']
            if o['value'] > 0 and o['scriptPubKey']['hex'] not in founding_scripts]
    return max(outs, key=lambda o: o['value'])['scriptPubKey']['hex'] if outs else None


def measure(rpc, state, cfg, datadir, now=None):
    """항목별 결과 {이름: {level, value, msg}} 를 돌려준다. state 는 끝 블록이 바뀐 시각을 기억한다."""
    now = now or time.time()
    out = {}

    def item(name, fn):
        try:
            out[name] = fn()
        except Exception as e:  # 이 항목만 못 잰다
            out[name] = {'level': 'unknown', 'msg': f'못 잼: {e.__class__.__name__}: {str(e)[:120]}'}

    height = rpc('getblockcount')
    tip = rpc('getbestblockhash')
    if state.get('tip') != tip:
        state.update(tip=tip, height=height, tip_seen_at=now)

    def h_height():
        age = now - state['tip_seen_at']
        return {'level': _lv(age >= cfg['stall'], age >= 2 * cfg['stall']), 'value': height,
                'msg': f'높이 {height}, 끝 블록이 {age / 60:.0f}분째 그대로'}
    item('height', h_height)

    def h_interval():
        n = min(cfg['window'], height)
        if n < 3:
            return {'level': 'ok', 'msg': f'블록 {n}개 — 아직 잴 만큼 없음'}
        times = [rpc('getblockheader', rpc('getblockhash', h))['time'] for h in range(height - n, height + 1)]
        med = statistics.median(b - a for a, b in zip(times, times[1:]))
        return {'level': _lv(med >= cfg['interval_mult'] * TARGET_S, False), 'value': med,
                'msg': f'최근 {n}블록 간격 중앙값 {med:.0f}초 (목표 {TARGET_S})'}
    item('interval', h_interval)

    def h_hashrate():
        if height < cfg['long_window'] // 4:
            return {'level': 'ok', 'msg': '긴 창을 잴 만큼 블록이 없음'}
        short = rpc('getnetworkhashps', cfg['window'])
        long_ = rpc('getnetworkhashps', min(cfg['long_window'], height))
        if not long_:
            return {'level': 'unknown', 'msg': '긴 창 채굴력 0 — 비율을 낼 수 없음'}
        r = short / long_
        bad = r >= cfg['swing'] or r <= 1 / cfg['swing']
        crit = r >= cfg['swing_crit'] or r <= 1 / cfg['swing_crit']
        k10 = attack_cost.confirmations_for(10, short)
        return {'level': _lv(bad, crit), 'value': round(r, 3), 'hashps': short,
                'msg': f'채굴력 최근/하루 = {r:.2f}배 ({attack_cost.fmt_hs(short)}); $10 결제 권장 확인 {k10 or "—"}'}
    item('hashrate', h_hashrate)

    def h_peers():
        n = rpc('getconnectioncount')
        return {'level': _lv(n < cfg['min_peers'], n == 0), 'value': n, 'msg': f'연결 {n}개 (최소 {cfg["min_peers"]})'}
    item('peers', h_peers)

    def h_clock():
        off = rpc('getnetworkinfo')['timeoffset']
        return {'level': _lv(abs(off) >= cfg['clock_warn'], abs(off) >= cfg['clock_crit']), 'value': off,
                'msg': f'피어 시계 차이 {off:+d}초'}
    item('clock', h_clock)

    def h_disk():
        u = shutil.disk_usage(datadir)
        free = 100 * u.free / u.total
        return {'level': _lv(free < cfg['disk_warn'], free < cfg['disk_crit']), 'value': round(free, 1),
                'msg': f'데이터 폴더 여유 {free:.1f}%'}
    item('disk', h_disk)

    def h_conc():
        n = min(cfg['conc_window'], height)
        if n < cfg['conc_min_blocks']:
            return {'level': 'ok', 'msg': f'블록 {n}개 — 집중도를 잴 만큼 없음'}
        founding = {o['script'] for o in rpc('getsupplyinfo')['founding']['outputs']}
        counts = {}
        for h in range(height - n + 1, height + 1):
            m = miner_of(rpc('getblock', rpc('getblockhash', h), 2), founding)
            counts[m] = counts.get(m, 0) + 1
        top, c = max(counts.items(), key=lambda kv: kv[1])
        share = c / n
        return {'level': _lv(share >= cfg['conc_warn'], share >= cfg['conc_crit']), 'value': round(share, 3),
                'miners': len(counts), 'msg': f'최근 {n}블록 중 한 주소가 {share:.0%} ({len(counts)}곳이 캠)'}
    item('concentration', h_conc)
    return out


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


MARK = {'crit': '🔴', 'warn': '⚠️', 'unknown': '❔', 'ok': '✅'}


def run_once(a, rpc, cfg):
    try:
        state = json.load(open(a.state))
    except FileNotFoundError:
        state = {}
    try:
        res = measure(rpc, state, cfg, a.datadir)
    except Exception as e:
        state['fails'] = state.get('fails', 0) + 1
        save(a.state, state)
        print(f'노드 읽기 실패 {e.__class__.__name__} (연속 {state["fails"]}회)', flush=True)
        if state['fails'] == 3:
            notify(f'⚠️ 코인 망 감시: 노드를 3회 연속 못 읽음 — 이 동안의 망 상태는 확인되지 않았다 ({a.label})', a)
        return None
    prev = state.get('levels', {})
    changed = {k: v for k, v in res.items() if prev.get(k) != v['level']}
    state.update(fails=0, levels={k: v['level'] for k, v in res.items()}, checked_at=int(time.time()))
    save(a.state, state)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for k, v in res.items():
            print(f'{MARK[v["level"]]} {k:13} {v["msg"]}', flush=True)
    # 처음 보는 항목이 정상이면 알리지 않는다. 나빠졌거나, 나빴다가 돌아온 것만 알린다.
    lines = [f'{MARK[v["level"]]} {k}: {v["msg"]}' for k, v in changed.items()
             if v['level'] != 'ok' or prev.get(k) not in (None, 'ok')]
    if lines:
        notify(f'코인 망 상태 변화 — {a.label}\n' + '\n'.join(lines), a)
    return res


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--rpc', required=True, help='host:port')
    p.add_argument('--cookie', required=True)
    p.add_argument('--datadir', required=True)
    p.add_argument('--state', required=True)
    p.add_argument('--label', default='노드')
    p.add_argument('--interval', type=int, default=120)
    p.add_argument('--once', action='store_true')
    p.add_argument('--dry', action='store_true')
    p.add_argument('--notify-cmd', default='', help='알림 명령(예: «notify-send»). 글이 마지막 인자로 붙는다. 없으면 표준 출력')
    p.add_argument('--json', action='store_true')
    for k, v in DEFAULTS.items():
        p.add_argument('--' + k.replace('_', '-'), type=type(v), default=v)
    a = p.parse_args(argv)
    cfg = {k: getattr(a, k) for k in DEFAULTS}
    host, port = a.rpc.rsplit(':', 1)
    rpc = Rpc(host, int(port), a.cookie)
    if a.once:
        res = run_once(a, rpc, cfg)
        if res is None:
            return 2
        worst = {v['level'] for v in res.values()}
        return 1 if worst & {'crit', 'warn', 'unknown'} else 0
    while True:
        run_once(a, rpc, cfg)
        time.sleep(a.interval)


if __name__ == '__main__':
    sys.exit(main())
