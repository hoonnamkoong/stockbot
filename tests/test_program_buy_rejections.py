"""실전 매수 거부(2026-12-14~23, 114건)의 회귀 방지.

- 111건: 주문금액이 D+2 예수금보다 작아도 "주문가능금액 초과"로 거부됐다. 거부와
  접수의 경계가 D+2의 87~91%였는데 코드는 99%까지 꽉 채워 주문했다. 실제 금액은
  주문 라우트가 KIS에 물어 줄이고(src/lib/kis-api.ts), 여기서는 **줄어든
  수량이 원장에 그대로 들어가는지**를 본다.
- 3건: 심이 반 호가 중간값(2,402원 등)을 판단가로 써서 호가단위 오류가 났다.
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import src.pipeline.workers.program_trader as pt
from tests.test_program_deposit_cap import _adapter
from tests.test_program_ledger_write_failure import NOW, _Sim


@pytest.mark.parametrize('raw,want', [
    (1999, 1999), (2402, 2400), (2402.5, 2400), (2405, 2405), (4999, 4995),
    (5009, 5000), (19999, 19990), (20049, 20000), (50099, 50000),
    (199999, 199900), (200499, 200000), (500999, 500000),
])
def test_호가단위로_내린다(raw, want):
    assert pt.floor_to_tick(raw) == want


def test_매수_단가를_먼저_내리고_수량을_센다():
    snapshot = {'cash': 240_000, 'portfolio': {}}
    sim, orders = _adapter(snapshot)
    assert sim.buy('X', '엑스', 2402.5, 500) is True
    assert (orders[0]['price'], orders[0]['qty']) == (2400, 100)
    assert snapshot['cash'] == 0


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), None, 'x', 0, -1])
def test_비정상_가격은_그_매수만_거른다(bad):
    """예외가 새면 사이클 전체가 멈춰 매도까지 못 나간다."""
    sim, orders = _adapter({'cash': 240_000, 'portfolio': {}})
    assert sim.buy('X', '엑스', bad, 1) is False
    assert orders == []


@pytest.mark.parametrize('bal,want', [
    ({'deposit': 500, 'deposit_d2': 300}, 300),
    ({'deposit': 500, 'deposit_d2': 0}, 0),
    ({'deposit': 500, 'deposit_d2': -100}, 0),
    ({'deposit': 500, 'deposit_d2': None}, 500),
    ({'deposit': 500}, 500),
])
def test_D2가_0이하면_D0으로_되돌아가지_않는다(bal, want):
    """D+2가 0이하면 이미 쓴 돈이다. D+0을 대신 쓰면 그만큼 미수다."""
    assert pt.usable_deposit(bal) == want


def _run(place, orders=(), pending=None, settle=None):
    ledger = {'positions': {}, 'last_run': None, 'sim': None, 'realized_pnl': 0,
              'cooldown_codes': {}, 'turn': {}, 'pending_orders': pending or {},
              'lock_run_id': None, 'lock_at': None}
    errors, history = [], []
    with mock.patch.object(pt, '_read_config_fresh', return_value={
            'enabled': True, 'selected_sim': 'sim4_bull_daytrading', 'budget': 2_000_000}), \
         mock.patch.object(pt, '_read_ledger_fresh', return_value=(ledger, 's')), \
         mock.patch.object(pt, '_write_ledger', return_value=(True, 's')), \
         mock.patch.object(pt, '_make_adapter', return_value=list(orders)), \
         mock.patch.object(pt, 'check_buy_drift', return_value=(True, 2400, '')), \
         mock.patch.object(pt, '_buy_allowed', return_value=True), \
         mock.patch.object(pt, 'settle_pending_orders',
                           side_effect=settle or (lambda *a, **k: None)), \
         mock.patch('src.trade.balance.get_balance',
                    return_value={'deposit': 2_000_000, 'deposit_d2': 2_000_000, 'holdings': []}), \
         mock.patch('src.strategy.registry.get_tradeable_simulator_ids',
                    return_value=['sim4_bull_daytrading']), \
         mock.patch('src.strategy.registry.get_simulator_by_id', return_value=_Sim()), \
         mock.patch('src.trade_executor.place_order_via_vercel', side_effect=place), \
         mock.patch('src.trade_executor.append_order_history', side_effect=history.append), \
         mock.patch.object(pt.alerts, 'send_alert'), \
         mock.patch.object(pt.alerts, 'send_alert_once'):
        pt.run_program_trading([], is_market_hours=True, now_kst=NOW, log=lambda *a: None,
                               log_error=lambda m: errors.append(str(m)), enrich=lambda s: s)
    return ledger, history, errors


BUY = {'side': 'buy', 'code': '012030', 'name': 'DB', 'price': 2400, 'qty': 308, 'reason': ''}


def test_줄어든_수량이_미체결과_이력에_들어간다():
    ledger, history, _ = _run(
        lambda *a, **k: {'success': True, 'data': {'odno': 'A1', 'orderedQty': 280}}, [BUY])
    assert ledger['pending_orders']['012030']['qty'] == 280
    assert history[0]['qty'] == 280


def test_수량이_안_오면_요청_수량이다():
    ledger, _, _ = _run(lambda *a, **k: {'success': True, 'data': {'odno': 'A1'}}, [BUY])
    assert ledger['pending_orders']['012030']['qty'] == 308


def _escalate(place):
    def settle(*a, **k):
        k['escalate']('012030', 300, {'price': 2400, 'name': 'DB'})
    return _run(place, settle=settle)


def test_시장가_전환도_줄어든_수량으로_등록한다():
    ledger, _, _ = _escalate(
        lambda *a, **k: {'success': True, 'data': {'odno': 'A2', 'orderedQty': 200}})
    assert ledger['pending_orders']['012030']['qty'] == 200


def test_시장가_전환_거부_사유가_로그에_남는다():
    _, _, errors = _escalate(
        lambda *a, **k: {'success': False, 'rejected': True, 'error': '사유XYZ'})
    assert any('사유XYZ' in e for e in errors), errors


@pytest.mark.parametrize('side', ['buy', 'sell'])
def test_축소_허용은_매수에만_싣는다(side):
    from src import trade_executor as te
    res = mock.Mock(status_code=200, text='')
    res.json.return_value = {'success': True, 'data': {}}
    with mock.patch.object(te.requests, 'post', return_value=res) as post, \
         mock.patch('src.trade.shadow.is_shadow', return_value=False):
        te.place_order_via_vercel(side, '012030', 1, 2400)
    assert post.call_args[1]['json'].get('allowReduce', False) is (side == 'buy')
