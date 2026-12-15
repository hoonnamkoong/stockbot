# -*- coding: utf-8 -*-
"""리베로 섀도 모델 병렬 채점 — 정본(naive)은 한 칸도 바뀌지 않는다.

2026-12-15에 EOD 예측에 섀도 모델 둘(anchor50·anchor50_tod)을 붙였다. 목적은
"같은 날 같은 입력으로 겨뤄야 모델 비교가 성립한다"이고, 과거에 velocity 계열
둘이 이 자리에 있었기에 2026-09-16 판정이 가능했다.

여기서 잠그는 것은 **섀도가 정본을 오염시키지 않는다**는 것이다. 정본이 바뀌면
`calibration_log`(프론트 갭 차트)의 과거와 현재가 다른 모델이 되어, 에러 없이
비교만 조용히 깨진다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest

from src.strategy.simulators.sim0_libero import LiberoSimulator


@pytest.fixture
def sim(tmp_path):
    s = LiberoSimulator()
    s.state_file = str(tmp_path / 'libero.json')
    s.state = {'intraday': None, 'intraday_score_log': [], 'feature_log': [],
               'calibration_log': []}
    s.save_state = lambda *a, **k: None
    return s


def _at(h):
    from datetime import datetime
    return datetime(2026, 12, 15, h, 5)


# ---------------------------------------------------------------- 순수 예측
def test_naive는_직전_실측값_그대로다():
    """정본의 정의. 이 줄이 깨지면 갭 차트의 역사가 끊긴다."""
    for last in (0.0, 12.3, 50.0, 87.6, 100.0):
        assert LiberoSimulator.predict_eod('naive', last, '09:00') == round(last, 1)


def test_anchor50은_50쪽으로_절반_당긴다():
    assert LiberoSimulator.predict_eod('anchor50', 80, '09:00') == 65.0
    assert LiberoSimulator.predict_eod('anchor50', 20, '14:00') == 35.0
    assert LiberoSimulator.predict_eod('anchor50', 50, '11:00') == 50.0


def test_anchor50_tod는_오후로_갈수록_naive에_가까워진다():
    """실측 회귀계수 b가 09시 0.60 → 14시 1.00으로 단조였다 — 그 모양을 쓴다."""
    vals = [LiberoSimulator.predict_eod('anchor50_tod', 90, t)
            for t in ('09:00', '10:00', '11:00', '12:00', '13:00', '14:00')]
    assert vals == sorted(vals), f'시각이 갈수록 last에 가까워져야 한다: {vals}'
    assert vals[0] == 74.0, f'09시 b=0.60: {vals[0]}'
    assert vals[-1] == 90.0, f'14시 b=1.00이면 naive와 같다: {vals[-1]}'


def test_모르는_모델은_naive로_떨어진다():
    """오타난 이름이 조용히 50으로 수렴하면 그 모델만 이기는 것처럼 보인다."""
    assert LiberoSimulator.predict_eod('존재하지않는모델', 80, '09:00') == 80.0


def test_예측은_0과_100_사이로_묶인다():
    assert LiberoSimulator.predict_eod('anchor50', 1000, '09:00') <= 100.0
    assert LiberoSimulator.predict_eod('anchor50', -1000, '09:00') >= 0.0


# ---------------------------------------------------------------- 병렬 기록
def test_EOD는_세_모델_전부_h1은_정본만(sim):
    sim.update_nowcast(70.0, now_kst=_at(9))

    preds = sim.state['intraday']['predictions']
    eod = [p for p in preds if p['type'] == 'eod']
    h1 = [p for p in preds if p['type'] == 'h1']

    assert {p['model'] for p in eod} == {'naive', 'anchor50', 'anchor50_tod'}
    assert [p['model'] for p in h1] == ['naive'], \
        f'+1h 계수는 잰 적이 없다 — 정본만 내야 한다: {h1}'


def test_정본_EOD_예측이_첫_번째다(sim):
    """`finalize_eod`가 '그날 첫 EOD 예측'을 calibration에 넣는다."""
    sim.update_nowcast(70.0, now_kst=_at(9))
    eod = [p for p in sim.state['intraday']['predictions'] if p['type'] == 'eod']
    assert eod[0]['model'] == 'naive'


def test_섀도를_켜도_정본_예측값은_안_바뀐다(sim):
    """회귀 테스트: 섀도 도입 전 naive의 EOD 예측 = 직전 실측값."""
    for h, breadth in ((9, 83.0), (10, 61.0), (13, 44.0)):
        sim.update_nowcast(breadth, now_kst=_at(h))
        made = f'{h:02d}:00'
        got = next(p['value'] for p in sim.state['intraday']['predictions']
                   if p['type'] == 'eod' and p['model'] == 'naive'
                   and p['made_at'] == made)
        assert got == breadth, f'{made} 정본이 {breadth}가 아니라 {got}'


def test_calibration은_정본만_쓴다(sim):
    """섀도가 섞인 preds에서 naive의 09시 예측만 갭 차트로 가야 한다."""
    sim.update_nowcast(80.0, now_kst=_at(9))      # naive 80 / anchor50 65 / tod 68
    sim.finalize_eod(40.0, now_kst=_at(15))

    cal = sim.state['calibration_log']
    assert len(cal) == 1, cal
    assert cal[-1]['libero_breadth'] == 80.0, \
        f"정본 80이어야 하는데 {cal[-1]['libero_breadth']} — 섀도가 집혔다"
    assert cal[-1]['v'] == 2, '예측-vs-확정 방식 라벨이 빠지면 프론트가 배제한다'


def test_세_모델이_각각_채점된다(sim):
    sim.update_nowcast(80.0, now_kst=_at(9))
    sim.finalize_eod(40.0, now_kst=_at(15))

    scored = [e for e in sim.state['intraday_score_log'] if e['type'] == 'eod']
    by = {e['model']: e for e in scored}
    assert set(by) == {'naive', 'anchor50', 'anchor50_tod'}
    assert by['naive']['gap'] == 40.0         # 80 - 40
    assert by['anchor50']['gap'] == 25.0      # 65 - 40
    assert by['anchor50_tod']['gap'] == 28.0  # 68 - 40
    assert all(e['actual'] == 40.0 for e in scored), '정답은 하나여야 한다'


def test_멱등_같은_시각_재실행이_예측을_늘리지_않는다(sim):
    sim.update_nowcast(70.0, now_kst=_at(9))
    n = len(sim.state['intraday']['predictions'])
    sim.update_nowcast(75.0, now_kst=_at(9))
    assert len(sim.state['intraday']['predictions']) == n


# ---------------------------------------------------------------- 외부 피처
def test_피처는_버킷당_한_건이고_실패는_None으로_남는다(sim):
    sim.update_nowcast(70.0, now_kst=_at(9),
                       features={'kospi': -1.2, 'nikkei': None})
    sim.update_nowcast(71.0, now_kst=_at(9),
                       features={'kospi': 9.9, 'nikkei': 9.9})   # 같은 버킷 재실행

    fl = sim.state['feature_log']
    assert len(fl) == 1, f'버킷당 1건이어야 한다: {fl}'
    assert fl[0]['kospi'] == -1.2 and fl[0]['nikkei'] is None, \
        '못 잰 항목은 None으로 남아야 한다 — 0은 보합이라는 뜻이라 다르다'
    assert fl[0]['breadth'] == 70.0 and fl[0]['t'] == '09:00'


def test_피처가_없어도_나우캐스트는_돈다(sim):
    """야후가 죽어도 예측·채점은 멈추면 안 된다."""
    sim.update_nowcast(70.0, now_kst=_at(9), features=None)

    assert sim.state['feature_log'] == []
    assert len(sim.state['intraday']['predictions']) == 4   # h1 1 + EOD 3


def test_피처는_예측값에_영향을_주지_않는다(sim):
    """지금은 기록만 한다. 계수를 붙이는 건 표본이 쌓인 뒤의 일이다."""
    a = LiberoSimulator()
    a.state_file = sim.state_file
    a.state = {'intraday': None, 'intraday_score_log': [], 'feature_log': [],
               'calibration_log': []}
    a.save_state = lambda *x, **k: None

    sim.update_nowcast(70.0, now_kst=_at(9), features={'kospi': -5.0})
    a.update_nowcast(70.0, now_kst=_at(9), features={'kospi': +5.0})

    def eods(s):
        return {p['model']: p['value'] for p in s.state['intraday']['predictions']}
    assert eods(sim) == eods(a)


# 로그 상한(하루 생산량 x 거래일 수)은 tests/test_sim0_naive_baseline.py가 본다 —
# 그 파일이 모델 수 계약의 주인이고, 여기서 또 재면 약한 중복이 하나 생긴다.


# ── 수집은 버킷당 한 번만 ─────────────────────────────────────────────
#
# 기록 멱등성(`update_nowcast` 안)과 **수집** 멱등성은 다른 것이다. 처음에 나는
# 앞의 것만 두고 수집을 2분 바퀴마다 돌게 뒀다 — 기록은 한 번이니 로그로는 멀쩡해
# 보이고, 비용(왕복 4번·최대 32초)만 매 바퀴 나간다. 조용히 틀린 쪽이다.

def test_피처가_없는_버킷은_수집이_필요하다고_답한다(sim):
    assert sim.has_feature_for(_at(10)) is False


def test_같은_버킷에_기록된_뒤에는_수집이_필요없다고_답한다(sim):
    from datetime import datetime
    sim.update_nowcast(60.0, now_kst=_at(10), features={'kospi': -1.5})
    assert sim.has_feature_for(_at(10)) is True
    # 같은 시간대의 다른 분이어도 같은 버킷이다
    assert sim.has_feature_for(datetime(2026, 12, 15, 10, 57)) is True


def test_다음_버킷과_다음_날은_다시_수집이_필요하다(sim):
    from datetime import datetime
    sim.update_nowcast(60.0, now_kst=_at(10), features={'kospi': -1.5})
    assert sim.has_feature_for(_at(11)) is False
    assert sim.has_feature_for(datetime(2026, 12, 16, 10, 5)) is False
