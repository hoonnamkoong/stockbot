# -*- coding: utf-8 -*-
"""파이썬 `_opt_int`가 공유 픽스처의 표와 일치하는가.

쌍이 되는 TS 쪽은 `src/lib/kis-api.test.ts`가 **같은 파일**을 읽는다. 표를 공유하는
이유는 픽스처 자신(`tests/fixtures/opt_int_parity.json`)의 `_why`에 적혀 있다 —
각 언어 테스트가 입력을 따로 적으면 **적은 사람이 고른 입력만** 검사된다. 2026-12-03
대조에서 그 사각이 실제로 드러났다: TS가 `' '`를 0으로, `[]`를 0으로, `[5]`를 5로
읽어 결손을 금액으로 승격시키고 있었는데 양쪽 테스트 모두 그 입력을 안 보고 있었다.
"""
import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.trade.balance import _opt_int

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'opt_int_parity.json')
with io.open(FIXTURE, encoding='utf-8') as f:
    CASES = json.load(f)['cases']


@pytest.mark.parametrize('case', CASES, ids=[str(c['in']) for c in CASES])
def test_파이썬_opt_int가_공유표와_일치한다(case):
    assert _opt_int(case['in']) == case['out'], case['note']


def test_표가_결손과_값을_둘_다_담는다():
    """결손만, 또는 값만 든 표는 한쪽 방향 회귀를 못 잡는다. `'0'`이 0으로 남는지와
    공백이 결손으로 가는지는 **반대 방향**의 실패이고 둘 다 필요하다."""
    missing = [c for c in CASES if c['out'] is None]
    values = [c for c in CASES if c['out'] is not None]
    assert len(missing) >= 10, f'결손 케이스가 {len(missing)}개뿐이다'
    assert len(values) >= 8, f'값 케이스가 {len(values)}개뿐이다'
    # 0이 값으로 남는 것이 이 함수의 존재 이유다 — 표에서 사라지면 안 된다.
    assert any(c['in'] == '0' and c['out'] == 0 for c in CASES), "'0' -> 0 케이스가 표에 없다"
    assert any(c['in'] == ' ' and c['out'] is None for c in CASES), "' ' -> 결손 케이스가 표에 없다"
