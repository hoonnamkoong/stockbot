"""[자본 활용률] 심의 사이징이 예수금을 구조적으로 놀리지 않는지 검증.

배경(2026-07-23): 라이브 실측에서 Sim3 5.7% / Sim5 5.0% / Sim4 63.3% / Sim7 47.9%로
투입률이 낮았고, 원인은 전략 신호가 아니라 사이징 구조였다.
  A. MAX_HOLDINGS × 종목당 비중이 100%에 한참 못 미침 (Sim3 30%, Sim4 62.5%, Sim5 40%)
[2026-08-15] 6종목 × 15% = 90% → **5종목 × 19% = 95%**로 조정. 버퍼를 10%에서
5%로 줄이고 종목 수를 하나 줄여 건당 비중을 키웠다. 정수 절사 손실이 비싼
주식에서 커지는데(45,050원 주식은 목표의 93.5%만 사용) 종목당 금액이 크면
그 손실 비율이 줄어든다.
  B. Sim7만 분모가 '잔여 현금'이라 매수마다 복리로 감쇠 (5번째 픽 = 첫 픽의 60%)
  C. 분모가 initial_cash 고정이라 수익금이 영구 유휴 현금으로 남음
여기서 A/B/C의 재발을 각각 잠근다. (B는 2026-08-31 심7 제거와 함께 그 회귀
테스트도 같이 정리됐다 — 대상 코드가 없다.)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from src.strategy.simulators import (
    sim3_risk,
    sim4_bull_daytrading,
    sim4_bull_momentum,
    sim1_psych,
    sim5_sideways_swing,
)
from src.strategy.simulators.sim4_bull_daytrading import decide_bull_daytrade
from src.strategy.simulators.sim5_sideways_swing import SidewaysSwingSimulator, decide_sideways

NAV = 3_000_000


def _sim(tmp_path, cls=SidewaysSwingSimulator, cash=NAV, portfolio=None):
    s = cls(initial_cash=NAV)
    s.state_file = str(tmp_path / "s.json")
    s.csv_file = str(tmp_path / "s.csv")
    s.log_file = str(tmp_path / "s.log")
    s.state = {'initial_cash': NAV, 'cash': cash, 'invested': 0, 'portfolio': portfolio or {},
               'peak_nav': NAV, 'total_fees': 0, 'history': [NAV], 'daily_trades': [],
               'cooldown_codes': {}}
    return s


def _view(portfolio=None, cash=NAV, nav=NAV):
    return {'portfolio': portfolio or {}, 'cash': cash, 'initial_cash': NAV, 'nav': nav,
            'cooldown_codes': {}}


# ---------------------------------------------------------------- 원인 A: 상한
# (종목당 비중 × 최대 보유수)가 90% 수준이어야 한다. 미달이면 남은 예수금은 영원히 못 쓴다.
CAPS = [
    ("Sim1 심리괴리", sim1_psych.POSITION_WEIGHT, sim1_psych.MAX_HOLDINGS),
    ("Sim3 가치페어", sim3_risk.SmartRiskSimulator.POSITION_WEIGHT, sim3_risk.SmartRiskSimulator.MAX_HOLDINGS),
    ("Sim4 상승모멘텀", sim4_bull_momentum.BullMomentumSimulator.POSITION_WEIGHT,
     sim4_bull_momentum.BullMomentumSimulator.MAX_HOLDINGS),
    ("Sim4-1 단타", sim4_bull_daytrading.POSITION_WEIGHT, sim4_bull_daytrading.MAX_HOLDINGS),
    ("Sim5 레인지", sim5_sideways_swing.POSITION_WEIGHT, sim5_sideways_swing.MAX_HOLDINGS),
    # 심6은 2026-10-01 GTAA-KR5(5자산×20%=100%, 신호 아래면 현금성 ETF)로 바뀌어
    # 이 상한 모형(종목당 비중×최대 보유)에 맞지 않는다 — test_sim6_gtaa.py가 본다.
]


@pytest.mark.parametrize("label,weight,max_holdings", CAPS)
def test_max_deployment_reaches_95pct(label, weight, max_holdings):
    """상한이 95% 미만이면 그만큼 예수금이 구조적으로 잠긴다.

    2026-12-15: 0.19 → **0.20**. 95%는 "다 쓴다"는 뜻이 아니었다 — 주수가 `int()`
    내림이라 비싼 종목일수록 목표의 일부만 산다. 실측 만석 스냅샷의 종목별 비중이
    18.8 / 17.9 / 17.4 / 14.3 / 12.2처럼 **계단식**인 게 그 모양이다. 균등하게
    깎였다면 NAV 분모 문제지만, 계단이라는 건 내림이 범인이라는 뜻이다 —
    현대모비스 1주 380,000원은 목표 570,000원의 1.5주라 **1주(66.7%)밖에 못 산다.**

    같은 날 같은 종목을 비중만 바꿔 재생하면(실측 BUY 체결가 765건 복원추출,
    NAV 600만 · 5칸 · 4,000회) 이렇게 갈린다:

        비중   투입률   종목수   막내 비중   최대/최소
        0.19    93.5%    5.00      18.0%       1.03x
        0.20    98.3%    5.00      19.1%       1.04x   ← 채택
        0.21    99.6%    5.00      16.8%       1.26x
        0.23    99.6%    5.00       9.2%       2.64x

    0.21 이상은 투입률이 더 안 오르는데(실전은 `DEPOSIT_SAFETY_RATIO` 때문에
    천장이 99%다) 막내만 쪼그라든다. 0.20은 합이 정확히 100%라 그 자리에서
    멈춘다.
    """
    assert weight * max_holdings >= 0.95, \
        f"{label}: 최대 투입률 {weight * max_holdings:.0%} (하한 95%)"


@pytest.mark.parametrize("label,weight,max_holdings", CAPS)
def test_over_100pct_buys_nothing_extra(label, weight, max_holdings):
    """100%를 넘겨도 투입률은 안 오르고 막내만 쪼그라든다.

    `buy()`가 모자란 칸을 현금에 맞춰 줄이므로 100% 초과가 **깨지지는 않는다** —
    예전처럼 막내가 통째로 잘리지 않는다. 그래서 이 상한의 근거가 "깨진다"에서
    "**이득이 없다**"로 바뀌었다.

    실측 재생에서 0.21과 0.23은 투입률이 99.6%로 **같은데**, 막내 비중은 16.8% 대
    9.2%이고 최대/최소는 1.26배 대 2.64배였다. 합이 커질수록 앞 칸이 현금을
    먼저 먹고 막내가 그 나머지를 받는다. 5종목 분산이라고 부를 수 없게 되는
    지점이 있고, 실전 투입률 천장은 `DEPOSIT_SAFETY_RATIO`(0.99) 때문에 어차피
    99%다 — 넘길 이유가 없다.
    """
    cap = weight * max_holdings
    assert cap <= 1.0, (
        f"{label}: 최대 투입률 {cap:.0%} — 100%를 넘어도 투입률은 안 오르고"
        f"(실전 천장 99%) 막내 비중만 줄어 분산이 깨진다"
    )


def test_shortfall_shrinks_instead_of_vanishing(tmp_path, capsys):
    """현금이 모자라면 **살 수 있는 만큼으로 줄여서** 산다 — 통째로 버리지 않는다.

    예전에는 `buy()`가 False만 돌려주고 끝이라 그 칸이 통째로 비었다. 비중 합이
    100%인 지금도 수수료와 주수 내림 때문에 막내가 몇 원 모자랄 수 있는데,
    거기서 칸 하나를 통째로 버리면 종목 수와 투입률을 한꺼번에 잃는다."""
    s = _sim(tmp_path, cash=100_000)
    orders = [{'action': 'BUY', 'code': 'X', 'name': 'X', 'price': 1_000,
               'quantity': 500, 'reason': '테스트'}]       # 50만 필요 / 현금 10만

    s._apply(orders, {'X': 1_000})

    assert 'X' in s.state['portfolio'], '줄여서라도 샀어야 한다'
    bought = s.state['portfolio']['X']['quantity']
    assert bought == 99, f'현금 10만에 들어갈 최대 주수는 99주인데 {bought}주를 샀다'
    assert s.state['cash'] >= 0, f"현금이 음수다: {s.state['cash']}"
    out = capsys.readouterr().out
    assert '축소' in out and '99' in out, f'축소가 로그에 없다: {out!r}'


def test_buy_failure_is_not_silent(tmp_path, capsys):
    """1주도 못 사는 경우는 여전히 불발이고, 흔적 없이 사라지지 않는다.

    `buy()`가 False를 돌려주고 `_apply`가 그걸 버리면 로그에는 **주문도 체결도
    없어** "신호가 없어 안 샀다"와 같은 모양이 된다. 둘은 고칠 곳이 다르다 —
    전자는 예산, 후자는 전략이다."""
    s = _sim(tmp_path, cash=500)
    orders = [{'action': 'BUY', 'code': 'X', 'name': 'X', 'price': 1_000,
               'quantity': 500, 'reason': '테스트'}]       # 1주도 못 산다

    s._apply(orders, {'X': 1_000})

    assert 'X' not in s.state['portfolio'], '1주도 못 사는데 샀다'
    out = capsys.readouterr().out
    assert 'X' in out and '불발' in out, f'매수 실패가 로그에 없다: {out!r}'


# ---------------------------------------------------------------- 원인 C: NAV 분모
def test_calc_nav_counts_holdings_at_market_price(tmp_path):
    s = _sim(tmp_path, cash=1_000_000,
             portfolio={'005930': {'name': 'T', 'quantity': 10, 'avg_price': 100_000}})
    assert s.calc_nav({'005930': 120_000}) == 2_200_000


def test_calc_nav_falls_back_to_avg_price_when_quote_missing(tmp_path):
    """현재가 조회 실패를 0으로 처리하면 NAV가 꺼져 사이징이 쪼그라든다 → 취득원가로 폴백."""
    s = _sim(tmp_path, cash=1_000_000,
             portfolio={'005930': {'name': 'T', 'quantity': 10, 'avg_price': 100_000}})
    assert s.calc_nav({}) == 2_000_000


def test_view_exposes_nav(tmp_path):
    s = _sim(tmp_path, cash=1_000_000,
             portfolio={'005930': {'name': 'T', 'quantity': 10, 'avg_price': 100_000}})
    assert s._view({'005930': 120_000})['nav'] == 2_200_000


def test_sizing_grows_with_profit():
    """수익으로 NAV가 커지면 종목당 매수 금액도 같이 커져야 한다(수익금 재투자)."""
    base = decide_bull_daytrade(_view(nav=3_000_000), _momentum_candidates(1), {'C0': 1_000})
    grown = decide_bull_daytrade(_view(nav=6_000_000), _momentum_candidates(1), {'C0': 1_000})
    assert grown[0]['quantity'] == 2 * base[0]['quantity']


# ---------------------------------------------------------------- 실제 투입률
def _momentum_candidates(n):
    """Sim4-1/Sim4 진입 조건(기간모멘텀 5~40%, ADX 20~60, 당일상승, 수급, 유동성)을 모두 만족.

    970→1100(기간변동 +13.4%)에 잔파도를 줘서 ADX(37.1)를 상한(60) 아래로 유지한다
    (2026-08-05 ADX 상한 도입 — 단조상승은 ADX=100이라 이제 거부된다)."""
    # 이력 계약: 직전 4개 종가 + 현재가 1100 = 5값. ADX 37.1(하한 +17.1, 상한 -22.9), 기간 +13.4%.
    return [{'code': f'C{i}', 'name': f'종목{i}', 'price': 1_100, 'amount': 5_000_000_000,
             'price_history': [{'date': f'202011{10 + k:02d}', 'close': c}
                               for k, c in enumerate([970, 920, 1010, 950])],
             'change_rate': '+3.0%',
             'orgn_fake_ntby_qty': 100, 'frgn_fake_ntby_qty': 0, 'tick_power': 130.0}
            for i in range(n)]


def _range_candidates(n):
    """Sim5 진입 조건(20일 채널폭>=8%, 저점 +3% 이내, 당일 급락 아님, RSI2<15)을 모두 만족."""
    return [{'code': f'R{i}', 'name': f'레인지{i}', 'price': 1_000, 'amount': 5_000_000_000,
             'price_history': [{'date': f'202010{j + 1:02d}', 'close': c} for j, c in enumerate(
                 [1000, 1020, 1040, 1060, 1080, 1100, 1050, 1030, 1010, 1000,
                  1040, 1080, 1100, 1090, 1070, 1060, 1040, 1025, 1010, 1000])],
             'change_rate': '+0.5%'}
            for i in range(n)]


def _intended_vs_actual(tmp_path, orders, prices):
    """주문 의도와 실제 체결을 나눠 잰다.

    `decide_*`는 **현금을 보지 않는다** — 보유 칸만 세고 목표 금액대로 주문을
    만든다. 현금 판정은 `buy()`에서 일어나고, 모자라면 거기서 주수가 줄어든다.
    두 수를 한 자리에서 보여주지 않으면 "5종목 주문"과 "5종목 체결"이, 또
    "목표 금액"과 "실제 투입"이 같은 말로 읽힌다."""
    buys = [o for o in orders if o['action'] == 'BUY']
    intended = sum(o['quantity'] * o['price'] for o in buys)
    s = _sim(tmp_path)
    s._apply(orders, prices)
    actual = sum(p['avg_price'] * p['quantity'] for p in s.state['portfolio'].values())
    return buys, intended, actual, s.state['portfolio']


def test_sim4_1_fills_every_slot_near_100pct(tmp_path):
    """2026-12-15 비중 0.20의 결과를 고정한다 — 5칸을 다 채우고 100%에 붙는다.

    0.20 × 5 = 100%라 주문은 정확히 NAV만큼 나간다. 이 픽스처는 후보가 1,100원이라
    주수 내림(545.45 → 545주)이 0.08%를 남기고, 그게 수수료 0.015%보다 커서
    **축소가 아예 안 일어난다** — 다섯 칸이 전부 목표 주수를 채운다. 1,000원
    후보를 쓰는 심5 쪽에서 비로소 막내가 수수료만큼 줄어든다.

    직전 0.23은 같은 재생에서 투입률이 같으면서 막내 비중만 9%로 쪼그라들었다
    (최대/최소 2.64배). 균일가 후보(전부 1,000원)는 주수 내림이 0이라 명목과
    실측이 같아지는 **가장 유리한 경우**다 — 실제 유니버스에는 38만원짜리가
    섞이고, 거기서는 어느 비중이든 실측이 명목보다 낮게 나온다.
    """
    cands = _momentum_candidates(10)
    prices = {c['code']: 1_000 for c in cands}
    orders = decide_bull_daytrade(_view(), cands, prices)

    buys, intended, actual, pf = _intended_vs_actual(tmp_path, orders, prices)

    assert len(buys) == sim4_bull_daytrading.MAX_HOLDINGS, '주문은 5종목어치 나간다'
    assert intended / NAV == pytest.approx(1.00, abs=0.01)
    assert len(pf) == sim4_bull_daytrading.MAX_HOLDINGS, '다섯 칸이 다 찬다'
    assert actual / NAV == pytest.approx(1.00, abs=0.01)
    expect = int(NAV * sim4_bull_daytrading.POSITION_WEIGHT / 1_100)
    qtys = [v['quantity'] for v in pf.values()]
    assert qtys == [expect] * sim4_bull_daytrading.MAX_HOLDINGS, \
        f'다섯 칸 모두 {expect}주를 채워야 한다: {qtys}'


def test_sim5_fills_every_slot_near_100pct(tmp_path):
    """심5는 1,000원 후보라 **막내가 실제로 줄어든다** — 거기까지 고정한다.

    600주 × 1,000원 = 60만이 정확히 NAV의 20%인데 매수 수수료가 그 위에 붙으므로,
    앞 네 칸을 목표대로 사고 나면 막내 몫이 수수료 누적만큼 모자란다. 예전 같으면
    그 칸이 통째로 비어 4종목 · 80%가 됐다."""
    cands = _range_candidates(10)
    prices = {c['code']: 1_000 for c in cands}
    orders = decide_sideways(_view(), cands, prices, allow_entry=True)

    buys, intended, actual, pf = _intended_vs_actual(tmp_path, orders, prices)

    assert len(buys) == sim5_sideways_swing.MAX_HOLDINGS
    assert intended / NAV == pytest.approx(1.00, abs=0.01)
    assert len(pf) == sim5_sideways_swing.MAX_HOLDINGS, '다섯 칸이 다 찬다'
    assert actual / NAV == pytest.approx(1.00, abs=0.01)

    qtys = sorted(v['quantity'] for v in pf.values())
    target = int(NAV * sim5_sideways_swing.POSITION_WEIGHT / 1_000)
    assert qtys[1:] == [target] * (sim5_sideways_swing.MAX_HOLDINGS - 1), \
        f'앞 네 칸은 목표({target}주)대로 사야 한다: {qtys}'
    assert 0 < qtys[0] < target, f'막내가 수수료만큼 줄어야 한다: {qtys}'
