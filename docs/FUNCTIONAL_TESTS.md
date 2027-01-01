# 원본(비트코인 코어 v31.3) 기능 시험 결과 (2026-12-27)

- 노드 소스: 패치 0001~0035 적용(그 뒤 패치 0036~0041 은 GUI 번역 묶음·문서·저작권 주석·노드 폴더의 GitHub 템플릿 삭제만 바꾼다. C++ 쪽 변경은 GUI 번역 목록과 저작권 주석 한 줄뿐이고, 이 시험의 빌드는 GUI 를 만들지 않으므로 결과에 영향이 없다).
- 실행: 격리 컨테이너 `--network none` · `test_runner.py --jobs 2` · 재현: `tests/functional.sh` (전체) · `tests/functional.sh adapted`
  (문구·상한만 맞춘 9개 사본, 바꾼 줄 `tests/functional/qgtm-adapt.diff`)
- 원본 기능 시험은 비트코인 regtest 위에서 돈다. 우리 노드는 체인을 고르지 않으면 실행을 거부하므로(비트코인 망 합류 방지)
  시험 전용 허용 옵션 `-allowupstreamchains` 를 붙이는 래퍼(`tests/functional/bitcoind-wrap`)로만 띄웠다. 배포 바이너리 동작은 그대로다.
- 실행 기록은 `tests/functional.sh` 가 실행한 날짜 이름으로 `results/functional/` 에 남긴다(저장소에는 넣지 않는다 — 같은 명령으로 다시 만들 수 있다).

## 결과 — 286개: 통과 258 · 건너뜀 18 · 실패 10 → 결함 0

실패 10개 중 9개는 이름·단위·총량을 바꾼 데서 오는 **의도된 차이**이고, 그 9개는 문구·상한만 맞춘 사본(`tests/functional.sh adapted`)에서 모두 통과했다.
나머지 1개(`tool_bitcoin.py`)는 그 실행 파일을 만들지 않는 빌드 구성 때문이다.

### 실패 10개 (전부 의도된 차이 또는 빌드 구성)
| 시험 | 원인 | 분류 | 확인 방법 |
|---|---|---|---|
| rpc_psbt.py | ① 오류 문구의 단위 `BTC/kvB` → `QGTM/kvB` ② 시험이 «잘못된 금액» 으로 쓰는 2,200만 개가 우리 상한(1억 개) 안이라 정상 금액 | 의도(단위 이름·총량 1억) | 사본에서 단위 문구와 그 금액만 «1억 개+1사토시» 로 바꾸자 통과 |
| wallet_fundrawtransaction.py | 오류 문구의 단위 `BTC/kvB` → `QGTM/kvB` | 의도(단위 이름) | 문구만 바꾼 사본 통과 |
| interface_bitcoin_cli.py | `-getinfo` 항목 이름의 단위 `BTC/kvB` → `QGTM/kvB` | 의도(단위 이름) | 문구만 바꾼 사본 통과 |
| feature_config_args.py | 기본 데이터 폴더 `~/.bitcoin` → `~/.quagentum` | 의도(폴더 이름) | 시험 도구의 기본 폴더 이름만 바꾼 사본 통과 |
| mempool_accept.py · wallet_listreceivedby.py · rpc_rawtransaction.py · wallet_send.py · rpc_invalid_address_message.py | RPC 오류·도움말 문구의 이름 «Bitcoin address»·«1BTC/kvB» → Quagentum·QGTM (패치 0035) | 의도(이름) | 문구만 바꾼 사본 통과 |
| tool_bitcoin.py | `bitcoin` 묶음 실행 파일을 만들지 않음(`BUILD_BITCOIN_BIN=OFF`) | 빌드 구성 | 배포 묶음에도 없는 파일 |

사본에서 바꾼 것은 14줄뿐이다(`renamed-only.diff`): 단위 문구 4곳 · 기본 폴더 이름 1곳 · PSBT 금액 2개.

### 건너뜀 18개 (빌드에 없는 기능·환경 조건 — 원본도 같은 조건에서 건너뛴다)
| 이유 | 시험 |
|---|---|
| USDT 추적점 미빌드 | interface_usdt_{coinselection,net,mempool,utxocache,validation} (5) |
| 이전 릴리스 바이너리 없음(비교 대상이 비트코인 옛 버전) | wallet_backwards_compatibility · mempool_compatibility · feature_unsupported_utxo_db · feature_coinstatsindex_compatibility · wallet_migration (5) |
| IPC 미빌드(`ENABLE_IPC=OFF`) | interface_ipc · interface_ipc_mining (2) |
| ZMQ 미빌드 | interface_zmq (1) |
| bench·chainstate 도구 미빌드 | tool_bench_sanity_check · tool_bitcoin_chainstate (2) |
| 외부 주소 필요(격리 망) | rpc_bind --nonloopback · feature_bind_port_externalip · feature_bind_port_discover (3) |

## 한계 (그대로 적는다)
- 이 시험은 **비트코인 regtest 규칙**을 검사한다. 우리 체인(RandomX·ASERT·양자 내성 주소·제안자 몫)은 다루지 않는다 —
  그것은 `tests/run.sh <시험>` 으로 도는 우리 시험(`itest.py`·`reorg_test.py`·`longsync.py` 등)과 헤더 동기화·시간 조작 공격·채굴력 급변 시험이 맡는다.
- USDT·IPC·ZMQ·이전 릴리스 비교는 빌드·배포에 넣지 않아 시험하지 않았다. 넣게 되면 그때 다시 돌린다.
