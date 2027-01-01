#!/usr/bin/env python3
"""시험망 제안자 몫 주소 48개. 공개 문자열에서 만들므로 누구나 쓸 수 있다. 실제 망에 쓰지 말 것.
founding.py > src/src/kernel/lab_founding_roots.inc"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from pq import Address
founding = lambda i: Address(b'quagentum quantum founding, worthless %d' % i)
if __name__ == '__main__':
    print('// Made by tools/founding.py. Do not edit.\nstatic const std::vector<uint256> LAB_FOUNDING_ROOTS{')
    for i in range(48):
        print(f'    uint256{{std::array<unsigned char, 32>{{{", ".join("0x%02x" % b for b in founding(i).root)}}}}},')
    print('};')
