# -*- coding: utf-8 -*-
"""심 자산곡선 복원 — 틀린 곡선을 맞는 것처럼 내지 않는가."""
import pytest

from scripts import sim_equity_curve as ec
from src.trade import fees


def _t(ts, code, action, price, qty):
    return {'timestamp': ts, 'symbol': f'종목(우)({code})', 'action': action,
            'price': str(price), 'quantity': str(qty)}


TRADES = [
    _t('2026-12-14 10:00:00', '000001', 'BUY', 1000, 10),
    _t('2026-12-16 10:00:00', '000001', 'SELL', 1200, 10),
]
DAYS = ['20261211', '20261214', '20261215', '20261216', '20261217']


def test_replay_applies_fees_and_tax():
    cash, pos, _ = ec.replay(TRADES, 100_000)
    want = 100_000 - 10_000 - fees.buy_cost(10, 1000) + 12_000 - fees.sell_cost(10, 1200)
    assert cash == pytest.approx(want)
    assert pos == {}


def test_replay_does_not_tax_exempt_etf():
    cash, _, _ = ec.replay([_t('2026-12-14 10:00:00', '069500', 'BUY', 1000, 10),
                            _t('2026-12-15 10:00:00', '069500', 'SELL', 1000, 10)], 100_000)
    assert cash == pytest.approx(100_000 - 10_000 * (fees.BUY_FEE_RATE + fees.SELL_FEE_RATE))


def test_curve_starts_at_first_trade_and_carries_holdings():
    _, _, eod = ec.replay(TRADES, 100_000)
    rows = ec.curve(eod, DAYS, lambda d, c: {'20261214': 1100, '20261215': 1150}[d], 100_000)
    assert [r['date'] for r in rows] == DAYS[1:]
    cash = 100_000 - 10_000 - fees.buy_cost(10, 1000)
    assert rows[0]['nav'] == pytest.approx(cash + 11_000)
    assert rows[0]['ret'] == pytest.approx((cash + 11_000) / 100_000 - 1)
    assert rows[1]['nav'] == pytest.approx(cash + 11_500)
    assert rows[3]['equity'] == 0 and rows[3]['ret'] == 0


def test_missing_close_is_unknown_not_cost():
    """종가가 없는 날은 자산도, 그날과 다음 날의 수익률도 모른다."""
    _, _, eod = ec.replay(TRADES, 100_000)
    rows = ec.curve(eod, DAYS, lambda d, c: {'20261215': 1150}.get(d), 100_000)
    assert rows[0]['nav'] is None and rows[0]['ret'] is None
    assert rows[1]['nav'] is not None and rows[1]['ret'] is None
    assert rows[2]['ret'] is not None


@pytest.mark.parametrize('cash,portfolio', [
    (90_000, {'000001': {'quantity': 10}}),
    (100_000 - 10_000 - fees.buy_cost(10, 1000), {'000001': {'quantity': 9}}),
])
def test_mismatch_with_live_state_is_reported(cash, portfolio):
    got_cash, pos, _ = ec.replay(TRADES[:1], 100_000)
    assert ec.mismatch(got_cash, pos, {'cash': cash, 'portfolio': portfolio})


def test_match_with_live_state_passes():
    cash, pos, _ = ec.replay(TRADES[:1], 100_000)
    assert ec.mismatch(cash, pos, {'cash': cash, 'portfolio': {'000001': {'quantity': 10}}}) is None


def test_regime_is_previous_trading_day_label():
    """당일 라벨은 그날 종가로 정해진다 — 붙이면 룩어헤드다."""
    levels = {'20261211': 1, '20261214': 0, '20261215': -2}
    got = ec.prior_regime(DAYS, levels)
    assert got == {'20261211': None, '20261214': '상승', '20261215': '횡보',
                   '20261216': '하락', '20261217': None}


def test_yahoo_closes_tries_both_markets(monkeypatch):
    """시장을 모르므로 KOSPI가 실패(None)하면 KOSDAQ을 본다."""
    got = {'KOSPI': None, 'KOSDAQ': [{'date': '20261214', 'close': 1100.0}]}
    monkeypatch.setattr(ec.yahoo_daily, 'daily_bars', lambda c, m, s, u: got[m])
    assert ec.yahoo_closes('0126Z0', '20261214', '20261215') == {'20261214': 1100.0}


def test_yahoo_closes_failure_is_empty(monkeypatch):
    monkeypatch.setattr(ec.yahoo_daily, 'daily_bars', lambda *a: None)
    assert ec.yahoo_closes('0126Z0', '20261214', '20261215') == {}
