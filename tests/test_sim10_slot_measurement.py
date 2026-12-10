# -*- coding: utf-8 -*-
"""심10 슬롯 계측 — 성과를 슬롯에 **귀속할 수 있게** 만드는 세 가지.

2026-12-08, 독립 검증 에이전트가 심10 장부로 슬롯 성과를 재려다 **못 쟀다.**
전략이 아니라 계측이 막았고, 결함은 셋이었다:

① `regime_log.nav`가 그날 **09:00~09:05 첫 런 스냅샷**이었다. 단타의 2일
   강제청산·갭청산이 하필 그 시각이라 **전일 손익이 당일 행에** 실렸고, 12-08
   끝점은 종가 대비 **224bp**를 버렸다 — 그것만으로 단타 슬롯이 −38.1 →
   +5.5bp/일로 **부호가 바뀐다**.
② 슬롯 전환일에 **교차 청산**이 일어난다. 눌림목 슬롯에서 산 4종목을 단타
   규칙이 청산한 **−38,917원**이 단타 성적표에 들어가 있었다.
③ 창 밖에서 들어온 **경계 재고**가 비교를 깬다. 심10 창 밖 −39,238원 vs
   standalone +122,783원, 차 **162,021원 = 114.8bp/일**이 관측된 갭 108.5bp를
   거의 전부 설명했다.

셋을 조합하는 방식에 따라 같은 데이터가 단타 **−50.9 ~ +33.2bp/일**을 줬다 —
**부호조차 규약이 정했다.** 이 파일은 그 규약을 코드에 고정한다.

**매매는 바꾸지 않는다.** 주문·사이징·라우팅을 건드리지 않고 기록만 늘린다.
"""
import json
import os
import sys
import tempfile
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.core import clock
from src.strategy.simulators import sim10_orchestrator
from src.strategy.simulators.sim10_orchestrator import Sim10OrchestratorSimulator

# 6단계 확정 상태 → 슬롯. 라벨 규칙의 정본은 sim0_libero.regime6_label이고
# test_sim10_regime_gate.py가 그 픽스처를 직접 검증한다.
_BASE6 = {
    'BEAR': {'level': -1, 'vol10': 1.0},          # → 하락계 단타(bear_daytrade)
    'WEAK_SIDEWAYS': {'level': 0, 'vol10': 0.5},  # → 현금
    'BULL': {'level': 1, 'vol10': 1.0},           # → 단타
}


def _sim(tmpdir, r6='BEAR'):
    sim = Sim10OrchestratorSimulator(initial_cash=3_000_000)
    sim.data_dir = tmpdir
    sim.state_file = os.path.join(tmpdir, 'sim_orchestrator_state.json')
    sim.log_file = os.path.join(tmpdir, 'sim_orchestrator_log.json')
    sim.csv_file = os.path.join(tmpdir, 'trade_history_sim_orchestrator.csv')
    sim.reset_state()
    with open(os.path.join(tmpdir, 'sim_libero_state.json'), 'w', encoding='utf-8') as f:
        json.dump({'current_regime': 'SIDEWAYS', 'bull_score': 50.0,
                   'regime6_state': {'base': _BASE6[r6], 'today': None}}, f)
    return sim


def _at(hhmm, day='2026-12-08'):
    import datetime as dt
    h, m = hhmm
    return dt.datetime(*[int(x) for x in day.split('-')], h, m, tzinfo=clock.KST)


def _run(sim, at, orders=None, prices=None):
    """하위 전략 결정을 고정한 채 run(). 시계도 고정한다."""
    with mock.patch.object(sim10_orchestrator, 'get_kst_now', return_value=at), \
         mock.patch.object(sim10_orchestrator, 'decide_bull_daytrade', return_value=orders or []), \
         mock.patch.object(sim10_orchestrator, 'decide_bear_cash', return_value=orders or []):
        sim.run([], current_prices=prices or {})


# ── ① NAV는 마지막 런이 갱신한다 ─────────────────────────────────────────

def test_같은_날_여러_런이_행을_하나로_유지한다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d)
        for t in [(9, 1), (11, 30), (15, 55)]:
            _run(sim, _at(t))
        assert len(sim.state['regime_log']) == 1


def test_nav는_마지막_런_값이다():
    """회귀: 전에는 첫 런만 쓰고 이후 런이 return해서 nav가 09시 스냅샷이었다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d)
        _run(sim, _at((9, 1)))
        assert sim.state['regime_log'][-1]['nav'] == pytest.approx(3_000_000)
        # 09시 이후에 손익이 생긴 상황을 흉내낸다(현금만 바뀌면 nav가 따라 움직인다).
        sim.state['cash'] += 50_000
        _run(sim, _at((15, 55)))
        row = sim.state['regime_log'][-1]
        assert row['nav'] == pytest.approx(3_050_000), 'nav가 09시 값에 박혀 있다'
        assert row['nav_time'] == '15:55'


def test_라벨은_첫_런_것을_유지한다():
    """라우팅 축은 장중에 안 바뀌지만, 라벨까지 갱신하면 '그날 어느 슬롯이 돌았나'가
    마지막 런 시점 값으로 덮인다. 슬롯·6단계는 첫 런 것이어야 한다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1)))
        first = dict(sim.state['regime_log'][-1])
        _run(sim, _at((14, 0)))
        row = sim.state['regime_log'][-1]
        for k in ('regime6', 'slot', 'regime', 'bull_score'):
            assert row[k] == first[k]


@pytest.mark.parametrize('hhmm,done', [
    ((9, 1), False), ((15, 29), False), ((15, 49), False),
    ((15, 50), True), ((16, 10), True),
])
def test_완결_플래그는_판단_마감_기준이다(hhmm, done):
    """15:30(정규장 마감)으로 잡으면 15:30~15:50 청산이 남은 행을 '완결'로 찍는다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d)
        _run(sim, _at(hhmm))
        assert sim.state['regime_log'][-1]['session_complete'] is done


def test_완결_플래그가_마감_상수를_따라간다():
    """상수를 옮기면 이 테스트가 같이 움직여야 한다 — 숫자를 두 곳에 적지 않는다."""
    assert clock.KR_JUDGMENT_CLOSE == (15, 50)
    assert clock.KR_JUDGMENT_CLOSE > clock.KR_REGULAR_CLOSE


def test_날이_바뀌면_행이_새로_생긴다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d)
        _run(sim, _at((15, 55), '2026-12-07'))
        _run(sim, _at((9, 1), '2026-12-08'))
        assert len(sim.state['regime_log']) == 2
        assert sim.state['regime_log'][0]['session_complete'] is True
        assert sim.state['regime_log'][1]['session_complete'] is False


# ── ② 손익은 진입 슬롯에 귀속된다 ────────────────────────────────────────

def _set_r6(tmpdir, r6):
    with open(os.path.join(tmpdir, 'sim_libero_state.json'), 'w', encoding='utf-8') as f:
        json.dump({'current_regime': 'SIDEWAYS', 'bull_score': 50.0,
                   'regime6_state': {'base': _BASE6[r6], 'today': None}}, f)


def _buy(code='005930', price=1000, qty=100):
    return [{'action': 'BUY', 'code': code, 'name': code, 'price': price,
             'quantity': qty, 'reason': 'test'}]


def _sell(code='005930', price=1100):
    return [{'action': 'SELL', 'code': code, 'price': price,
             'quantity': None, 'reason': 'test'}]


def test_교차_청산은_진입_슬롯_칸에_쌓인다():
    """회귀: 눌림목이 산 종목을 단타 규칙이 청산한 −38,917원이 단타 성적표에 있었다.

    2026-12-10에 하락계가 눌림목→단타로 바뀌어 **전략 자체는 같아졌지만**, 슬롯
    이름이 다르므로 귀속은 여전히 비대각으로 가야 한다 — 국면별 성과를 가르는
    축이 이 이름 하나다.
    """
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')                        # 하락계 단타 슬롯
        _run(sim, _at((9, 1), '2026-12-07'), orders=_buy(), prices={'005930': 1000})
        assert sim.state['portfolio']['005930']['entry_slot'] == 'bear_daytrade'
        _set_r6(d, 'BULL')                              # 단타 슬롯으로 전환
        _run(sim, _at((9, 1), '2026-12-08'), orders=_sell(), prices={'005930': 1100})
        mat = sim.state['slot_pnl']
        assert 'bear_daytrade->daytrade' in mat, mat
        assert 'daytrade->daytrade' not in mat
        assert mat['bear_daytrade->daytrade']['amount'] > 0
        assert mat['bear_daytrade->daytrade']['count'] == 1


def test_같은_슬롯_청산은_비대각에_들어가지_않는다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1), '2026-12-07'), orders=_buy(), prices={'005930': 1000})
        _run(sim, _at((9, 1), '2026-12-08'), orders=_sell(), prices={'005930': 1100})
        assert list(sim.state['slot_pnl']) == ['bear_daytrade->bear_daytrade']
        assert sim.state['regime_log'][-1]['realized_crossed'] == 0
        assert sim.state['regime_log'][-1]['realized'] > 0


def test_당일_행이_교차_몫을_따로_남긴다():
    """이 값이 없으면 전환일 손익이 어느 슬롯 것인지 사후에 알 수 없다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1), '2026-12-07'), orders=_buy(), prices={'005930': 1000})
        _set_r6(d, 'BULL')
        _run(sim, _at((9, 1), '2026-12-08'), orders=_sell(), prices={'005930': 1100})
        row = sim.state['regime_log'][-1]
        assert row['slot'] == 'daytrade'
        assert row['realized_crossed'] == row['realized'] != 0, (
            '단타 슬롯 날인데 손익은 전부 눌림목이 산 것이다')


def test_창_밖_재고는_모른다로_남는다():
    """변경 전부터 있던 포지션에 오늘 슬롯을 박으면 창 밖 재고가 오늘 슬롯의
    성과로 둔갑한다. 실측 갭 162,021원(114.8bp/일)의 정체가 이 재고였다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        sim.state['portfolio']['000660'] = {        # entry_slot 키가 없는 옛 포지션
            'name': '하이닉스', 'quantity': 10, 'avg_price': 1000,
            'entry_date': '2026-11-20', 'peak_price': 1000, 'is_scaled_out': False}
        sim.state['invested'] = 10_000
        _run(sim, _at((9, 1), '2026-12-07'))
        assert sim.state['portfolio']['000660']['entry_slot'] is None
        _run(sim, _at((9, 1), '2026-12-08'),
             orders=_sell('000660', 1100), prices={'000660': 1100})
        assert 'unknown->bear_daytrade' in sim.state['slot_pnl']


def test_귀속_합이_원장과_맞는다():
    """검산. 2026-12-08에 나는 손익을 날짜에 배분하다 당일 청산 65조각을 떨어뜨리고도
    모르고 정반대 결론을 냈다 — 잡은 것은 합계 검산 한 줄이었다."""
    import csv as _csv
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1), '2026-12-02'), orders=_buy('005930', 1000, 100),
             prices={'005930': 1000})
        _run(sim, _at((9, 1), '2026-12-03'), orders=_buy('000660', 2000, 50),
             prices={'000660': 2000})
        _set_r6(d, 'BULL')
        _run(sim, _at((9, 1), '2026-12-04'), orders=_sell('005930', 1100),
             prices={'005930': 1100})
        _run(sim, _at((9, 1), '2026-12-07'), orders=_sell('000660', 1800),
             prices={'000660': 1800})
        mat_sum = sum(c['amount'] for c in sim.state['slot_pnl'].values())
        with open(sim.csv_file, encoding='utf-8-sig') as f:
            ledger = sum(int(r['roi_amount']) for r in _csv.DictReader(f)
                         if r['action'] == 'SELL' and r['roi_amount'])
        assert mat_sum == pytest.approx(ledger, abs=1.0), (mat_sum, ledger)
        assert sum(c['count'] for c in sim.state['slot_pnl'].values()) == 2


def test_평단을_모르면_귀속을_만들지_않는다():
    """0원을 쌓으면 '손익 0'과 '측정 불가'가 같은 모양이 된다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        sim.state['portfolio']['000660'] = {
            'name': '하이닉스', 'quantity': 10, 'avg_price': 0,
            'entry_date': '2026-11-20', 'peak_price': 0, 'is_scaled_out': False}
        _run(sim, _at((9, 1), '2026-12-08'),
             orders=_sell('000660', 1100), prices={'000660': 1100})
        assert sim.state.get('slot_pnl', {}) == {}


# ── ③ 경계 재고와 배치 비율 ──────────────────────────────────────────────

def test_경계_재고는_교차_보유만_센다():
    """심10 vs standalone 심4-1의 갭 108.5bp 중 114.8bp가 이 재고 하나였다."""
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1), '2026-12-07'), orders=_buy('005930', 1000, 100),
             prices={'005930': 1000})
        row = sim.state['regime_log'][-1]
        assert row['boundary_cost'] == 0, '오늘 슬롯이 산 것은 경계 재고가 아니다'
        _set_r6(d, 'BULL')
        _run(sim, _at((9, 1), '2026-12-08'), prices={'005930': 1000})
        row = sim.state['regime_log'][-1]
        assert row['slot'] == 'daytrade'
        assert row['boundary_cost'] == 100_000, '눌림목이 산 10만원이 단타 날의 재고다'


def test_진입_슬롯을_모르는_재고도_경계다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        sim.state['portfolio']['000660'] = {
            'name': '하이닉스', 'quantity': 10, 'avg_price': 2000,
            'entry_date': '2026-11-20', 'peak_price': 2000, 'is_scaled_out': False}
        sim.state['invested'] = 20_000
        _run(sim, _at((9, 1), '2026-12-08'), prices={'000660': 2000})
        assert sim.state['regime_log'][-1]['boundary_cost'] == 20_000


def test_배치_비율이_남는다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        _run(sim, _at((9, 1)), orders=_buy('005930', 1000, 300),
             prices={'005930': 1000})
        row = sim.state['regime_log'][-1]
        # 매수 30만 + 수수료만큼 현금이 줄었다 → nav ≈ 300만, 투자 30만
        assert row['deployed_pct'] == pytest.approx(10.0, abs=0.1)


def test_nav가_0이면_비율을_지어내지_않는다():
    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6='BEAR')
        sim.state['cash'] = 0
        sim.state['invested'] = 0
        _run(sim, _at((9, 1)))
        assert sim.state['regime_log'][-1]['deployed_pct'] is None
