# -*- coding: utf-8 -*-
"""보유 종목 현재가는 사이클당 한 번 조회되고, 두 경로가 그 **같은 숫자**를 본다.

2026-12-01 실측. 같은 종목·같은 전략인데 페이퍼가 10:36에, 실전이 약 4시간 뒤에
트레일링으로 청산했다. 측정으로 가설 둘을 죽였다 — 실전은 사이클을 놓치지
않았고(런 표본 25개 중 23개가 `락 선점` 후 `주문 없음`), 평단도 같았다(실현손익
델타로 역산). 남은 차이는 **가격 피드**였다:

    페이퍼  _run_simulators의 블라인드 보강 → get_price_quote
    실전    잔고조회 prpr

둘 다 KIS지만 **다른 엔드포인트를 다른 순간에** 찍는다. 트레일링 고점은
running max라 **경로 의존적**이다 — 한쪽이 스파이크를 놓치면 그 차이는 복구되지
않고, -5% 콜백이 칼날 문턱이라 작은 고점 차가 청산 여부를 뒤집는다.

그래서 파리티는 "같은 공식"이 아니라 **같은 숫자**를 요구한다. 상태를 누적하는
지표(고점·최대낙폭·연속일수)는 전부 이 부류다.

이 파일이 지키는 계약:
  (1) 실전은 페이퍼와 같은 함수로 보유 종목 현재가를 받는다
  (2) 원장 고점은 **심이 본 그 한 값**으로만 오른다(잔고조회 가격은 폴백)
  (3) 실전이 본 가격 맵을 호출부에 돌려줘 페이퍼가 재사용한다(조회 1회)
"""
import os
import sys
from datetime import datetime
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.pipeline.workers import program_trader as pt
from src.pipeline.workers import trade_engine

CODE = '999999'          # 가상 종목. 실계좌 식별자는 public 레포에 두지 않는다.
AVG = 42200.0
NOW = datetime(2026, 12, 1, 10, 36)


class _Sim:
    IS_ANALYZER = False
    IS_EOD = False

    def __init__(self):
        self.state = {'portfolio': {}}
        self.seen_prices = None

    def get_universe(self):
        # 보유 종목은 이 유니버스에 **없다** — 그날 랭킹에서 밀려난 상태다.
        return [{'code': '000001', 'price': 1000}]

    def run(self, candidates, current_prices=None):
        self.seen_prices = dict(current_prices or {})


def _run(balance_price, fetched, peak=AVG):
    """run_program_trading 한 사이클. (반환 맵, 원장, fetch 호출 인자, 심)."""
    sim = _Sim()
    ledger = {'positions': {CODE: {'name': '파리티테스트', 'quantity': 12,
                                   'avg_price': AVG, 'peak_price': peak,
                                   'entry_date': '2026-11-24'}},
              'last_run': None, 'sim': None, 'realized_pnl': 0,
              'cooldown_codes': {}, 'turn': {}, 'lock_run_id': None, 'lock_at': None}
    asked = []

    def fetch_prices(codes):
        asked.append(list(codes))
        return dict(fetched)

    holdings = [{'code': CODE, 'name': '파리티테스트', 'qty': 12, 'avg_price': AVG,
                 'current_price': balance_price, 'profit_rate': 0.0, 'pl_amount': 0}]

    with mock.patch.object(pt, '_read_config_fresh', return_value={
             'enabled': True, 'selected_sim': 'sim4_bull', 'budget': 3_000_000}), \
         mock.patch.object(pt, '_read_ledger_fresh', return_value=(ledger, 'sha-1')), \
         mock.patch.object(pt, '_write_ledger', return_value=(True, 'sha-2')), \
         mock.patch('src.trade.balance.get_balance',
                    return_value={'deposit': 500_000, 'holdings': holdings}), \
         mock.patch('src.strategy.registry.get_tradeable_simulator_ids',
                    return_value=['sim4_bull']), \
         mock.patch('src.strategy.registry.get_simulator_by_id', return_value=sim), \
         mock.patch.object(pt, 'attach_holding_history', lambda *a, **k: None), \
         mock.patch.object(pt, '_make_adapter', return_value=[]):
        result = pt.run_program_trading(
            [], is_market_hours=True, now_kst=NOW,
            log=lambda *a: None, log_error=lambda *a: None,
            enrich=lambda stocks: list(stocks),
            fetch_prices=fetch_prices)

    assert result is not None, '게이트에 막혀 심이 돌지 않았다 — 하네스가 틀렸다'
    return result[1], ledger, asked, sim


def test_a_held_position_outside_the_universe_is_priced_by_the_paper_endpoint():
    """(1) 유니버스에서 밀려난 보유 종목은 페이퍼와 같은 함수로 값을 받는다."""
    prices, _ledger, asked, _sim = _run(balance_price=48000.0,
                                        fetched={CODE: 50900.0})
    assert asked == [[CODE]], f'보강 대상이 틀렸다: {asked}'
    assert prices[CODE] == 50900.0


def test_the_peak_rises_from_the_price_the_sim_saw_not_the_balance_snapshot():
    """(2) 이 파일의 핵심 가드 — 2026-12-01 지연의 직접 재현.

    수정 전에는 고점이 잔고조회 가격으로 **따로** 올랐다. 그러면 페이퍼가 본 적
    없는 스트림이 원장 고점에 섞여, 두 경로의 고점이 영구히 갈린다.

    여기서는 잔고가(50,900)가 심이 본 값(48,000)보다 **높다**. 수정 전 코드는
    고점을 50,900으로 올렸다. 지금은 48,000이어야 한다 — 심이 본 그 값이다.
    """
    prices, ledger, _asked, sim = _run(balance_price=50900.0,
                                       fetched={CODE: 48000.0})
    assert prices[CODE] == 48000.0, '보강값이 잔고가에 덮였다'
    assert sim.seen_prices[CODE] == 48000.0
    assert ledger['positions'][CODE]['peak_price'] == 48000.0, (
        "고점이 잔고조회 가격으로 따로 올랐다 — 페이퍼가 못 보는 스트림이 "
        f"섞였다: {ledger['positions'][CODE]['peak_price']}")


def test_the_peak_still_rises_when_the_shared_price_is_higher():
    """고점 갱신 자체가 죽지는 않았다(동결되면 트레일링이 논리적으로 닫힌다)."""
    _prices, ledger, _asked, _sim = _run(balance_price=43000.0,
                                         fetched={CODE: 50900.0})
    assert ledger['positions'][CODE]['peak_price'] == 50900.0


def test_the_balance_price_is_only_a_fallback():
    """보강이 빈손이면 잔고가를 쓴다. 가격을 **아예 못 주면** 심이 보유 종목을
    관리하지 못해 청산이 영구히 멈춘다 — 0으로 지어내는 것도 금지다."""
    prices, ledger, _asked, sim = _run(balance_price=49000.0, fetched={})
    assert prices[CODE] == 49000.0
    assert sim.seen_prices[CODE] == 49000.0
    assert ledger['positions'][CODE]['peak_price'] == 49000.0


def test_the_returned_map_is_the_map_the_sim_saw():
    """(3) 돌려주는 맵이 심이 본 맵과 같아야 페이퍼 재사용이 파리티를 만든다."""
    prices, _ledger, _asked, sim = _run(balance_price=48000.0,
                                        fetched={CODE: 50900.0})
    assert prices == sim.seen_prices


def test_it_still_works_without_a_fetcher():
    """`fetch_prices`를 안 넘기면 기존 동작(잔고조회 `prpr` 폴백)이다.

    ⚠ 2026-12-04 기준 **레포 안에 그런 호출부는 없다.** 이 테스트가 원래
    가리켰던 `trade_engine.py`의 스크래퍼 경로(C3)도 그날 전달하도록 고쳤다
    (`tests/test_c3_price_feed_parity.py`가 그걸 고정한다). 즉 여기서 재는 것은
    실제 경로가 아니라 **함수의 계약**이다 — 인자 없이 불러도 터지지 않고
    `(후보, 가격맵)`을 돌려준다는 것. 호출부가 다시 생길 때를 위해 남긴다.
    """
    sim = _Sim()
    ledger = {'positions': {}, 'last_run': None, 'sim': None, 'realized_pnl': 0,
              'cooldown_codes': {}, 'turn': {}, 'lock_run_id': None, 'lock_at': None}
    with mock.patch.object(pt, '_read_config_fresh', return_value={
             'enabled': True, 'selected_sim': 'sim4_bull', 'budget': 3_000_000}), \
         mock.patch.object(pt, '_read_ledger_fresh', return_value=(ledger, 'sha-1')), \
         mock.patch.object(pt, '_write_ledger', return_value=(True, 'sha-2')), \
         mock.patch('src.trade.balance.get_balance',
                    return_value={'deposit': 500_000, 'holdings': []}), \
         mock.patch('src.strategy.registry.get_tradeable_simulator_ids',
                    return_value=['sim4_bull']), \
         mock.patch('src.strategy.registry.get_simulator_by_id', return_value=sim), \
         mock.patch.object(pt, 'attach_holding_history', lambda *a, **k: None), \
         mock.patch.object(pt, '_make_adapter', return_value=[]):
        result = pt.run_program_trading(
            [], is_market_hours=True, now_kst=NOW,
            log=lambda *a: None, log_error=lambda *a: None,
            enrich=lambda stocks: list(stocks))
    assert result is not None
    assert isinstance(result[1], dict)


# --------------------------- 페이퍼 쪽(재사용) ---------------------------

@pytest.fixture
def worker():
    w = trade_engine.TradeEngineWorker.__new__(trade_engine.TradeEngineWorker)
    w.log = lambda *a, **k: None
    w.log_error = lambda *a, **k: None
    w._enrich_universe = lambda stocks: list(stocks)
    w._kis_provider = None
    return w


def test_the_paper_twin_reuses_the_programs_price_instead_of_refetching(worker, monkeypatch):
    """(3) 넘겨받은 가격이 있으면 페이퍼는 그 종목을 다시 조회하지 않는다.

    중복 조회를 없애는 것보다 **같은 숫자를 본다**는 쪽이 본질이다.
    """
    sim = _Sim()
    sim.state = {'portfolio': {CODE: {'quantity': 12, 'avg_price': AVG}}}
    monkeypatch.setattr('src.strategy.registry.get_simulator_by_id', lambda *a, **k: sim)
    refetched = []

    def _never(codes):
        refetched.append(list(codes))
        return {}

    monkeypatch.setattr(worker, '_fetch_kis_prices', _never)

    worker._run_simulators([], only_sim_id='sim4_bull',
                           allow_price_fallback=False,
                           universe_override=[{'code': '000001', 'price': 1000}],
                           price_override={CODE: 50900.0})

    assert sim.seen_prices[CODE] == 50900.0
    assert refetched == [], f'넘겨받은 종목을 다시 조회했다: {refetched}'


def test_a_paper_only_holding_still_gets_blind_enrich(worker, monkeypatch):
    """페이퍼 보유 != 실전 보유다. 넘겨받은 맵에 없는 종목은 기존 보강이 처리한다
    — 2026-12-01에는 실전이 들고 있던 종목을 페이퍼가 이미 팔았다."""
    other = '999998'
    sim = _Sim()
    sim.state = {'portfolio': {CODE: {'quantity': 12, 'avg_price': AVG},
                               other: {'quantity': 3, 'avg_price': 10000.0}}}
    monkeypatch.setattr('src.strategy.registry.get_simulator_by_id', lambda *a, **k: sim)
    monkeypatch.setattr(worker, '_fetch_kis_prices',
                        lambda codes: {c: 11000.0 for c in codes})

    worker._run_simulators([], only_sim_id='sim4_bull',
                           allow_price_fallback=False,
                           universe_override=[{'code': '000001', 'price': 1000}],
                           price_override={CODE: 50900.0})

    assert sim.seen_prices[CODE] == 50900.0
    assert sim.seen_prices[other] == 11000.0
