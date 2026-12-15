"""심4-1이 왜 안 사는지를 심 스스로 말하게 만든다.

2026-08-14: 전날 고친 체결강도 게이트는 먹었다 — 유니버스 30종목 중 25~27개가
통과했다. 그런데 실전 계좌는 하루 종일 `sim4_bull_daytrading: 주문 없음`이었다.
어제 고친 건 필요조건이었지 충분조건이 아니었다.

문제는 뒤 게이트 다섯이 **한 `if`로 묶여 있었다는 것**이다:

    if (5.0 <= period_change <= 40.0 and daily_change > 0 and 20.0 <= adx < ADX_MAX
            and _validate_tick(stock, 120.0, outage=tick_outage) and has_inst):

통과하지 못하면 무엇 때문인지 알 수 없다. 이 심은 실전 계좌가 실제로 돌리는
심이라 여기서 못 사면 그날 매매가 통째로 없는데, 로그에는 "주문 없음" 한 줄만
남았다. 조건을 쪼개서 센다 — 추측으로 임계값을 만지기 전에.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.strategy.simulators.sim4_bull_daytrading import decide_bull_daytrade

BIG = 5_000_000_000
# ADX가 20~60 안이어야 한다. 완전 단조 상승은 ADX 100이라 상한(60)에 걸린다 —
# 픽스처를 단조로 만들면 '진입 가능한 종목'을 못 만든다.
# 이력 계약 전환: 직전 4개 종가(이력) + 현재가(112) = 5값. 기간 +12%, ADX 42.9
# (하한 20까지 +22.9, 상한 ADX_MAX 60까지 -17.1).
RISING = [100, 108, 100, 108, 112]


def _view(nav=3_000_000):
    return {'nav': nav, 'portfolio': {}, 'cooldown_codes': {}}


def _stock(**kw):
    s = {'code': '005930', 'name': '테스트', 'price': RISING[-1], 'amount': BIG,
         'price_history': [{'date': f'202011{10 + i:02d}', 'close': c} for i, c in enumerate(RISING[:-1])],
         'change_rate': '+2.00%', 'tick_power': 150.0, 'orgn_fake_ntby_qty': 1000}
    s.update(kw)
    return s


def _run(stocks):
    funnel = []
    orders = decide_bull_daytrade(_view(), stocks, {}, funnel=funnel)
    return orders, funnel


def test_a_qualifying_stock_is_still_bought():
    """조건을 쪼개면서 진입 자체를 깨지 않았는지 먼저 고정한다."""
    orders, _ = _run([_stock()])

    assert [o['action'] for o in orders] == ['BUY']


def test_missing_supply_demand_is_named():
    """기관·외인 순매수가 없으면 여기서 죽는다. 예전엔 한 덩어리라 안 보였다."""
    _, funnel = _run([_stock(orgn_fake_ntby_qty=0, frgn_fake_ntby_qty=0)])

    assert funnel[0]['reason'] == 'no_inst'


def test_daily_down_is_named():
    _, funnel = _run([_stock(change_rate='-1.00%')])

    assert funnel[0]['reason'] == 'daily_down'


def test_tick_power_is_named():
    """체결강도 120 미만. 어제 고친 게이트가 실제로 여기서 걸리는지 본다."""
    _, funnel = _run([_stock(tick_power=50.0)])

    assert funnel[0]['reason'] == 'tick'


def test_period_change_is_named():
    """ADX는 통과하는데 기간 상승률이 상한(40%)을 넘는 경우. 이미 다 오른
    종목을 늦게 타는 걸 막는 조건이라, 여기서 얼마나 걸리는지가 중요하다."""
    # 직전 4개 [100,160,100,160] + 현재가 150: ADX 26.3(하한 +6.3), 기간 +50%(상한 40 초과)
    _, funnel = _run([_stock(price=150, price_history=[
        {'date': f'202011{10 + i:02d}', 'close': c} for i, c in enumerate([100, 160, 100, 160])])])

    assert funnel[0]['reason'] == 'period'
    assert funnel[0]['period'] > 40.0


def test_amount_and_price_gates_are_distinguished():
    """'거래대금 미달'과 '가격을 못 받았다'는 원인이 다르다."""
    _, funnel = _run([_stock(code='A', amount=1),
                      _stock(code='B', price=0)])

    reasons = {f['code']: f['reason'] for f in funnel}
    assert reasons['A'] == 'amount'
    assert reasons['B'] == 'no_price'


def test_funnel_is_optional():
    """백테스트 등 운영 밖 호출은 그대로 돈다."""
    orders = decide_bull_daytrade(_view(), [_stock()], {})

    assert [o['action'] for o in orders] == ['BUY']


# ── 이력 계약 전환(sparkline_price 폐기) ─────────────────────────────────
# 입력이 바뀐다: 예전엔 네이버 일봉 마지막 값(장중엔 전일에 멈춰 있을 수 있다)이 끝이었고,
# 이제는 직전 4개 종가 + **현재가**다. 진입은 현재가에서 체결되므로 의도된 변경이다.
# 픽스처 여유: 통과용 ADX 42.9(하한 20까지 +22.9, 상한 ADX_MAX 60까지 -17.1),
# 기간 +12%(범위 5~40).
from src.strategy.simulators import sim4_bull_daytrading as mod

PRIOR4 = [100, 108, 100, 108]
LIVE = 112


def _hist(closes, start=10):
    return [{'date': f'202011{start + i:02d}', 'close': c} for i, c in enumerate(closes)]


def _cand(**kw):
    s = {'code': '005930', 'name': '테스트', 'price': LIVE, 'amount': BIG,
         'price_history': _hist(PRIOR4), 'change_rate': '+2.00%',
         'tick_power': 150.0, 'orgn_fake_ntby_qty': 1000}
    s.update(kw)
    return s


def _spy(monkeypatch):
    adx_in, period_in = [], []
    real_adx, real_period = mod._adx, mod._period_change
    monkeypatch.setattr(mod, '_adx', lambda v: (adx_in.append(list(v)), real_adx(v))[1])
    monkeypatch.setattr(mod, '_period_change', lambda v: (period_in.append(list(v)), real_period(v))[1])
    return adx_in, period_in


def test_adx_input_is_prior_four_plus_live_price_shared(monkeypatch):
    """ADX·기간 두 소비자가 같은 5값(직전 4종가 + 현재가)을 받는다. 낡은 sparkline은 안 읽는다."""
    monkeypatch.setattr(mod.clock, 'date_compact', lambda *a: '20261128')
    adx_in, period_in = _spy(monkeypatch)
    # 오늘 행(미완성 봉)과 낡은 sparkline을 일부러 섞는다 — 둘 다 입력에 들어오면 안 된다.
    c = _cand(price_history=_hist(PRIOR4) + [{'date': '20261128', 'close': 999}],
              sparkline_price=[1, 2, 3, 4, 5])
    funnel = []
    orders = decide_bull_daytrade(_view(), [c], {}, funnel=funnel)

    assert adx_in == [PRIOR4 + [LIVE]]
    assert period_in == [PRIOR4 + [LIVE]]
    assert [o['action'] for o in orders] == ['BUY']


def test_missing_history_is_named_no_history():
    """이력이 없으면 'no_history'. 'adx_low'(전략 탈락)로 섞이면 안 된다."""
    c = _cand()
    del c['price_history']
    _, funnel = _run([c])

    assert funnel[0]['reason'] == 'no_history'


def test_short_history_is_named_no_history():
    """직전 종가가 3개뿐이면 4개를 지어내지 않는다."""
    _, funnel = _run([_cand(price_history=_hist(PRIOR4[:3]))])

    assert funnel[0]['reason'] == 'no_history'


def test_history_supplied_by_view_is_used(monkeypatch):
    """후보가 이력을 안 들고 있어도 view['price_history'] 공급분을 쓴다."""
    adx_in, _ = _spy(monkeypatch)
    c = _cand()
    del c['price_history']
    view = _view()
    view['price_history'] = {'005930': _hist(PRIOR4)}
    orders = decide_bull_daytrade(view, [c], {})

    assert adx_in == [PRIOR4 + [LIVE]]
    assert [o['action'] for o in orders] == ['BUY']


# ── 슬롯을 개수가 아니라 자본으로 센다 (2026-12-16) ──────────────────────────
#
# 2026-12-15 실전: 투입률 67.6%(보유원가 4,129,735 / 계좌가치 6,108,250)인데
# 깔때기는 `탈락: max_holdings 1`로 끝났다. 자본 환산 3.38슬롯에서 게이트가
# 걸린 것이다. `held = len(portfolio) - len(sold)`가 **종목 개수**를 세기
# 때문인데, 칸이 작아지는 경로가 셋이라 개수와 자본이 벌어진다 —
#   ① +5% 1차 분할익절로 수량이 반이 된 칸
#   ② 실전 지정가의 부분체결
#   ③ `int(target/price)` 내림 (89,200원짜리는 1주가 슬롯의 14%)
# 심4-1엔 보충 경로가 없으므로(`code in portfolio` → continue) 5칸이 찬 뒤
# 남은 예수금을 쓸 방법이 **구조적으로 없다**.

def _held(nav, portfolio):
    return {'nav': nav, 'portfolio': portfolio, 'cooldown_codes': {}}


def _pos(qty, avg):
    return {'quantity': qty, 'avg_price': avg, 'entry_date': '2099-01-01'}


def _run_with(portfolio, stocks, nav=3_000_000):
    """청산 분기를 타지 않도록 current_prices를 비워 둔다(cur<=0 → continue)."""
    funnel = []
    orders = decide_bull_daytrade(_held(nav, portfolio), stocks, {}, funnel=funnel)
    return orders, funnel


def test_반쪽_칸이_있으면_한_칸_더_산다():
    """슬롯목표 600,000. 온전한 4칸 + 분할익절로 반이 된 1칸 = 자본 4.5슬롯.

    개수로 세면 5칸이라 막히지만, 남은 자본이 반 칸이므로 더 살 수 있어야 한다.
    """
    pf = {f'00000{i}': _pos(6, 100_000) for i in range(1, 5)}
    pf['000005'] = _pos(3, 100_000)          # +5% 분할익절 뒤 반쪽
    pf['000005']['partial_sold'] = True

    orders, funnel = _run_with(pf, [_stock()])

    assert [o['action'] for o in orders] == ['BUY'], \
        f'자본 4.5슬롯인데 막혔다 — funnel={funnel}'


def test_온전한_다섯_칸이면_막힌다():
    """게이트의 **원래 의도**(집중도 상한)는 그대로 지켜져야 한다."""
    pf = {f'00000{i}': _pos(6, 100_000) for i in range(1, 6)}   # 정확히 5.0슬롯

    orders, funnel = _run_with(pf, [_stock()])

    assert orders == []
    assert funnel[0]['reason'] == 'max_holdings'


def test_불타기로_커진_칸은_자본만큼_센다():
    """심4-2는 같은 함수를 쓴다. 3슬롯짜리 한 칸을 1칸으로 세면 과투입된다.

    `min(1.0, ...)`로 칸당 상한을 두면 바로 이 경우가 깨진다 — 자본을 있는
    그대로 세야 한다.
    """
    pf = {'000001': _pos(18, 100_000),       # 1,800,000 = 3.0슬롯 (불타기)
          '000002': _pos(6, 100_000),
          '000003': _pos(6, 100_000)}        # 합 5.0슬롯

    orders, _ = _run_with(pf, [_stock()])

    assert orders == [], '자본 5.0슬롯인데 더 샀다 — 칸당 상한을 두면 이렇게 깨진다'


def test_종목_수_하드캡이_과분산을_막는다():
    """자본이 남아도 이름이 너무 늘면 끊는다. 부분체결이 반복될 때의 방어선."""
    from src.strategy.simulators.sim4_bull_daytrading import MAX_NAMES
    pf = {f'{i:06d}': _pos(1, 60_000) for i in range(1, MAX_NAMES + 1)}  # 칸당 0.1슬롯

    orders, funnel = _run_with(pf, [_stock()])

    assert orders == [], f'자본은 {MAX_NAMES * 0.1}슬롯뿐이지만 종목 수에서 끊어야 한다'
    assert funnel[0]['reason'] == 'max_holdings'


def test_부스러기로는_칸을_안_열고_반칸이면_연다():
    """`MIN_NEW_SLOT`의 양쪽을 한 자리에서 고정한다.

    "부스러기로 칸을 열지 않는다"는 이미
    `test_sim_capital_utilization.py::test_sim4_1_fills_every_slot_near_100pct`가
    1,100원 픽스처로 지킨다(주수 내림 잔여 0.4%에서 6번째 칸이 안 생겨야 한다).
    여기서 겹치지 않게 잡는 것은 **반대쪽** — 잔여가 문턱을 넘으면 실제로 열리는가.
    문턱이 없으면 앞 테스트가, 문턱이 1.0이면 이 테스트가 깨진다.
    """
    from src.strategy.simulators.sim4_bull_daytrading import MIN_NEW_SLOT
    assert MIN_NEW_SLOT == 0.5

    # 슬롯목표 600,000. 잔여 0.4슬롯(240,000) → 문턱 미달 → 안 연다.
    tight = {f'00000{i}': _pos(6, 100_000) for i in range(1, 5)}
    tight['000005'] = _pos(6, 60_000)        # 360,000 = 0.6슬롯 → 합 4.6슬롯
    assert _run_with(tight, [_stock()])[0] == [], '잔여 0.4슬롯에서 칸을 열었다'

    # 잔여 0.6슬롯(360,000) → 문턱 통과 → 연다.
    loose = {f'00000{i}': _pos(6, 100_000) for i in range(1, 5)}
    loose['000005'] = _pos(4, 60_000)        # 240,000 = 0.4슬롯 → 합 4.4슬롯
    assert [o['action'] for o in _run_with(loose, [_stock()])[0]] == ['BUY'], \
        '잔여 0.6슬롯인데 안 열었다'
