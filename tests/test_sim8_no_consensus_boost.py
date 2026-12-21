"""정보축에 '외인·기관 동시 순매수' 가중을 다시 붙이지 못하게 막는다.

왜 지웠는가 (2026-12-22 측정, 104거래일 · 44,868 종목-일 패널):

- 동시매수 칸 − 외인단독 칸 = **−5.36bp**(t=−0.57). 가중이 가리키는 방향의 **반대**다.
- 가중으로만 매집 문턱을 통과한 종목 − 자력 통과 종목 = −3.33bp(t=−0.24).
- 가중 적용/미적용으로 상위 5종목을 뽑으면 **자카드 0.667** — 매일 1/3이 다른 종목인데
  성과 차이는 **+0.15bp**다. 선택은 바꾸고 성과는 안 바꾼다.
- 기관을 **감점**으로 돌려도 외인 단독과 **+0.04bp** 차이다(MDE 15.0bp — 이 조사에서 가장
  좁은 MDE). 즉 기관은 가점도 감점도 값을 하지 않는다.

그리고 구조적 함정이 하나 더 있었다: `v *= 1.3`은 **v가 음수면 더 음수로** 만든다.
지금은 돌파 게이트가 `iv > 0`, 청산이 `iv < 0`으로 부호만 보므로 무해했지만, info축을
크기나 랭킹으로 쓰는 순간 '가중'이 **역방향 증폭**이 된다. 부호 민감 축에 곱셈 가중을
붙인 것 자체가 결함이었다.

판정 전문: 볼트 `0 맥락/foreign-flow-sim-verdict.md`.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from src.strategy.simulators import sim8_accumulation as s8  # noqa: E402


def _rows(n=s8.MIN_SAMPLE + 2):
    """정보축 z 표본. 마지막 둘은 외인·기관 부호 조합을 일부러 갈라 둔다."""
    out = []
    for i in range(n):
        out.append({'code': f'F{i:03d}', 'price': 1000, 'amount': 2_000_000_000,
                    'frgn_fake_ntby_qty': i, 'orgn_fake_ntby_qty': -i,
                    'foreign_change': 0.01 * i})
    # 둘 다 양(+) — 옛 코드가 1.3배를 곱하던 칸
    out.append({'code': 'BOTH', 'price': 1000, 'amount': 2_000_000_000,
                'frgn_fake_ntby_qty': 4_000_000, 'orgn_fake_ntby_qty': 3_000_000,
                'foreign_change': 4.0})
    # 외인만 양(+) — 곱하지 않던 칸
    out.append({'code': 'FRGN', 'price': 1000, 'amount': 2_000_000_000,
                'frgn_fake_ntby_qty': 4_000_000, 'orgn_fake_ntby_qty': -3_000_000,
                'foreign_change': 4.0})
    return out


def test_정보축은_세_z의_단순합이다():
    """어떤 종목에도 배수가 곱해지지 않는다.

    `_zmap`은 이 모듈 자신의 헬퍼라 여기서 쓰는 것이 구현 복제가 아니다 —
    검사 대상은 z 계산이 아니라 **그 위에 곱하는 배수**다.
    """
    cands = _rows()
    info, _ = s8._features(cands)
    assert info, '정보축이 비었다 — 표본이 모자라 검사 자체가 성립하지 않는다'

    def ratio(s, key):
        return float(s[key]) * float(s['price']) / max(float(s['amount']), 1.0)

    zf = s8._zmap([(s['code'], ratio(s, 'frgn_fake_ntby_qty')) for s in cands])
    zo = s8._zmap([(s['code'], ratio(s, 'orgn_fake_ntby_qty')) for s in cands])
    zc = s8._zmap([(s['code'], float(s['foreign_change'])) for s in cands])

    for code, v in info.items():
        assert v == pytest.approx(zf[code] + zo[code] + zc[code]), (
            f'{code}의 정보축이 단순합이 아니다 — 가중이 다시 붙었다')


def test_동시순매수_종목에_가산점이_없다():
    """둘 다 양(+)인 종목이 외인만 양인 종목보다 유리해지지 않는다.

    두 종목의 z 합을 직접 비교한다. 가중이 있으면 BOTH 쪽만 1.3배로 부풀어
    순서가 뒤집힐 수 있었다.
    """
    cands = _rows()
    info, _ = s8._features(cands)
    assert {'BOTH', 'FRGN'} <= set(info)

    def ratio(s, key):
        return float(s[key]) * float(s['price']) / max(float(s['amount']), 1.0)

    zf = s8._zmap([(s['code'], ratio(s, 'frgn_fake_ntby_qty')) for s in cands])
    zo = s8._zmap([(s['code'], ratio(s, 'orgn_fake_ntby_qty')) for s in cands])
    zc = s8._zmap([(s['code'], float(s['foreign_change'])) for s in cands])

    plain = {c: zf[c] + zo[c] + zc[c] for c in ('BOTH', 'FRGN')}
    # 가중이 없으므로 둘의 차이는 z 합의 차이 그대로여야 한다
    assert info['BOTH'] - info['FRGN'] == pytest.approx(plain['BOTH'] - plain['FRGN'])


def test_가중_상수가_모듈에_없다():
    """상수가 되살아나면 바로 걸린다. 서술이 코드를 따라오게 강제하는 쪽이다."""
    assert not hasattr(s8, 'CONSENSUS_BOOST'), (
        'CONSENSUS_BOOST가 다시 생겼다 — 2026-12-22 측정에서 근거가 없었다'
        '(동시매수 − 외인단독 = −5.36bp, 선택은 1/3 바뀌는데 성과 차이 +0.15bp)')
