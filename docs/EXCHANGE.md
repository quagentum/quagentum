# 거래소·서비스 연동 안내 — Quagentum(QGTM)

> 메인넷(`qgtm`)은 아직 시작 전이다. 망 이름·포트·주소 접두어는 노드 소스에 정해져 있고(`docs/NETWORKS.md`),
> 첫 블록 값은 출시 때 확정된다(`launch/qgtm-launch.json`). 지금 실제로 도는 것은 시험망이다.
> 이 문서의 명령·동작은 `tests/sdk_test.py`·`sdk/node/test/live.test.mjs`(실제 노드)가 그대로 돌려 본 것이다.

## 1. 노드 설치

| 무엇 | 시험망 `lab` | 회귀시험망 `labreg` | 메인넷 `qgtm` |
|---|---|---|---|
| 실행 파일 | `bitcoind -chain=lab` | `bitcoind -chain=labreg` | `bitcoind -chain=qgtm` |
| RPC 포트(기본) | 29332 | 29443 | 29224 |
| 주소 접두어 | `qlab1…` | `qlabrt1…` | `qgtm1…` |
| 블록 간격 | 120초 | 120초 | 120초 |
| 채굴 보상을 쓸 수 있는 깊이 | 100블록 | 100블록 | 100블록 |
| 최대 발행량 | 1억 QGTM | 1만 QGTM(시험용) | 1억 QGTM |

- 빌드는 저장소 README 의 «Build» 와 `tools/build_release.sh` 를 따른다. 리눅스 묶음은 `launch/install.sh` 가 설치한다.
- 거래소 노드는 **`-txindex=1`** 로 켠다(입출금 추적). RPC 는 **같은 서버(127.0.0.1)에서만** 연다 —
  인증 쿠키가 암호화 없이 오가므로 SDK 는 다른 주소를 아예 거부한다.
- 발행량·남은 양·다음 블록 보상은 `getsupplyinfo` 하나로 본다(되돌림·재시작 뒤에도 맞는 것을 시험으로 확인).

## 2. 입금 받기

1. 회원마다 새 주소: `getnewaddress` (SDK `new_address()` / `newAddress()`).
2. 주기적으로 `listsinceblock <마지막으로 저장한 블록> <확인 수> false true` 를 부르고, 응답의 `lastblock` 을 저장한다.
   - `target_confirmations` 를 확인 수로 주면 노드가 그 깊이만큼 **되돌아가 다시 읽게** `lastblock` 을 돌려준다.
     그래서 되돌림으로 빠진 입금·다시 들어온 입금을 놓치지 않는다.
3. `category == "receive"` 이고 `confirmations ≥ 권장 확인 수` 인 것만 회원 잔액에 넣는다(아래 4절).
4. 이미 넣은 입금은 `txid:vout` 으로 한 번만 넣는다(같은 입금이 다시 읽히는 것은 정상이다).
5. 넣은 뒤에도 확인 수가 0 이하로 떨어지면(되돌림) 그 입금은 **없던 것**이다 — 5절 절차.

SDK 의 `confirmations(txid)` 는 세 가지를 구별한다: 정수 ≥1(블록에 들어감) · 0(대기열에 보임) · `None`/`null`(이 지갑이 아직 모름).
받는 지갑은 대기열 거래를 조금 늦게 알기 때문에, «모름» 을 0 으로 접지 않는다.

## 3. 출금 보내기

- 보내기 전에 반드시 `validateaddress` 로 **이 체인의** 주소인지 본다(SDK `send()` 는 스스로 한 번 더 보고, 틀리면 보내지 않는다).
  다른 체인(시험망↔본망, 비트코인) 주소는 무효로 나온다.
- 금액은 정수 사토시(1 QGTM = 100,000,000 sat)로 다룬다. 노드에는 소수 8자리 **문자열**로 보낸다 —
  1억 개 × 8자리는 2^53 을 넘어 부동소수(JavaScript `Number`)로는 사토시가 틀린다. Node SDK 는 `BigInt` 만 받는다.
- 수수료: `estimatesmartfee <블록 수>` 가 값을 주면 그것을, 아직 모르면(`errors` 만 옴) 정해 둔 고정 수수료율을 쓴다.
  SDK `fee_estimate()` 는 모르면 `None` 을 돌려준다(짐작해서 채우지 않는다). 송금마다 `fee_rate`(sat/vB)를 정할 수 있다.
- 최소 중계 수수료는 0.1 sat/vB(100 sat/kvB), 먼지 기준 수수료율 3 sat/vB 이다. 출력이 너무 작으면 노드가 전달하지 않는다.
- 양자 내성 서명이라 거래 크기가 비트코인보다 훨씬 크다(예: 예치 출력 하나를 쓰는 데 약 2,050 vB). 수수료는 언제나 `vsize` 로 계산한다.

### 3-1. 다중 서명·오프라인 서명의 지원 범위

- **양자 내성이 아닌 출력과 지출은 합의에서 거부된다**(`pq_test` «양자 내성이 아닌 출력은 메모리풀과 블록에서 모두 거부»).
  그래서 비트코인식 `wsh(multi(...))`·`sortedmulti` 같은 ECDSA 다중 서명은 **쓸 수 없다**.
- 다중 서명은 **`qescrow(구매자,판매자,중재자,환불,높이)` 하나**만 있다. 셋 중 둘이 서명해야 쓸 수 있고, 정한 높이가 지나면 환불 키 혼자 쓸 수 있다.
  시험 증거는 `wallet_test` 의 «셋 중 둘이 서명하는 거래 보관»이다. 세 쌍(구매자+판매자, 구매자+중재자, 판매자+중재자) 모두 서명 하나로는 미완성이고, 둘이면 완성된다.
  따로 서명한 PSBT 를 `combinepsbt` 로 합쳐도 같은 결과가 나온다. 서명을 변조하면 거부된다.
  - 콜드월렛 3개를 나눠 갖는 거래소 보관에는 중재자 자리에 세 번째 키를 넣으면 된다. 환불 높이는 아주 먼 값으로 둔다.
- **일반 m-of-n(예: 3-of-5)은 없다.** 필요하면 새 서술자(잎 조합 + 비상 잎)를 노드 패치로 추가해야 한다. 그것은 아직 하지 않았다.
- 오프라인 서명은 `tests/offline_sign_test.py` 에서 시험했다.
  1. 네트워크를 끈 노드(`-connect=0 -networkactive=0`)가 키를 가진 지갑을 갖는다.
  2. 감시 전용 지갑(`createwallet <이름> true true` + `importdescriptors`)이 PSBT 를 만든다.
  3. 오프라인 지갑이 서명한다.
  4. 온라인 쪽이 `finalizepsbt` 와 `sendrawtransaction` 으로 보낸다.
  - 감시 전용 지갑은 `getaddressinfo` 에서 `ismine=true` 로 나온다. 키가 있는지는 `getwalletinfo.private_keys_enabled` 로 본다.

## 4. 금액별 권장 확인 수

`python3 tools/attack_cost.py --confirm <망 해시파워 H/s>` 가 지금 망 크기로 표를 낸다.
계산: k블록 되돌림을 빌린 채굴력으로 사는 비용(시간 단가 하한)이 금액의 2배가 되는 가장 작은 k. 예 — 망 2.0 MH/s:

| 금액(USD) | 권장 확인 수 |
|---|---|
| 10 | 14 (약 0.5시간) |
| 100 | 131 (약 4.4시간) |
| 1,000 이상 | **확인 수로 못 지킨다** — 1회·하루 한도로 막는다 |

- 이 값은 **돈 주고 빌리는 공격의 하한**이다. 봇넷·훔친 계정은 비용이 0 에 가깝다. 그래서 작은 망에서는 확인 수보다 **한도**가 먼저다.
- 망 해시파워는 `getnetworkhashps` 로 보며, 크게 바뀌면 표도 바뀐다(아래 감시가 알린다).

## 5. 되돌림 감시와 긴급 연락

두 감시를 거래소 노드에 붙인다. 둘 다 노드를 못 읽으면 «이상 없음» 으로 접지 않고 3회째에 알린다.

| 감시 | 명령 | 알리는 것 |
|---|---|---|
| 되돌림 | `python3 -I tools/reorg_watch.py --rpc 127.0.0.1:<포트> --cookie <쿠키> --state <상태파일>` | 2블록↑ 되돌림 ⚠️, 6블록↑ 🔴, 지는 경쟁 가지 공개 |
| 망 상태 | `python3 -I tools/chain_watch.py --rpc … --cookie … --datadir … --state …` | 블록 정지, 간격, **채굴력 급변(최근/하루 3배↑·⅓↓)**, 연결 수, 시계, 디스크, **한 주소의 채굴 몫(40%↑ ⚠️, 50%↑ 🔴)** |

알림을 받으면:

1. **입금 반영을 멈춘다** — 확인 수가 채워져도 새 입금을 잔액에 넣지 않는다. 출금도 멈춘다.
2. **노드 2개로 확인** — 서로 다른 서버의 노드가 같은 끝 블록을 보는지, 되돌려진 블록에 우리 입금이 있었는지(`listsinceblock` 다시 읽기).
3. 되돌려진 입금이 이미 잔액에 들어갔으면 그 회원 계정을 **잠근다**(그 돈으로 출금하지 못하게).
4. 연락: 결함으로 보이면 `SECURITY.md` 의 비공개 신고로 알린다. 공지는 `docs/CHANNELS.md` 의 공식 채널에서만 나오며,
   **서명이 없는 «공지» 는 믿지 않는다.** 연동 거래소와의 직접 연락처는 연동 때 서로 주고받는다.
5. 망이 2시간 넘게 안정(되돌림 없음·채굴 몫 50% 아래)되면 확인 수를 한 단계 올린 채 다시 연다.

## 6. SDK

`sdk/python/qgtm.py`(표준 라이브러리만)와 `sdk/node/qgtm.mjs`(Node 22+, 의존성 없음). 같은 이름의 기능:

| 기능 | 파이썬 | Node |
|---|---|---|
| 새 주소 | `new_address()` | `newAddress()` |
| 주소 검사 | `is_valid_address(a)` | `isValidAddress(a)` |
| 송금 | `send(a, sat, fee_rate_sat_vb=None)` | `send(a, satBigInt, { feeRateSatVb })` |
| 수수료 추정 | `fee_estimate(blocks)` → 정수 또는 `None` | `feeEstimate(blocks)` → 정수 또는 `null` |
| 잔액 | `balance_sat(min_conf)` → 정수 | `balanceSat(minConf)` → BigInt |
| 확인 수 | `confirmations(txid)` | `confirmations(txid)` |
| 입금 목록 | `deposits(min_conf, since_block)` → `(목록, lastblock)` | `deposits({ minConf, sinceBlock })` → `{ deposits, lastBlock }` |

시험: `tests/run.sh sdk_test.py`.
