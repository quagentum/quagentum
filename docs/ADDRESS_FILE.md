# 받을 주소 옮기기

주소는 손으로 베끼지 않고, 화면 출력을 거르지도 않는다. **파일로만** 옮긴다. 한 글자만 틀려도 다른 주소가 되기 때문이다(검사 문자 덕에 대개 거부되지만 그 전에 시간을 잃는다).

1. 지갑이 있는 컴퓨터: `python3 tools/addr_file.py make --chain <망> --rpcport <포트> --cookie <.cookie> --wallet <지갑> card.txt`
   - 지갑에서 새 주소를 받아 이 지갑의 주소인지 확인한 뒤 카드에 쓴다. 화면에는 지문만 나온다.
2. `card.txt` 파일을 채굴기 컴퓨터로 복사한다(USB·scp 등 파일 그대로).
3. 채굴기 컴퓨터: `python3 tools/addr_file.py install --chain <망> card.txt payout.txt`
   - 검사 → 원자적 쓰기 → 다시 읽기. 채굴기는 `--address-file payout.txt` 로 쓴다(돌고 있는 중에 바꿔도 다음 블록부터 적용).
4. 1·3 에서 나온 **지문이 같은지** 눈으로 맞춘다.

거부하는 것: 한 글자라도 바뀐 주소(bech32m 체크섬), 다른 망 주소, 양자내성(v2·32바이트) 아닌 주소, 대문자, sha256 불일치, 공백·BOM·잘린 파일·줄 순서·추가 줄. CRLF 줄 끝(Windows)은 허용.
주소 전체는 화면에 찍지 않는다 — 출력을 베끼거나 grep·tee 로 걸러 옮길 길 자체가 없다.

시험: `tests/run.sh addr_file_test.py` (한 글자 변조 전수 177건 거부 포함)
