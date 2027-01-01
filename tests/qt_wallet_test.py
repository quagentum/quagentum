#!/usr/bin/env python3
"""그래픽 지갑(bitcoin-qt) 예행 — 화면이 있는 진짜 지갑 프로그램을 시험망에서 띄워 지갑 일생을 한 바퀴 돈다.

컨테이너 안(인터넷 없음, 가상 화면 Xvfb)에서 실행한다. 지갑 조작은 그 지갑 프로그램 자신의 RPC(-server)로 한다 —
같은 프로세스·같은 지갑 파일이므로 화면에 보이는 지갑과 조작한 지갑이 같다. 화면 판정은 창 제목·캡처 그림으로 한다.

판정
  1. 창 제목이 Quagentum 이고 Bitcoin 이 아니다
  2. 지갑 만들기 → 받기(채굴 보상 성숙) → 잔액이 화면 프로그램에서 보인다
  3. 암호 걸기 → 잠금 상태에서 보내기 거부 → 틀린 암호 거부 → 맞는 암호로 보내기
  4. 백업 파일 → 지갑 내리기 → 다른 이름으로 복구 → 잔액·거래 수·암호가 같다
  5. 화면 단위가 QGTM 이고(설정 단위 0=QGTM), 화면 어디에도 BTC·AIC 단위 글자가 없다 — 우리 코드(빌드 폴더 lib/*.a)의
     문자열 대조. 실행 파일 전체는 보지 않는다: Windows 판은 Qt 를 정적으로 넣어 Qt 의 모니터 제조사 표(AIC·BTC)가 섞인다
  5-1. 함께 넣은 번역이 en·ko 뿐이고, 그 번역(.qm 을 직접 풀어 원문·번역문)에 비트코인 이름이 없다. 문자열 대조로는 못 본다 —
     리눅스 판은 자원을 압축해 넣어 번역 글이 실행 파일에 글자로 안 남는다(그래서 예전 검사는 이 결함을 못 잡았다)
  6. 캡처 그림 3장(첫 화면·잔액·복구 뒤)을 results/qt_wallet/ 에 남긴다 — 사람 눈 확인용

  tests/run_gui.sh tests/qt_wallet_test.py
"""
import json, os, pathlib, re, signal, subprocess, sys, time
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'tools')]
from rpc import Rpc, RpcError

BIN = ROOT / os.environ.get('LAB_BUILD', 'build-gui') / 'bin'
EXE = BIN / os.environ.get('LAB_QT_EXE', 'bitcoin-qt')
WINE = EXE.suffix == '.exe'   # Windows 판: Wine 으로 띄우고, 경로는 Wine 의 Z: 드라이브(= 리눅스 /)로 넘긴다
DATA = pathlib.Path('/data/qt')
OUT = ROOT / 'results' / ('qt_wallet-win' if WINE else 'qt_wallet')
OBJ = BIN.parent if (BIN.parent / 'lib').is_dir() else BIN.parent / 'obj'   # 리눅스 판은 빌드 폴더 = 목적 폴더
BRAND = r'(?i)\bbitcoins\b|\bBitcoin (?:address|network|transaction|URI)s?\b|\bBIP21\b|\bbitcoin:[A-Za-z]'
PASS_OK, PASS_BAD = 'correct horse battery staple', 'wrong words'
PORT = 33001
results = []


def step(name, ok, detail=''):
    results.append(dict(name=name, ok=bool(ok), detail=str(detail)[:600]))
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {str(detail)[:300]}' if detail else ''), flush=True)


QM_MAGIC = bytes.fromhex('3cb86418caef9c95cd211cbf60a1bddd')


def qm_texts(path):
    """Qt .qm 의 원문·번역문을 전부 꺼낸다(qtranslator.cpp 의 메시지 구획 형식)."""
    b = path.read_bytes()
    assert b[:16] == QM_MAGIC, f'{path}: .qm 아님'
    i, out = 16, []
    while i < len(b):
        tag, n = b[i], int.from_bytes(b[i + 1:i + 5], 'big')
        sec, i = b[i + 5:i + 5 + n], i + 5 + n
        if tag != 0x69:      # 메시지 구획만 본다
            continue
        j = 0
        while j < len(sec):
            t = sec[j]; j += 1
            if t in (1, 9):   # 레코드 끝 · 옛 표식
                continue
            if t == 5:        # 옛 표식(4바이트)
                j += 4; continue
            if t not in (2, 3, 4, 6, 7, 8):
                raise ValueError(f'{path}: 모르는 표식 {t}')
            m = int.from_bytes(sec[j:j + 4], 'big'); j += 4
            if m == 0xFFFFFFFF:
                continue
            d = sec[j:j + m]; j += m
            out.append(d.decode('utf-16-be' if t in (2, 3, 4) else 'utf-8', errors='replace'))
    return out


def qm_check():
    """빌드 폴더의 bitcoin_locale.qrc 가 실제로 넣는 .qm 만 본다(폴더에는 예전 빌드의 .qm 이 남아 있을 수 있다)."""
    qrc = (OBJ / 'src/qt/bitcoin_locale.qrc').read_text()
    files = re.findall(r'<file alias="([^"]+)">([^<]+)</file>', qrc)
    bad = []
    for _, f in files:
        texts = qm_texts(OBJ / 'src/qt' / f)
        if not texts:   # 해석기가 글을 하나도 못 꺼냈으면 «이름 없음»이 아니라 검사 실패다
            bad.append(f'{pathlib.Path(f).name}: 꺼낸 글 0개')
        for t in texts:
            hit = re.findall(BRAND + r'|비트코인|(?<![A-Za-z])[mµu]?BTC(?![A-Za-z])', t)
            if hit:
                bad.append(f'{pathlib.Path(f).name}: {sorted(set(hit))} «{t[:60]}»')
    return sorted(a for a, _ in files), bad


def until(f, sec=60, what=''):
    end = time.time() + sec
    while time.time() < end:
        try:
            v = f()
            if v:
                return v
        except (OSError, RpcError, json.JSONDecodeError, subprocess.CalledProcessError):
            pass
        time.sleep(0.2)
    raise AssertionError('시간 초과: ' + what)


def x(*a):
    return subprocess.run(a, capture_output=True, text=True, timeout=60, env={**os.environ, 'DISPLAY': ':99'})


def shot(name):
    p = OUT / f'{name}.png'
    r = x('import', '-window', 'root', str(p))
    return p if r.returncode == 0 and p.exists() and p.stat().st_size > 5000 else None


def titles():
    r = x('xdotool', 'search', '--onlyvisible', '--name', '.')
    return [x('xdotool', 'getwindowname', w).stdout.strip() for w in r.stdout.split()]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    xvfb = subprocess.Popen(['Xvfb', ':99', '-screen', '0', '1280x800x24', '-nolisten', 'tcp'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until(lambda: x('xdotool', 'getdisplaygeometry').returncode == 0, 30, '가상 화면')
    # 첫 실행 안내(데이터 폴더 고르기)는 -choosedatadir=0 으로 건너뛴다. 시각은 첫 블록 직후로 고정(초기 동기화 판정이 시험망 시각을 따르게)
    datadir = ('Z:' + str(DATA).replace('/', '\\')) if WINE else str(DATA)
    qt = subprocess.Popen((['wine', str(EXE)] if WINE else [str(EXE)]) + ['-chain=labreg', f'-datadir={datadir}', '-server', f'-rpcport={PORT}', '-choosedatadir=0',
                           '-listen=0', '-dnsseed=0', '-fixedseeds=0', '-listenonion=0', '-natpmp=0', '-rxcaches=1', '-rxthreads=1', '-dbcache=8', '-par=1',
                           '-fallbackfee=0.0001', '-nowallet', '-printtoconsole=0'],
                          env={**os.environ, 'DISPLAY': ':99', **({'WINEPREFIX': '/data/wp'} if WINE else {'QT_QPA_PLATFORM': 'xcb'})}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    rpc = Rpc('127.0.0.1', PORT, DATA / 'labreg' / '.cookie')
    crashed = None
    try:
        until(lambda: rpc('getblockcount') >= 0, 180, '지갑 프로그램 시작')
        until(lambda: any(t for t in titles()), 60, '창')
        ts = titles()
        step('창 제목이 Quagentum, Bitcoin 아님', any('Quagentum' in t for t in ts) and not any('Bitcoin' in t for t in ts), ts)
        step('첫 화면 캡처', shot('1-start'))

        rpc('createwallet', 'w')
        w = Rpc('127.0.0.1', PORT, DATA / 'labreg' / '.cookie'); w.path = '/wallet/w'
        addr = w('getnewaddress', '', 'bech32m')
        step('새 지갑 주소가 시험망 형식', addr.startswith('qlab1') or re.match(r'^[a-z]+1[02-9ac-hj-np-z]{20,}$', addr), addr)
        t0 = time.time()
        # 블록 시각은 «지금» 에서 끝나게 둔다 — 화면은 실제 시계로 «며칠 뒤처짐» 을 판정해 가림막을 띄우기 때문
        base = int(time.time()) - 120 * 115
        for i in range(110):   # 보상 성숙(100) + 여유. 블록마다 시각 120초
            rpc('setmocktime', base + 120 * (i + 1))
            rpc('generatetoaddress', 1, addr, 1000000, timeout=600)
            if i == 0:
                print(f'첫 블록 {time.time() - t0:.1f}초', flush=True)
        print(f'110블록 {time.time() - t0:.1f}초', flush=True)
        bal = Decimal(str(w('getbalance')))
        step('채굴 보상이 성숙해 잔액이 생김', bal > 0, f'{bal} QGTM')
        rpc('setmocktime', 0)   # 화면과 노드가 같은 실제 시계를 본다
        until(lambda: not rpc('getblockchaininfo')['initialblockdownload'], 60, '초기 동기화 끝')
        time.sleep(3)   # 화면 갱신(모델은 비동기)
        warn = rpc('getblockchaininfo').get('warnings') or []
        warn = [warn] if isinstance(warn, str) and warn else (warn if isinstance(warn, list) else [])
        step('노드 경고 없음(«알 수 없는 새 규칙» 거짓 경고 포함)', not warn, warn)
        step('잔액 화면 캡처', shot('2-balance'))

        w('encryptwallet', PASS_OK)
        to = w('getnewaddress')
        try:
            w('sendtoaddress', to, 1); locked = False
        except RpcError as e:
            locked = 'passphrase' in str(e).lower() or 'unlock' in str(e).lower()
        step('암호 건 뒤 잠긴 지갑은 보내기 거부', locked)
        try:
            w('walletpassphrase', PASS_BAD, 30); bad = False
        except RpcError:
            bad = True
        step('틀린 암호 거부', bad)
        w('walletpassphrase', PASS_OK, 30)
        txid = w('sendtoaddress', to, 1)
        rpc('setmocktime', base + 120 * 111); rpc('generatetoaddress', 1, addr, 1000000, timeout=600); rpc('setmocktime', 0)
        step('맞는 암호로 보내기·확인', w('gettransaction', txid)['confirmations'] >= 1, txid)
        w('walletlock')

        before = dict(bal=Decimal(str(w('getbalance'))), n=len(w('listtransactions', '*', 1000)), mine=w('getaddressinfo', to)['ismine'])
        backup = DATA / 'w-backup.dat'
        w('backupwallet', str(backup))
        rpc('unloadwallet', 'w')
        rpc('restorewallet', 'w2', str(backup))
        w2 = Rpc('127.0.0.1', PORT, DATA / 'labreg' / '.cookie'); w2.path = '/wallet/w2'
        after = dict(bal=Decimal(str(w2('getbalance'))), n=len(w2('listtransactions', '*', 1000)), mine=w2('getaddressinfo', to)['ismine'])
        step('백업 파일로 복구: 잔액·거래 수·주소 소유 같음', before == after, f'{before} / {after}')
        try:
            w2('walletpassphrase', PASS_BAD, 30); bad2 = False
        except RpcError:
            bad2 = True
        w2('walletpassphrase', PASS_OK, 30)
        step('복구한 지갑도 같은 암호(틀린 암호 거부·맞는 암호 열림)', bad2 and w2('getwalletinfo').get('unlocked_until', 0) > 0)
        time.sleep(3)
        step('복구 뒤 화면 캡처', shot('3-restored'))

        # 화면 단위: 실행 파일의 단위 문자열에 QGTM 이 있고, 단위 이름으로 BTC·AIC 가 없다
        libs = sorted(str(p) for p in (OBJ / 'lib').glob('lib*.a') if p.name not in ('libtest_util.a', 'libbitcoin-qt.dll.a'))
        strings = subprocess.run(['strings', '-n', '3', *libs], capture_output=True, text=True).stdout
        # 단독 줄 BTC·mBTC·uBTC·SAT 는 Qt 반영 정보에 남는 열거형 «이름표»(BitcoinUnit::Unit)라 화면에 나오지 않는다.
        # 그 네 줄만 뺀다 — 문장 안의 BTC(«1BTC/kvB»·«0.00 BTC» 등)는 그대로 잡는다.
        enum_keys = {'BTC', 'mBTC', 'uBTC', 'SAT'}
        strings = '\n'.join(l for l in strings.splitlines() if l not in enum_keys)
        units = set(re.findall(r'(?<![A-Za-z])(?:[mµ]?QGTM|[mµ]?BTC|sat|AIC)(?![A-Za-z])', strings))
        # 화면 문구에 비트코인 이름이 남지 않았는지(실행 파일 이름 bitcoin-qt·설정 파일 이름은 그대로 두기로 함)
        brand = sorted(set(re.findall(BRAND, strings)))
        step(f'화면 문구에 비트코인 이름 없음(bitcoins·Bitcoin address/network·BIP21·bitcoin: 주소, 라이브러리 {len(libs)}개)', libs and not brand, brand)
        langs, bad = qm_check()
        # 걸린 글은 전부 파일에 남긴다(결과 줄에는 개수와 앞부분만 — 잘라서 숨기지 않는다)
        (OUT / 'qt_wallet_qm_findings.json').write_text(json.dumps(dict(langs=langs, findings=bad), ensure_ascii=False, indent=1))
        step('넣은 번역은 en·ko 뿐이고 번역에 비트코인 이름 없음', langs == ['en', 'ko'] and not bad,
             f'언어 {langs} · 걸린 글 {len(bad)}건(전체: {OUT.name}/qt_wallet_qm_findings.json) {bad[:3]}')
        step('단위 문자열: QGTM 있음, BTC·AIC 없음', 'QGTM' in units and not ({'BTC', 'mBTC', 'µBTC', 'AIC'} & units), sorted(units))
        ts = titles()
        step('복구 뒤에도 창 제목에 Bitcoin 없음', ts and not any('Bitcoin' in t for t in ts), ts)
    except Exception as e:   # 중간에 멈추면 그때까지의 PASS 로 판정하지 않는다
        crashed = f'{type(e).__name__}: {e}'
        step('시험이 끝까지 진행', False, crashed)
    finally:
        try:
            rpc('stop')
            qt.wait(60)
        except Exception:
            qt.send_signal(signal.SIGKILL)
        err = (qt.stderr.read() or b'').decode(errors='replace')[-800:] if qt.stderr else ''
        xvfb.send_signal(signal.SIGTERM)
        ok = crashed is None and results and all(r['ok'] for r in results)
        (OUT / 'qt_wallet.json').write_text(json.dumps(dict(ok=bool(ok), results=results, qt_stderr_tail=err), ensure_ascii=False, indent=1))
        print('RESULT', 'PASS' if ok else 'FAIL', f'{sum(r["ok"] for r in results)}/{len(results)}', flush=True)


if __name__ == '__main__':
    main()
