# Quagentum 네트워크 4개

네 망은 **규칙 클래스 하나**(`CQuagentumParams`, `node/src/kernel/chainparams.cpp`)를 같이 쓴다.
서로 다른 것은 이름·식별값·첫 블록·기금 주소·시드뿐이다. labreg 만 일부러 난이도·주기를 줄였다.

| 망 | 용도 | 메시지 시작 | P2P | RPC | bech32 | base58 (P2PKH·P2SH·WIF) | 확장키 4번째 바이트 |
|---|---|---|---|---|---|---|---|
| `qgtm` | 메인넷 | `d1 9a e6 f3` | 29225 | 29224 | `qgtm` | 58·60·186 | 0x21 |
| `qgtmtest` | 공개 시험망 | `d2 9a e6 f3` | 29245 | 29244 | `tqgtm` | 119·121·247 | 0x31 |
| `lab` | 비공개 시험망(지금까지 쓰던 것) | `db a3 c1 e9` | 29335 | 29332 | `qlab` | 26·28·154 | 0x01 |
| `labreg` | 로컬 회귀 시험(시계 조작 가능) | `dc a3 c1 e9` | 29446 | 29443 | `qlabrt` | 90·92·218 | 0x11 |

- 메시지 시작 바이트는 4바이트 모두 0x80 이상(ASCII 가 아님) — Bitcoin 과 같은 원칙.
- 충돌 검사: 코인 19종의 공식 chainparams·SLIP-0173 접두사 470개(표의 모든 줄)·SLIP-0044 번호 1505개·수기 포트 21줄과 대조했다(일부러 겹치게 한 값이 실제로 떨어지는 것도 확인).
  대조 자료는 각 프로젝트의 원본(라이선스가 저마다 다름)이라 이 저장소에 넣지 않았다 — 위 표의 값은 그 원본들과 직접 비교할 수 있다.
- BIP44 코인 번호 후보 **1222**(SLIP-0044 미사용 확인). **등록(외부 게시)은 아직 하지 않았다.**

## 출시 값

`qgtm`·`qgtmtest` 의 첫 블록·기금 주소 48개·시드는 `node/src/kernel/qgtm_launch.inc` 에 있고,
이 파일은 **`tools/launch_freeze.py` 만 만든다**(정본 `launch/qgtm-launch.json`).

- 확정 전(`final=false`)에는 자리값이 들어가고, 노드는 그 망으로 **시작을 거부한다**.
  로컬 시험만 `-allowprelaunch`(DEBUG 전용 옵션)로 켤 수 있다.
- 메인넷은 공개 문자열에서 만든 기금 키를 받지 않는다(`--roots` 파일 = 관리자 키의 공개 루트만).
- 확정 절차: `launch_freeze.py freeze main --anchor-height <H> --anchor-header <H 블록 헤더 80바이트 hex — 해시·시각은 도구가 계산, 작업증명·최근 6시간 검증> --bits <시작난이도> --hps <측정 속도> --roots <파일> --dns-seed seed1.quagentum.com …`
- 출시 묶음 서명 전: `launch_freeze.py check --online` — 확정된 첫 블록 문구의 높이 H 가 공개 탐색기 2곳(mempool.space·blockstream.info)에서도 그 헤더의 블록인지 다시 확인한다(헤더에는 높이가 없어 오프라인 검사로는 못 본다).
  → 첫 블록 작업증명·해시·루트 48개 검사 → `.inc` 생성 → 빌드 → 시험(`tests/run.sh <시험>`, `tests/` 의 시험 전부).
- 시작 난이도·출시 시각의 의미 → 실노드 시험 `tests/launch_schedule_test.py`(늦은 시작·낮은 시작 난이도 회복, 24시간 넘게 묵은 첫 블록은 시작 불가),
  단위 시험 `qgtm_tests/asert_launch_difficulty`(`node/src/test/qgtm_tests.cpp`)(제때 시작=그대로, 1시간 늦음=1.41배 쉬움, 4일 묵음=가장 쉬운 난이도로 추락).

## Bitcoin 이 높이로 켠 규칙

네 망 모두 같다 — 첫 블록부터 켜져 있고 바꿀 방법이 없다(`CheckQuagentumConsensus` 가 다르면 시작을 거부).

| 규칙 | 높이 |
|---|---|
| BIP34 (코인베이스에 높이) | 1 |
| BIP65 (CHECKLOCKTIMEVERIFY) | 1 |
| BIP66 (엄격한 DER) | 1 |
| CSV (BIP68·112·113) | 1 |
| SegWit | 0 |
| Taproot | 항상 켜짐 |
| testdummy | 절대 안 켜짐 |

시험: 단위 `qgtm_tests/same_rules_on_every_network`(`node/src/test/qgtm_tests.cpp`), 실제 노드 `tests/launch_test.py`(`getdeploymentinfo` 4개 망).

## 출시 전 노드

- 출시 시각 전에 켜도 되고, 다시 켜도 된다(비정상 종료 뒤 포함).
- 출시 전에는 블록 틀을 주지 않는다(`-10 The chain has not started …`), 블록을 만들지도 받지도 않는다.
  블록 1 은 첫 블록(=출시 시각)보다 늦어야 하고, 어떤 블록도 «지금 + 600초» 를 넘을 수 없기 때문이다.
- 출시 시각 600초 전부터 블록 1 을 받는다. 채굴기(`miner/agent_miner.py`)는 출시 시각까지 기다린다.

## 시작 검사

`CheckQuagentumConsensus()` 하나를 네 망이 같이 쓴다. 망을 만들 때 한 번, 노드 초기화 때 한 번 더 부른다.
양자 내성·RandomX·최소 난이도 금지·발행 상한·기금 몫(주기·주소 수·중복·P2MR 형식·합 < 100%)·ASERT·RandomX 키 주기·위 규칙 높이를 본다.
단위 시험 `qgtm_tests/check_rejects_bad_values`(`node/src/test/qgtm_tests.cpp`)(값 29종을 하나씩 망가뜨려 전부 거부).

단위 시험 실행: `tools/build.sh test_bitcoin` 뒤 `tests/unit.sh`(원본 단위 시험 전체와 `qgtm_tests` 를 격리 컨테이너에서 돌린다).
