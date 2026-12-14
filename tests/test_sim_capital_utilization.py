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

    2026-12-15: 0.19 → 0.23. **명목 상한(115%)과 실효 투입률은 다르다.** 실측에서
    만석·분할익절 0인데도 투입률이 76~81%였고, 종목별 비중이 18.8 / 17.9 / 17.4 /
    14.3 / 12.2처럼 **계단식으로 작아졌다**. 균등하게 깎였다면 NAV 분모 문제지만,
    계단이라는 건 주수 `int()` 내림이 범인이라는 뜻이다 — 현대모비스 1주 380,000원은
    목표 570,000원의 1.5주라 **1주(66.7%)밖에 못 산다.**

    같은 종목·같은 진입가로 비중만 바꿔 재생하면 0.19 → 78.5%, 0.23 → **90.0%**,
    0.26 → 90.4%(단 항상 4종목)였다. 0.23이 투입률을 올리면서 5종목을 대체로
    지키는 자리다.
    """
    assert weight * max_holdings >= 0.95, \
        f"{label}: 최대 투입률 {weight * max_holdings:.0%} (하한 95%)"


@pytest.mark.parametrize("label,weight,max_holdings", CAPS)
def test_over_100pct_is_deliberate_and_bounded(label, weight, max_holdings):
    """100% 초과는 **의도된 선택**이지만 무제한은 아니다.

    예전 이 테스트는 `<= 1.0`이었고 근거는 "100%를 넘으면 마지막 매수가 현금
    부족으로 조용히 실패한다"였다. 2026-12-15에 투입률을 올리기로 하면서 그 사건을
    받아들였지만, **근거 자체는 여전히 옳다** — 그래서 둘을 같이 했다:
      ① 침묵을 없앴다. `_apply`가 `buy()`의 False를 로그로 남긴다
         (`test_buy_failure_is_not_silent`가 고정한다).
      ② 상한을 열되 선을 둔다. 0.26은 실측 재생에서 **항상 4종목**이 됐다 —
         분산이 하나 줄고 투입률은 0.23과 같다(90.4% vs 90.0%). 이득 없이
         종목 수만 잃는 구간이므로 그 앞에서 끊는다.
    """
    cap = weight * max_holdings
    assert cap <= 1.20, (
        f"{label}: 최대 투입률 {cap:.0%} — 1.20을 넘으면 막내 한 칸이 아니라 "
        f"두 칸이 잘린다. 투입률은 더 안 오르고 분산만 줄어든다"
    )


def test_buy_failure_is_not_silent(tmp_path, capsys):
    """현금 부족 매수가 흔적 없이 사라지지 않는다.

    비중 합이 100%를 넘는 한 막내 매수는 떨어질 수 있다. 그때 `buy()`는 False만
    돌려주고 `_apply`가 그걸 버리면, 로그에는 **주문도 체결도 없어** "신호가 없어
    안 샀다"와 같은 모양이 된다."""
    s = _sim(tmp_path, cash=100_000)
    orders = [{'action': 'BUY', 'code': 'X', 'name': 'X', 'price': 1_000,
               'quantity': 500, 'reason': '테스트'}]       # 50만 필요 / 현금 10만

    s._apply(orders, {'X': 1_000})

    assert 'X' not in s.state['portfolio'], '현금이 모자란데 샀다'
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
    만든다. 현금 판정은 `buy()`에서 일어나고, 비중 합이 100%를 넘으면 거기서
    막내가 잘린다. 두 수를 한 자리에서 보여주지 않으면 "5종목 주문"과
    "5종목 체결"이 같은 말로 읽힌다."""
    buys = [o for o in orders if o['action'] == 'BUY']
    intended = sum(o['quantity'] * o['price'] for o in buys)
    s = _sim(tmp_path)
    s._apply(orders, prices)
    actual = sum(p['avg_price'] * p['quantity'] for p in s.state['portfolio'].values())
    return buys, intended, actual, s.state['portfolio']


def test_sim4_1_orders_115pct_and_loses_the_last_slot(tmp_path):
    """2026-12-15 비중 0.23의 **대가**를 고정한다.

    0.23 × 5 = 115%라 주문은 5종목어치 나가지만 현금은 4종목까지만 닿는다.
    실제 투입 92%는 예전 0.19의 명목 95%보다 낮다 — 그런데도 0.23을 고른 이유는
    **명목이 아니라 실측 때문**이다. 같은 종목·같은 진입가 재생에서 0.19의 실측
    투입률이 78.5%였고 0.23은 90.0%였다. 이 테스트의 균일가 후보(전부 1,000원)는
    주수 내림이 0이라 명목과 실측이 같아지는 **가장 유리한 경우**이고, 그래서
    여기서는 0.19가 더 좋아 보인다. 실제 유니버스에는 38만원짜리가 섞인다.
    """
    cands = _momentum_candidates(10)
    prices = {c['code']: 1_000 for c in cands}
    orders = decide_bull_daytrade(_view(), cands, prices)

    buys, intended, actual, pf = _intended_vs_actual(tmp_path, orders, prices)

    assert len(buys) == sim4_bull_daytrading.MAX_HOLDINGS, '주문은 5종목어치 나간다'
    assert intended / NAV == pytest.approx(1.15, abs=0.01)
    assert len(pf) == sim4_bull_daytrading.MAX_HOLDINGS - 1, '막내 한 칸이 잘린다'
    assert actual / NAV == pytest.approx(0.92, abs=0.01)


def test_sim5_orders_115pct_and_loses_the_last_slot(tmp_path):
    """심5도 같다 — 사이징이 전 심 통일이므로 대가도 통일이다."""
    cands = _range_candidates(10)
    prices = {c['code']: 1_000 for c in cands}
    orders = decide_sideways(_view(), cands, prices, allow_entry=True)

    buys, intended, actual, pf = _intended_vs_actual(tmp_path, orders, prices)

    assert len(buys) == sim5_sideways_swing.MAX_HOLDINGS
    assert intended / NAV == pytest.approx(1.15, abs=0.01)
    assert len(pf) == sim5_sideways_swing.MAX_HOLDINGS - 1
    assert actual / NAV == pytest.approx(0.92, abs=0.01)
