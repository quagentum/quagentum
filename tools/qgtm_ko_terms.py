"""한국어 번역(bitcoin_ko.ts)의 이름·단위·URI 를 Quagentum 것으로 바꾼다 — tools/translate.sh 가 lupdate 뒤에 부른다.

<translation> 안의 글만 바꾼다(<source> 는 소스 코드가 정본이라 lupdate 가 맞춘다). 바꾼 줄은 전부 출력한다.
다 바꾼 뒤에도 비트코인 이름이 남아 있으면 종료 코드 1 — 규칙에 없는 새 표현이 들어온 것이니 규칙을 더한다.
사용: python3 -I tools/qgtm_ko_terms.py <bitcoin_ko.ts>
"""
import os
import re
import sys
import xml.etree.ElementTree as ET

# 순서가 중요하다: 긴 표현을 먼저 바꾼다.
RULES = [
    (r'비트코인 코어 소프트웨어', '이 소프트웨어'),   # 영어 원문이 «this software»
    # 받침 없는 «코어» 뒤 조사를 받침 있는 «콰젠텀» 에 맞춘다
    (r'비트코인 코어를', '콰젠텀을'), (r'비트코인 코어가', '콰젠텀이'), (r'비트코인 코어는', '콰젠텀은'),
    (r'비트코인 코어와', '콰젠텀과'), (r'비트코인 코어로', '콰젠텀으로'),
    (r'비트코인 코어', '콰젠텀'),
    (r'모든 비트코인들을', '모든 코인을'),
    (r'비트코인들', '코인'),
    (r'비트코인', '콰젠텀'),
    (r'\bBitcoin(?! Core)\b', 'Quagentum'),   # «Bitcoin Core» 는 출처 표기(라이선스)라 그대로
    (r"'bitcoin://", "'qgtm://"),
    (r'bitcoin을 생성합니다: URIs', 'qgtm: URI 를 생성합니다'),
    (r'bitcoin 열기: URI', 'qgtm: URI 열기'),
    (r'\bbitcoin:', 'qgtm:'),
    (r'\bBIP21\b', 'qgtm: URI'),
    (r'(?<![A-Za-z])([mµu]?)BTC(?![A-Za-z])', r'\1QGTM'),
]
# 바꾼 뒤 남으면 안 되는 것. 실행 파일 이름(bitcoin-qt·bitcoind)·설정 파일 이름(bitcoin.conf)은 그대로 둔다.
FORBIDDEN = re.compile(r'비트코인|(?i:\bbitcoins?\b)(?![-.]?(?:qt|d\b|conf|cli)| Core)|\bBIP21\b|(?<![A-Za-z])[mµu]?BTC(?![A-Za-z])')

TR = re.compile(r'(<translation[^>]*>)(.*?)(</translation>)', re.S)


def fix(text):
    for pat, rep in RULES:
        text = re.sub(pat, rep, text)
    return text


def main(path):
    src = open(path, encoding='utf-8').read()
    changed = 0

    def sub(m):
        nonlocal changed
        new = fix(m.group(2))
        if new != m.group(2):
            changed += 1
            print(f'- {m.group(2)}\n+ {new}')
        return m.group(1) + new + m.group(3)

    out = TR.sub(sub, src)
    left = [t.group(2) for t in TR.finditer(out) if FORBIDDEN.search(t.group(2))]
    print(f'바꾼 번역 {changed}건, 남은 비트코인 이름 {len(left)}건', file=sys.stderr)
    for t in left:
        print('남음:', t, file=sys.stderr)
    if left:      # 규칙이 모자라면 파일을 건드리지 않는다(반쯤 바뀐 번역을 남기지 않는다)
        return 1
    ET.fromstring(out.encode('utf-8'))   # 치환이 XML 을 깨면 여기서 멈춘다(쓰기 전)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(out)
    os.replace(tmp, path)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
