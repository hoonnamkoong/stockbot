"""[2026-12-10] Sim4-2 상승 라이딩형 — 심4의 불타기 + 심4-1의 청산.

왜 이 심이 있나: 두 심의 **신규 진입 조건이 실질적으로 동일**하고(60건 중 56건이
같은 종목·같은 날 겹쳤다) 심4의 고유분은 불타기 하나다. 그런데 알파의 출처가
정반대다 — 심4는 원시 2일 +1.14%를 실제 −0.30%로 깎고, 심4-1은 원시 +0.39%를
실제 +1.49%로 번다. 설계: docs/superpowers/specs/2026-12-10-sim4-exit-shadow-logging.md

이 파일이 지키는 불변식 둘:
  ① 불타기한 종목은 1차 분할익절을 **팔지 않고 2단계로 승격**한다. 주문을 그냥
     지우면 `partial_sold`가 안 켜져 종목이 1단계(2일 강제·−3% 손절)에 갇힌다 —
     라이딩이 아니라 조기청산이 된다.
  ② 심4-1 모듈은 **한 줄도 바뀌지 않는다**(실전 선택 심 계열이고 심10도 쓴다).
"""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.strategy.simulators import sim4_2_bull_ride as ride
from src.strategy.simulators.sim4_2_bull_ride import BullRideSimulator
from src.strategy.simulators import sim4_bull_daytrading as s41
from src.strategy.simulators.sim4_bull_daytrading import decide_bull_daytrade

NAV = 3_000_000


class _Sim:
    """상태 파일을 안 건드리는 최소 self — _ride_filter·_pyramid가 쓰는 것만 갖는다."""

    def __init__(self, portfolio, cash=NAV):
        self.state = {'portfolio': portfolio, 'cash': cash}
        self.bought = []

    def buy(self, code, name, price, qty, reason=''):
        self.bought.append({'code': code, 'price': price, 'qty': qty, 'reason': reason})
        p = self.state['portfolio'][code]
        total = p['quantity'] * p['avg_price'] + qty * price
        p['quantity'] += qty
        p['avg_price'] = total / p['quantity']
        self.state['cash'] -= qty * price
        return True


def _pos(avg, qty=10, pyramided=False, partial=False, entry=None):
    return {'name': 'T', 'quantity': qty, 'avg_price': avg, 'peak_price': avg,
            'entry_date': entry or date.today().isoformat(),
            'partial_sold': partial, 'pyramided': pyramided}


def _cand(code, orgn=100, frgn=0):
    return {'code': code, 'name': f'종목{code}',
            'orgn_fake_ntby_qty': orgn, 'frgn_fake_ntby_qty': frgn}


def _view(portfolio, cash=NAV, nav=NAV):
    return {'portfolio': portfolio, 'cash': cash, 'initial_cash': NAV, 'nav': nav,
            'cooldown_codes': {}}


def _partial_order(code='005930', qty=5):
    return {'action': 'SELL', 'code': code, 'price': 1050, 'quantity': qty,
            'reason': '[단타] 1차 분할 익절 +5% (5.0%)', 'cooldown': None, 'mark_partial': True}


# ---------- ① 라이딩 필터 ----------

def test_불타기한_종목은_분할익절을_팔지_않고_2단계로_승격된다():
    pf = {'005930': _pos(1000, pyramided=True)}
    sim = _Sim(pf)
    kept = BullRideSimulator._ride_filter(sim, [_partial_order()])
    assert kept == [], '분할익절 주문이 남았다 — 절반이 팔린다'
    assert pf['005930']['partial_sold'] is True, 'partial_sold가 안 켜졌다 — 1단계에 갇힌다'
    assert pf['005930']['partial_sold_date'] == date.today().isoformat()
    assert pf['005930']['quantity'] == 10, '수량이 줄었다 — 라이딩이 아니다'


def test_불타기_안_한_종목은_분할익절이_그대로_나간다():
    pf = {'005930': _pos(1000, pyramided=False)}
    sim = _Sim(pf)
    kept = BullRideSimulator._ride_filter(sim, [_partial_order()])
    assert len(kept) == 1 and kept[0]['mark_partial'] is True
    assert pf['005930'].get('partial_sold') is False, '안 팔았는데 플래그가 켜졌다'


def test_분할익절이_아닌_청산은_불타기_종목에도_그대로_걸린다():
    """−3% 손절·2일 강제는 라이딩 모드에서도 막지 않는다. 손절을 빼면 다른 심이 된다."""
    pf = {'005930': _pos(1000, pyramided=True)}
    sim = _Sim(pf)
    stop = {'action': 'SELL', 'code': '005930', 'price': 960, 'quantity': None,
            'reason': '[단타] 손절 (-4.0%)', 'cooldown': 2, 'mark_partial': False}
    force = {'action': 'SELL', 'code': '005930', 'price': 1010, 'quantity': None,
             'reason': '[단타] 2일 경과 모멘텀 소멸 강제청산', 'cooldown': 1, 'mark_partial': False}
    assert BullRideSimulator._ride_filter(sim, [stop, force]) == [stop, force]


def test_포트폴리오에_없는_종목의_분할익절은_그대로_통과한다():
    """방어 — 플래그를 못 읽으면 심4-1 기본 동작(판다)으로 떨어진다."""
    sim = _Sim({})
    kept = BullRideSimulator._ride_filter(sim, [_partial_order('999999')])
    assert len(kept) == 1


def test_승격되면_2단계_규칙이_실제로_걸린다():
    """이 테스트가 불변식 ①의 핵심이다 — 승격의 목적은 2단계 규칙을 켜는 것이다.

    주문만 지우고 플래그를 안 켜면 종목이 1단계에 남아 +10% 전량 익절·매입가 복귀
    손절·5일 강제가 **영원히 발동하지 않는다**(1단계에는 2일 강제와 −3% 손절뿐).
    """
    promoted = _pos(1000, pyramided=True, partial=True)
    promoted['partial_sold_date'] = date.today().isoformat()

    # +10% 전량 익절이 걸린다 (1단계라면 아무 일도 안 일어난다)
    orders = decide_bull_daytrade(_view({'005930': promoted}), [], {'005930': 1100})
    sells = [o for o in orders if o['action'] == 'SELL']
    assert len(sells) == 1 and '2차 전량 익절' in sells[0]['reason']

    # 매입가 복귀(0%) 손절이 걸린다 — 손절선이 −3%에서 0%로 조여진 것
    orders = decide_bull_daytrade(_view({'005930': promoted}), [], {'005930': 1000})
    sells = [o for o in orders if o['action'] == 'SELL']
    assert len(sells) == 1 and '매입가 복귀' in sells[0]['reason']

    # 5일 경과 강제청산이 걸린다 (2일이 아니라 5일)
    old = dict(promoted, partial_sold_date=(date.today() - timedelta(days=5)).isoformat())
    orders = decide_bull_daytrade(_view({'005930': old}), [], {'005930': 1030})
    sells = [o for o in orders if o['action'] == 'SELL']
    assert len(sells) == 1 and '5일 경과' in sells[0]['reason']


def test_승격하지_않으면_2일에_잘린다():
    """반증 대조 — 플래그를 안 켠 채 분할익절만 지웠을 때 실제로 벌어지는 일."""
    stuck = _pos(1000, pyramided=True, partial=False,
                 entry=(date.today() - timedelta(days=2)).isoformat())
    orders = decide_bull_daytrade(_view({'005930': stuck}), [], {'005930': 1200})
    sells = [o for o in orders if o['action'] == 'SELL']
    assert len(sells) == 1 and '2일 경과' in sells[0]['reason'], \
        '+20%인데도 2일 강제청산이다 — 플래그를 안 켜면 이렇게 된다'


# ---------- ② 불타기 ----------

def _pyramid(sim, cands, prices, monkeypatch):
    monkeypatch.setattr(ride, 'log_funnel', lambda *a, **k: None)
    return BullRideSimulator._pyramid(sim, cands, prices)


def test_불타기는_보유량의_50퍼센트를_더_산다(monkeypatch):
    pf = {'005930': _pos(1000, qty=10)}
    sim = _Sim(pf)
    n = _pyramid(sim, [_cand('005930')], {'005930': 1050}, monkeypatch)
    assert n == 1
    assert pf['005930']['quantity'] == 15, '50%가 안 더해졌다'
    assert pf['005930']['pyramided'] is True
    assert '불타기' in sim.bought[0]['reason']


def test_불타기는_평단을_올려_그_사이클에_분할익절이_안_걸린다(monkeypatch):
    """의도된 동작 — 불타기 직후 즉시 승격되면 라이딩이 한 사이클로 끝난다.

    100주@1000에 50주@1050을 더하면 평단 1016.67, pr이 +5.0%에서 +3.28%로 내려간다.
    """
    pf = {'005930': _pos(1000, qty=100)}
    sim = _Sim(pf)
    _pyramid(sim, [_cand('005930')], {'005930': 1050}, monkeypatch)
    avg = pf['005930']['avg_price']
    pr = (1050 - avg) / avg * 100
    assert 3.0 < pr < 3.6, f'평단 재계산이 예상과 다르다 (pr={pr:.2f}%)'
    orders = decide_bull_daytrade(_view(pf), [], {'005930': 1050})
    assert [o for o in orders if o.get('mark_partial')] == [], '불타기 직후에 승격됐다'


def test_불타기_거부_사유_네_갈래(monkeypatch):
    # profit_low — +5% 미달
    pf = {'A': _pos(1000, qty=10)}
    assert _pyramid(_Sim(pf), [_cand('A')], {'A': 1020}, monkeypatch) == 0
    assert pf['A'].get('pyramided') is False

    # already_pyramided — 1회만
    pf = {'B': _pos(1000, qty=10, pyramided=True)}
    sim = _Sim(pf)
    assert _pyramid(sim, [_cand('B')], {'B': 1050}, monkeypatch) == 0
    assert pf['B']['quantity'] == 10

    # no_inst — 기관·외인 둘 다 0 이하
    pf = {'C': _pos(1000, qty=10)}
    assert _pyramid(_Sim(pf), [_cand('C', orgn=0, frgn=-50)], {'C': 1050}, monkeypatch) == 0

    # over_cash_cap — 1회 추가매수가 현금의 15%를 넘는다
    pf = {'D': _pos(1000, qty=100)}
    assert _pyramid(_Sim(pf, cash=100_000), [_cand('D')], {'D': 1050}, monkeypatch) == 0


def test_불타기는_외인만_양수여도_걸린다(monkeypatch):
    """심4와 같은 조건 — 기관 OR 외인이다. AND로 바꾸면 발동이 더 줄어든다."""
    pf = {'005930': _pos(1000, qty=10)}
    assert _pyramid(_Sim(pf), [_cand('005930', orgn=0, frgn=500)],
                    {'005930': 1050}, monkeypatch) == 1


def test_후보에_없는_보유종목은_수급을_못_읽어_불타기하지_않는다(monkeypatch):
    """심4의 유니버스는 당일 상승률 상위 30이라 보유 종목이 후보에서 빠질 수 있다.
    그때 수급 미상을 0으로 읽어 불타기를 거른다 — 지어낸 값으로 사지 않는다."""
    pf = {'005930': _pos(1000, qty=10)}
    assert _pyramid(_Sim(pf), [], {'005930': 1050}, monkeypatch) == 0


# ---------- ② 심4-1 불변 + 등록 ----------

def test_심4_1_모듈_상수를_바꾸지_않았다():
    """심4-1은 실전 선택 심 계열이고 심10도 decide_bull_daytrade를 쓴다."""
    assert s41.ADX_MAX == 60.0
    assert s41.BREAKEVEN_STOP_PCT == 0.0
    assert s41.MAX_HOLDINGS == 5
    assert s41.POSITION_WEIGHT == 0.23


def test_불타기_파라미터가_심4와_같다():
    """심4 vs 심4-2가 청산 효과를 재려면 불타기가 같아야 한다."""
    from src.strategy.simulators.sim4_bull_momentum import BullMomentumSimulator as S4
    import inspect
    src = inspect.getsource(S4.run)
    assert 'profit_rate < 5.0' in src, '심4의 불타기 문턱이 바뀌었다'
    assert "quantity'] * 0.5" in src, '심4의 불타기 비율이 바뀌었다'
    assert "cash'] * 0.15" in src, '심4의 불타기 현금 상한이 바뀌었다'
    assert ride.PYRAMID_TRIGGER_PCT == 5.0
    assert ride.PYRAMID_ADD_RATIO == 0.5
    assert ride.PYRAMID_CASH_CAP == 0.15


def test_매니페스트에_실전_심으로_등록됐다():
    """2026-12-14 사용자 지시로 `tradeable: true`가 됐다. 그 전까지는 이 테스트가
    `is False`를 고정하고 있었다 — 관찰 심에서 실전으로 올리는 변경이 조용히
    일어나지 않게 막는 자리였고, 실제로 이 테스트가 승격을 잡아 세웠다.

    표본은 매도 3건뿐이다. 승격 근거가 쌓여서가 아니라 선택지를 열어두기 위한
    결정이고, 드롭다운에 오를 뿐 실제 운용은 `selected_sim`을 바꿔야 시작된다."""
    from src.strategy.registry import get_sim_registry
    reg = {s['id']: s for s in get_sim_registry(include_analyzers=True)}
    s = reg.get('sim4_2_bull_ride')
    assert s, '매니페스트에 없다'
    assert s['tradeable'] is True, (
        '실전 선택지에서 내리려면 매니페스트와 이 테스트를 같이 고칠 것 — '
        '한쪽만 바꾸면 드롭다운과 화이트리스트가 갈린다'
    )
    assert s['state_file'] == 'sim_bullride_state.json'
    assert s['csv_file'] == 'trade_history_sim_bullride.csv'
    # needs_buzz는 dict가 아니라 함수로 노출된다 — trade_loop의 '버즈 불필요 심'
    # 집합이 이걸로 파생되고, 그 집합이 곧 배포 목록이다.
    from src.strategy.registry import needs_buzz
    assert needs_buzz('sim4_2_bull_ride') is False, \
        '버즈가 필요하다고 읽히면 scraper.yml 소유가 되고 60초 루프에서 빠진다'


def test_결정로그에_entry가_남는다():
    """심4는 log_funnel에 buys=N만 넘겨 58거래일 전수에서 entry가 0건이었다.
    심4-2는 orders를 넘긴다 — 그 공백을 반복하지 않는다."""
    import inspect
    src = inspect.getsource(BullRideSimulator.run)
    assert "log_funnel('Sim4-2', candidates, funnel, orders)" in src, \
        'orders를 안 넘기면 매수가 결정로그에 entry로 안 남는다'
