# electrs(Electrum 서버) 연동

지갑·탐색기·거래소가 주소별 잔액·이력을 빨리 묻는 표준 길은 Electrum 프로토콜이다. 우리 노드에 **공식 electrs 를 고치지 않고** 붙였다.

## 출처
- 저장소 `github.com/romanz/electrs` 태그 **v0.12.1**(커밋 `d0aa1c30`, 2026-12-22 GitHub 서명 «valid» 확인) → `upstream/electrs`
- 의존성 `cargo fetch --locked`(Cargo.lock 체크섬 고정) → `electrs-cargo/`(398M, `.gitignore` 에 있어 커밋되지 않는다)
- 결과 바이너리 `electrs-bin/electrs` 와 `electrs-bin/electrs.sha256`

## 빌드(받기만 인터넷, 빌드는 인터넷 없이)
```bash
git clone --branch v0.12.1 https://github.com/romanz/electrs upstream/electrs   # 받은 뒤 커밋이 d0aa1c30 으로 시작하는지 확인
git -C upstream/electrs rev-parse HEAD
docker build -t quagentum-electrs:1 -f docker/Dockerfile.electrs docker          # trixie + rocksdb 9.10 + cargo 1.85 (한 번)
mkdir -p electrs-cargo electrs-bin && chown 10777:10777 electrs-cargo            # 의존성 받기 — 이 단계만 인터넷을 쓴다
docker run --rm --user 10777:10777 -v $PWD/upstream/electrs:/src:ro -v $PWD/electrs-cargo:/cargo -w /src quagentum-electrs:1 cargo fetch --locked
mkdir -p electrs-target && chown 10777:10777 electrs-target
docker run --rm --network none --cpus 2 --memory 2g --user 10777:10777 -e CARGO_TARGET_DIR=/target -e ROCKSDB_LIB_DIR=/usr/lib/x86_64-linux-gnu \
  -v $PWD/upstream/electrs:/src:ro -v $PWD/electrs-cargo:/cargo -v $PWD/electrs-target:/target -w /src quagentum-electrs:1 \
  cargo build --locked --offline --release -j2                                  # 2코어에서 약 7분
install -m 755 electrs-target/release/electrs electrs-bin/electrs               # 그 뒤 electrs-target 은 지운다(327M)
```

## 시험 — `tests/electrs.sh`(10/10, 2026-12-22)
노드(labreg, `-rest=1`)·electrs·시험이 인터넷 없는 컨테이너 하나(`docker/Dockerfile.electrs-run`)에서 돈다. 기준은 늘 **노드의 값**이다.

| 확인 | 결과 |
|---|---|
| 헤더 높이·최신 헤더 원문 = 노드 | 일치(높이 108) |
| 주소 잔액 `get_balance` = 노드 `scantxoutset` 합 (3개 주소) | 일치 |
| 미사용 출력 `listunspent` — txid·번호·금액·높이 | 일치 |
| 이력 `get_history` — 받은 2건·쓴 1건, 높이까지 | 일치 |
| 거래 원문 `transaction.get` (양자 내성 서명 증인 3,867 바이트 포함) | 일치 |
| 머클 증명 → 블록 머클 루트 다시 계산 | 일치 |
| 헤더 `block.header`·`block.headers` | 일치 |
| 대기열: 미확인 → 블록 포함 시 확인 잔액, 구독 알림 | 동작 |
| `relayfee` = 노드 | 일치 |
| `transaction.broadcast` → 노드 대기열 | 동작 |

## 그대로 붙는 이유
electrs 0.12 는 P2P 를 쓰지 않는다 — 노드의 RPC(`getblockchaininfo`·`getblock` 등)와 REST(`/rest/headers`·`/rest/block`·`/rest/blockpart`·`/rest/spenttxouts`·`/rest/blockhashbyheight`)만 쓴다.
그래서 네트워크 매직이 달라도 상관없고, 제네시스 상수·작업증명 검사도 하지 않는다(색인 DB 의 제네시스와 노드의 제네시스가 같은지만 본다).
주소는 스크립트 해시(`sha256(scriptPubKey)` 뒤집음)로 다루므로 양자 내성 출력 형식도 그대로 색인된다. `--network regtest` 는 기본 포트·DB 폴더 이름에만 쓰인다.

## 안 되는 것·주의 (원인과 함께)
1. **첫 색인 전 요청이 오면 electrs 가 죽는다**(업스트림 결함). `server.rs` 는 요청 대기열이 비었을 때만 색인하므로, 시작 직후 들어온 요청을 빈 헤더로 처리하다
   `electrum.rs:236 tip_height().unwrap()` 에서 패닉한다(2026-12-22 재현). → 운영 절차: **`--sync-once` 로 먼저 색인을 끝낸 뒤** 같은 DB 로 서버를 띄운다.
   시험은 로그의 «노드 높이까지 색인» 을 본 뒤에만 접속한다.
2. **`blockchain.scripthash.get_mempool` 미구현**(`method not found`). 대기열 거래는 `get_history` 의 높이 0/-1 로 본다.
3. **Electrum 데스크톱 지갑 등 기존 클라이언트는 조회만 된다.** 서명은 양자 내성 서명이라 우리 SDK·지갑이 해야 한다 — electrs 는 원문을 그대로 중계할 뿐이다.
4. **실행 라이브러리의 실행 가능한 스택**: 시험 중 `lib/libwork.so` 가 `GNU_STACK RWE` 라 glibc 2.41 이 불러오기를 거부했다.
   `tools/build_lib.sh` 에 `-Wl,-z,noexecstack` 와 «RW 가 아니면 빌드 실패» 검사를 넣었다(배포 묶음 `build_release.sh` 도 같은 검사). 다시 만든 라이브러리로 pool 시험 16/16(해시 재계산 대조) 통과.
