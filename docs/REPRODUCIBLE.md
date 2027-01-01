# 재현 가능한 빌드

배포 묶음이 공개된 소스에서 나왔는지 **누구나 직접 확인**할 수 있게 한다. 같은 소스를 같은 도구로 빌드하면
바이트 하나까지 같은 파일이 나온다 — 그러니 다시 빌드해 해시를 비교하면 된다. 릴리스 서명은 «누가 냈나»를,
재현은 «무엇에서 나왔나»를 보증한다. 둘은 서로를 대신하지 않는다.

## 무엇을 고정했나

| 입력 | 고정 방법 | 확인 |
|---|---|---|
| 베이스 OS | `docker/Dockerfile.release` 의 `FROM ubuntu@sha256:…` (이름표가 아니라 digest) | docker 가 digest 로 받는다 |
| 컴파일러·라이브러리 | snapshot.ubuntu.com 의 고정 시각 저장소. 진위는 apt 저장소 서명 | 패키지 목록 = `docker/release-toolchain.lock` 이 아니면 `build_release.sh` 가 빌드 거부 |
| 소스 | 저장소 커밋 + 노드 소스 커밋 | `.buildinfo` 에 둘 다 기록 |
| 빌드 경로 | 컨테이너 안 `/src`·`/build` 고정 | 호스트 폴더 이름과 무관 |
| 네트워크 | 컴파일은 `--network none` | — |
| patchelf·strip·tar·gzip | 빌드 이미지 안의 것 | 만드는 컴퓨터의 도구 판과 무관 |
| 묶음 속 시각·순서·소유자·권한 | 시각 = 소스 커밋 시각(`SOURCE_DATE_EPOCH`), 이름순, 0:0, `go-w` | — |
| Node 런타임 | 판 고정 + 공식 SHASUMS256 대조 | `.buildinfo` 에 해시 |

### 윈도 판(R-8)에서 더 고정한 것

| 입력 | 고정 방법 |
|---|---|
| 교차 컴파일 이미지 | `docker/Dockerfile.win` — digest + snapshot, 잠금 `docker/win-toolchain.lock`(다르면 `build_win.sh` 거부) |
| 실행 파일(PE) 머리의 시각 | mingw `ld`·`strip` 이 기본으로 «지금»을 적는다(같은 소스도 빌드 시각마다 해시가 달라진다). 둘 다 `SOURCE_DATE_EPOCH` 를 따르므로 **노드 소스 커밋 시각**으로 고정 |
| depends(정적 라이브러리) | 비트코인 코어가 고정한 원본 해시로 검사, 확인 때는 매번 처음부터 |
| zip | `tools/zip_det.py` 를 이미지 안 python3(zlib)로 — 이름순·시각=저장소 커밋 시각·권한 0644 |
| Node·Python 런타임 | 판 고정 + 공식 해시 대조, `.buildinfo` 에 기록 |

### 맥 판(P-5)에서 더 고정한 것

| 입력 | 고정 방법 |
|---|---|
| 교차 컴파일 이미지 | `docker/Dockerfile.mac` — clang·lld·llvm 18, digest + snapshot, 잠금 `docker/mac-toolchain.lock`(다르면 `build_mac.sh` 거부) |
| Apple SDK | Xcode 26.1.1(17B100) 에서 비트코인 코어 방식(`contrib/macdeploy`)으로 뽑은 SDK. **저장소·묶음·이미지에 들어 있지 않다(재배포 금지)** — 각자 Apple 에서 Xcode 를 받아 뽑고, 그 tar 의 sha256 을 `.buildinfo` 의 `apple_sdk` 줄과 대조한다. 빌드는 붙인 폴더의 **내용 지문**(`tools/mac/sdk_digest.py`, 이름순 경로·내용 해시)을 기대값과 대조하고 다르면 멈추며, 잰 값을 `apple_sdk_content_digest` 로 남긴다 위치는 `MAC_SDK_PATH` 또는 추적하지 않는 `.mac-sdk` 파일 |
| 최소 macOS | 14.0 (`LC_BUILD_VERSION minos`) — `build_mac.sh` 가 파일마다 확인 |
| 서명 | 애플 실리콘은 서명 없는 실행 파일을 죽인다 → arm64 는 링커가 ad-hoc 서명(내용 해시만, 개인 키 없음 — 재현에 영향 없음). Developer ID 서명·공증은 하지 않았다 |
| 바깥 라이브러리 | macOS 기본(`libSystem`·`libc++`)만 허용, `libwork.so` 의 이름은 `@rpath/libwork.so`(빌드 경로가 박히지 않게) |
| 묶음 단계의 재확인 | `release_mac.sh` 는 빌드 단계를 믿지 않고 이미지 잠금·바이너리 검사(`tools/mac/verify_macho.sh`)·SDK 지문을 다시 본다 |
| 묶음 | tar.gz — 리눅스와 같은 방식(이름순·소유자 0·시각=저장소 커밋 시각), 이미지 안 tar·gzip |

## 확인하는 법

```bash
# 우리 쪽: 처음부터(이미지 캐시 없이, 컴파일 캐시 없이) 두 번 빌드해 비교
tools/repro_check.sh twice            # 리눅스
tools/repro_check.sh twice windows    # 윈도(depends 까지 처음부터)
tools/repro_check.sh twice macos-arm64     # 맥(애플 실리콘) — Apple SDK 필요
tools/repro_check.sh twice macos-x86_64    # 맥(인텔)

# 바깥 사람: 공개된 기록(.buildinfo)의 커밋으로 맞춘 뒤 한 번 빌드해 비교
git checkout <repo_commit>   # 노드 소스도 node_source_commit 으로
tools/repro_check.sh against quagentum-<ver>-linux-x86_64.buildinfo     # 윈도는 …-windows-x86_64.buildinfo (기록의 target 줄로 고른다)
```

다르면 exit 1 과 함께 다른 파일을 적는다. 해시가 다르면 **비교 대상에서 빼서 맞추지 않는다** —
원인(경로·시각·도구 판)을 찾아 빌드에서 없앤다.

## 이미지를 바꿀 때(보안 갱신 등)

1. `Dockerfile.release`(윈도는 `Dockerfile.win`) 의 `SNAPSHOT`(또는 digest)을 바꾼다.
2. `docker build -t quagentum-release:2 -f docker/Dockerfile.release docker`
3. 새 패키지 목록으로 `release-toolchain.lock`(윈도는 `win-toolchain.lock`) 을 갱신하고 **차이를 커밋 메시지에 적는다**(무엇이 바뀌었는지가 기록이다).
4. `tools/repro_check.sh twice` 통과.

## 범위와 한계

- 대상: 리눅스 x86_64 바이너리 4개(`bitcoind`·`bitcoin-cli`·`quagentum-pq`·`libwork.so`)와 리눅스 묶음, 윈도 x86_64 바이너리 4개(`*.exe`·`work.dll`)와 윈도 zip, 맥 arm64·x86_64 바이너리 4개씩과 맥 tar.gz.
- 맥 묶음은 지금 **노드 프로그램만** 든다(에이전트·채굴기는 맥 이식 전). 실제 맥에서 실행해 본 확인은 아직 없다 — 교차 빌드와 Mach-O 머리(대상 CPU·minos·라이브러리·서명) 검사까지다.
- 같은 서버·같은 docker 에서 두 번 빌드한 결과다. 다른 CPU·다른 커널에서의 재현은 외부 재현 때 확인한다.
- 스냅샷 저장소(snapshot.ubuntu.com)가 사라지면 이미지를 새로 만들 수 없다 — 그때는 보관한 이미지
  (`docker save`)로 확인하고, 잠금 파일 대조는 그대로 한다.

## 확인 기록

출시 판의 바이너리·묶음 해시는 출시 때 이 절과 각 묶음의 `.buildinfo`(`input_sha256`·`bundle_sha256`)에 적는다.
위 «확인하는 법»의 `against` 로 그 기록과 같은 바이트가 나오는지 누구나 확인할 수 있다.
