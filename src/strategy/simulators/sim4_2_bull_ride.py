"""[Sim 4-2] 상승 라이딩형 — 심4의 불타기 + 심4-1의 청산.

2026-12-10 측정(`docs/superpowers/specs/2026-12-10-sim4-exit-shadow-logging.md`)에서
두 심의 **알파 출처가 정반대**로 나와 만들었다. 측정창 09-22~12-09, 벤치마크 −12.10%:

    심4   산 종목 원시 2일 +1.14% → 실제 ROI −0.30%  (청산이 −1.44%p 깎는다)
    심4-1 산 종목 원시 2일 +0.39% → 실제 ROI +1.49%  (청산이 +1.10%p 번다)

즉 심4는 **좋은 종목을 사고 청산에서 날리고**, 심4-1은 **나쁜 종목을 사고 청산으로
번다**. 그런데 두 심의 **신규 진입 조건은 실질적으로 동일하다**(같은 유니버스·같은
amount 30억·같은 ADX 20~60·같은 period 5~40%·같은 체결강도 120·같은 수급·같은
사이징 0.19×5). 60건 중 56건이 같은 종목·같은 날 겹쳤다.

**그래서 심4의 고유분은 불타기 하나다.** 이 심은 그 하나를 심4-1의 청산에 붙인다.

    심4 vs 심4-2  → 진입·불타기가 같으므로 **청산 규칙 효과**
    심4-1 vs 심4-2 → 진입·청산이 같으므로 **불타기 효과**

두 비교가 같은 창에서 동시에 나온다.

## 불타기와 1차 분할익절이 같은 +5%에서 충돌한다

심4는 +5%에서 보유량의 50%를 **더 사고**, 심4-1은 +5%에서 절반을 **판다**.
해소: **불타기한 종목은 1차 분할익절을 팔지 않고 2단계로만 승격한다**(라이딩 모드).

`partial_sold` 플래그는 심4-1 청산의 단계 스위치다. 1단계는 2일 강제·−3% 손절·
+5% 분할익절뿐이고, +10% 2차·매입가 복귀 손절·5일 강제는 **2단계에만 있다**.
그래서 분할익절 주문을 그냥 **지우면 플래그가 안 켜져 종목이 영원히 1단계에 갇히고
2일에 잘린다** — 라이딩이 아니라 조기청산이 된다. 지우는 대신 플래그만 켠다.

승격의 실제 효과:
  · 전량 보유 유지 (절반 안 팔린다) → 상승분을 다 받는다
  · 익절 목표가 +5%에서 **+10% 전량**으로 올라간다
  · 손절선이 −3%에서 **0%(매입가 복귀)**로 **조여진다** — 이미 +5%를 찍은 종목이니
    본전을 지키는 쪽이 맞다
  · 강제청산이 2일에서 **5일(승격 시점부터)**로 늘어난다

⚠ `partial_sold=True`인데 실제로는 **안 팔았다.** 이름이 거짓이 되는 자리이고,
이 심에서만 그렇다. 심4-1·심10은 영향받지 않는다(이 파일은 그 모듈을 수정하지 않고
`decide_bull_daytrade`를 호출만 한다).

## 불타기가 청산보다 먼저 돌아야 한다

불타기로 평단가가 오르면 `pr`이 내려간다 — 100주@100에 50주@105를 더하면 평단
101.67, `pr`이 +5.0%에서 +3.28%로 떨어진다. 그래서 **불타기 직후에는 분할익절이
안 걸리고**, 가격이 더 올라야 승격된다. 의도된 동작이다(불타기 후 즉시 승격 방지).

순서를 뒤집으면 +5%에서 절반이 먼저 팔리고 그 뒤 불타기가 걸려 **같은 사이클에
팔고 사는** 꼴이 된다. 심4도 청산→불타기 순서지만 심4의 청산은 트레일링·ATR이라
+5%와 무관하다. 이 심은 청산이 +5%를 보므로 순서가 뒤집힌다.

2026-12-14 `tradeable: true` — **실전 선택지에 올랐다.** 표본은 매도 3건뿐이고
승격 근거가 쌓여서가 아니라 선택지를 열어두기 위한 사용자 결정이다. 드롭다운에
오를 뿐이고 실제 운용은 `selected_sim`을 이 심으로 바꿔야 시작된다 — 그때부터
이 파일은 **돈 경로**이고, 특히 `_ride_filter`가 매도 주문을 지우는 자리라
플래그만 켜고 주문을 지운다는 전제가 깨지면 실제로 안 팔린다.
"""
from .base_simulator import (BaseSimulator, DEFAULT_INITIAL_CASH, get_kst_date,
                             log_funnel)
from .sim4_bull_daytrading import decide_bull_daytrade

# 불타기 파라미터 — 심4(`sim4_bull_momentum.py`)와 같은 값을 쓴다. 여기서 바꾸면
# "심4의 불타기"가 아니게 되고 심4 vs 심4-2 비교가 청산 효과를 못 재게 된다.
PYRAMID_TRIGGER_PCT = 5.0    # 이 수익률 이상에서 추가매수
PYRAMID_ADD_RATIO = 0.5      # 보유 수량의 50%
PYRAMID_CASH_CAP = 0.15      # 1회 추가매수가 현금의 15%를 넘지 않는다


def _fn(funnel, code, reason, **vals):
    """왜 불타기 안 했는지 한 줄 남긴다(심4와 같은 방식)."""
    funnel.append({'code': code, 'reason': reason, **vals})


class BullRideSimulator(BaseSimulator):
    """
    [Sim 4-2] 상승 라이딩형 (Bull-Momentum Ride)
    - 진입: Sim4·Sim4-1과 동일 (상승률 상위 유니버스, ADX+수급+모멘텀 필터)
    - 불타기: Sim4와 동일 (+5% & 기관/외인 순매수 양수 → 보유량 50% 추가, 1회)
    - 청산: Sim4-1과 동일. 단 불타기한 종목은 1차 분할익절을 **팔지 않고**
            2단계로 승격한다(+10% 전량 / 매입가 복귀 손절 / 5일 강제).
    """

    def __init__(self, initial_cash=DEFAULT_INITIAL_CASH):
        super().__init__("BullRide", initial_cash)

    def get_universe(self):
        """코스피 당일 상승률 상위 30개 종목 (Sim4·Sim4-1과 동일)."""
        try:
            from src.trade.kis_data_provider import KISDataProvider
            return KISDataProvider().get_fluctuation_rank(market='0001', sort='0', limit=30)
        except Exception:
            return None

    def _pyramid(self, candidates, current_prices):
        """심4의 불타기. 보유 종목이 모집단이라 진입 깔때기와 장부를 나눈다."""
        candidate_map = {s['code']: s for s in candidates if s.get('code')}
        pyr, bought = [], 0
        for code in list(self.state['portfolio'].keys()):
            p_item = self.state['portfolio'][code]
            cur = current_prices.get(code, 0)
            if cur <= 0:
                _fn(pyr, code, 'no_price'); continue
            avg = p_item.get('avg_price', 0)
            if avg <= 0:
                _fn(pyr, code, 'no_avg_price'); continue
            profit_rate = (cur - avg) / avg * 100
            stock = candidate_map.get(code, {})
            orgn = stock.get('orgn_fake_ntby_qty', 0)
            frgn = stock.get('frgn_fake_ntby_qty', 0)
            if profit_rate < PYRAMID_TRIGGER_PCT:
                _fn(pyr, code, 'profit_low', profit=profit_rate); continue
            if p_item.get('pyramided', False):
                _fn(pyr, code, 'already_pyramided'); continue
            if not (orgn > 0 or frgn > 0):
                _fn(pyr, code, 'no_inst', orgn=orgn, frgn=frgn); continue
            add_qty = int(p_item['quantity'] * PYRAMID_ADD_RATIO)
            if add_qty <= 0:
                _fn(pyr, code, 'qty_zero', held=p_item['quantity']); continue
            cost = add_qty * cur
            if cost > self.state['cash'] * PYRAMID_CASH_CAP:
                _fn(pyr, code, 'over_cash_cap', cost=cost, cash=self.state['cash']); continue
            if self.buy(code, p_item.get('name', code), cur, add_qty,
                        reason=f"[라이딩] 불타기 50% (기관{orgn:+,}/외인{frgn:+,})"):
                bought += 1
                self.state['portfolio'][code]['pyramided'] = True
            else:
                _fn(pyr, code, 'insufficient_cash', need=cost, cash=self.state.get('cash', 0))
        log_funnel('라이딩-불타기', list(self.state['portfolio'].keys()), pyr, buys=bought)
        return bought

    def _ride_filter(self, orders):
        """불타기한 종목의 1차 분할익절을 **매도 없이 2단계 승격**으로 바꾼다.

        주문을 지우기만 하면 `partial_sold`가 안 켜져 종목이 1단계에 갇힌다
        (모듈 독스트링 참고). 그래서 여기서 플래그를 직접 세운다.
        """
        kept, promoted = [], []
        for o in orders:
            if not o.get('mark_partial'):
                kept.append(o); continue
            p = self.state['portfolio'].get(o['code'])
            if not p or not p.get('pyramided', False):
                kept.append(o); continue
            p['partial_sold'] = True
            p['partial_sold_date'] = get_kst_date().isoformat()
            promoted.append(o['code'])
        if promoted:
            print(f"[라이딩] 불타기 종목 {len(promoted)}개 분할익절 보류 → 2단계 승격"
                  f"(+10% 전량/매입가 복귀/5일 강제): {', '.join(promoted)}")
        return kept

    def run(self, candidates, current_prices=None):
        current_prices = current_prices or {}
        self.update_peak_prices(current_prices)
        # 불타기가 먼저다 — 순서를 뒤집으면 같은 사이클에 팔고 산다(독스트링 참고).
        self._pyramid(candidates, current_prices)
        funnel = []
        orders = decide_bull_daytrade(self._view(current_prices), candidates,
                                      current_prices, funnel=funnel)
        orders = self._ride_filter(orders)
        # `orders`를 넘긴다 — 심4는 `buys=N`만 넘겨서 매수가 결정로그에 `entry`로
        # 안 남는다(58거래일 전수에서 상승모멘텀 entry 0건). 그 공백을 반복하지 않는다.
        log_funnel('Sim4-2', candidates, funnel, orders)
        self._apply(orders, current_prices)
        self.save_state(current_prices)
        return self.calculate_stats(current_prices)
