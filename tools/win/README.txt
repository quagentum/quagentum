Quagentum (QGTM) — Windows 채굴 시험판
=====================================

이 묶음은 «내 PC 에서 채굴이 되는지» 를 확인하고, 공개 시험망에서 캐 보는 시험판입니다.
설치가 필요 없습니다(Node·Python 이 묶음 안에 들어 있습니다). 관리자 권한도 쓰지 않습니다.

■ 실행
  1. zip 을 원하는 폴더에 풉니다(예: 문서\quagentum).
  2. mine-test.cmd 를 더블클릭합니다.
     - «Windows의 PC 보호» 화면이 뜨면: 서명되지 않은 시험판이라서입니다.
       «추가 정보» → «실행» 을 누르면 됩니다.
  3. 30초마다 한 줄씩 상태가 나옵니다.
       height 12 · peers 2 · mining 480 H/s · blocks found 3 · coins 0 ready, 0.0024 maturing
     - blocks found : 이 PC 가 찾은 블록 수
     - maturing     : 받은 보상(100블록이 더 쌓이면 ready 로 바뀝니다)
     - 보상은 한 일에 비례합니다: 처음에는 7,200만 해시에 1개라, 초당 480해시면 하루 약 0.6개입니다

■ 공개 시험망에서 캐기 (mine-public.cmd)
  mine-test.cmd 는 이 PC 안의 시험 체인이고, mine-public.cmd 는 인터넷의 공개 시험망(qgtmtest)에 붙습니다.
  상대는 DNS 시드(seed1·seed2.quagentum.com)로 스스로 찾습니다. 이 PC 의 노드는 127.0.0.1 에서만 받습니다 —
  나가는 연결로만 망에 붙고, 밖에서 이 PC 로 들어오지는 않습니다.
  공개 시험망 코인도 값어치가 없습니다. 옵션은 --cpu · --minutes 가 같습니다(--reset 은 없습니다).
  처음 켜면 «peers 0» 으로 잠시 기다린 뒤 상대를 찾으면 캐기 시작합니다.
  자료 위치: %LOCALAPPDATA%\Quagentum\public-test   (시험망 지갑·시험용 주인 열쇠 — 지우면 그 코인도 사라집니다)

■ 멈추기
  창에서 Ctrl+C 를 누릅니다(채굴기 → 지갑 → 노드 순서로 정리하고 끝납니다).
  정리가 끝나면 stopped. 줄이 나옵니다. 창을 바로 닫으면 Windows 가 약 10초만 기다려 주므로 Ctrl+C 를 권합니다.
  어느 쪽이든 다음 실행 때 이어서 캡니다.

■ 옵션
  mine-test.cmd --cpu 30     CPU 사용 상한(%) — 기본 50
  mine-test.cmd --reset      시험 체인을 지우고 처음부터(돌고 있는 동안에는 거부합니다 — 먼저 Ctrl+C)
  mine-test.cmd --minutes 30 30분 뒤 스스로 멈춥니다

■ 이전 시험판을 쓰셨다면
  보상 규칙이 바뀌어 이전 시험 체인은 이어서 캘 수 없습니다. 안내가 나오면 명령 프롬프트에서
  mine-test.cmd --reset 을 한 번 실행합니다(값어치 없는 시험 코인만 지워집니다).

■ 이 시험이 하는 일 / 하지 않는 일
  - 이 PC 안에서만 도는 시험 체인을 만듭니다. 노드 두 개가 127.0.0.1 에만 묶여
    밖으로 연결하지도, 밖에서 들어오지도 않습니다. 인터넷 연결이 없어도 됩니다.
  - 실제 에이전트 묶음과 같은 경로로 캡니다: 주인 서명 허가서 → 지갑 → 채굴기.
  - 여기서 캔 코인은 이 PC 의 시험 체인에만 있습니다. 값어치가 없고, 서버의 시험망과도 별개입니다.
  - 채굴기는 다음 때 스스로 쉽니다: 배터리로 작동 중(전원 상태를 알 수 없을 때도) ·
    다른 프로그램이 CPU 를 많이 쓸 때 · 여유 메모리나 디스크(8GB)가 부족할 때.
    가상 머신·클라우드 서버에서는 시작하지 않습니다.
  - Windows 에서는 CPU 온도를 읽지 않습니다(일반 권한으로 읽을 수 있는 표준 방법이 없습니다).

■ 백신 프로그램
  채굴 코드(RandomX)가 들어 있어 Windows 보안(Defender)이 «원치 않는 앱(CoinMiner)» 으로
  격리할 수 있습니다. 그렇다면 이 폴더만 예외로 둘지 직접 판단해 주세요.

■ 자료 위치
  %LOCALAPPDATA%\Quagentum\minetest   (지워도 됩니다 — 시험 체인과 시험용 열쇠만 있습니다)
  처음 실행할 때 이 폴더 권한을 «나·SYSTEM·Administrators» 로만 바꿉니다(다른 Windows 사용자는 못 봅니다).
  확인: 명령 프롬프트에서  icacls "%LOCALAPPDATA%\Quagentum\minetest"

■ 묶음 확인
  같은 이름의 .sha256 파일과 비교합니다(PowerShell):
    Get-FileHash .\quagentum-...-windows-x86_64.zip -Algorithm SHA256
  묶음 안 파일 목록과 검증값은 MANIFEST.sha256 에 있습니다.
