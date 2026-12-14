from .base_simulator import BaseSimulator, DEFAULT_INITIAL_CASH, log_funnel, prior_closes_for
from src.core import clock



def _fn(funnel, code, reason, **vals):
    """왜 안 샀는지 한 줄 남긴다(전 심 공통 방식).

    심4는 진입 조건 다섯(기간모멘텀·당일상승·ADX·체결강도·수급)이 한 `if`에
    묶여 있어, 0건일 때 어느 축이 막았는지 밖에서 알 수 없었다. 심4-1이 같은
    형태로 하루 종일 침묵했던 적이 있고 그때도 조건을 쪼개서야 답을 찾았다.
    """
    if funnel is None:
        return
    funnel.append({'code': code, 'reason': reason, **vals})

class BullMomentumSimulator(BaseSimulator):
    """
    [Sim 4] 상승장 주도주 탑승형 (Bull-Momentum)
    - 고유동성 + 강한 기간 모멘텀 종목에 진입해 불타기로 비중 확대.
    - 고정 익절 없음: 트레일링 스탑으로만 청산하여 상승을 끝까지 라이딩.
    """
    MAX_HOLDINGS = 5
    POSITION_WEIGHT = 0.20  # 종목당 NAV 대비 비중 (2026-12-15: 0.19→0.20, 실측 투입률 92.4%→98.3%)
    # ADX 상한(2026-08-05, 심4+4-1 합산 26건 실거래 재집계로 확정):
    # [0,40)→승률88.9%/+11.22%, [40,60)→100%/+13.46%, [60,80)→50%/-2.63%, [80,100]→28.6%/-6.25%.
    # 60을 기점으로 승률·평균ROI가 뒤집힌다 — 추세가 이미 다 나온(과열) 종목을 진입시켜
    # 반전에 물리는 패턴으로 해석. 구간당 4~9건이라 정밀한 임계값까진 못 정해 구간 경계인
    # 60을 그대로 쓴다.
    ADX_MAX = 60.0
    # 하드 손절 폭 = ATR(5일) × 이 배수. 파생 심이 **이 값만** 바꿔 손절 폭 효과를
    # 분리 측정한다(심4-3). 진입·트레일링·불타기가 같아야 비교가 성립하므로
    # 파생 쪽에서 다른 것을 함께 바꾸면 안 된다.
    ATR_STOP_MULT = 3.0
    # 로그·매매기록 reason의 머리말. 파생 심이 섞이면 사후 분석에서 두 심의
    # 청산을 구분할 수 없다(CSV는 분리돼도 reason 문자열은 같아진다).
    TAG = '상승모멘텀'

    def __init__(self, initial_cash=DEFAULT_INITIAL_CASH, name="Bull"):
        # name은 파생 심(심4-3)이 자기 상태·기록 파일을 갖기 위한 것이다. base가
        # `sim_{name.lower()}_state.json`·`trade_history_sim_{name.lower()}.csv`를
        # 이 값으로 만들므로 매니페스트의 state_file·csv_file과 반드시 일치해야 한다.
        super().__init__(name, initial_cash)

    def get_universe(self):
        """코스피 당일 상승률 상위 30개 종목 (등락률 순위 FHPST01700000)."""
        try:
            from src.trade.kis_data_provider import KISDataProvider
            return KISDataProvider().get_fluctuation_rank(market='0001', sort='0', limit=30)
        except Exception:
            return None

    def run(self, candidates, current_prices=None):
        current_prices = current_prices or {}
        candidate_map = {s['code']: s for s in candidates}
        portfolio_codes = list(self.state['portfolio'].keys())
        sold_today = set()

        self.update_peak_prices(current_prices)

        # 이력은 후보가 아니라 공급분(view['price_history'])에서도 읽는다. 날짜는 단일
        # 시계에서 — UTC 러너에선 datetime.now()가 KST 0~9시에 하루 어긋난다.
        view = self._view(current_prices)
        today = clock.date_compact()
        exit_no_hist = []

        # 1. 청산 (트레일링 5/5 + ATR 3배 하드 손절, 고정 익절 없음)
        for code in portfolio_codes:
            p_item = self.state['portfolio'][code]
            stock = candidate_map.get(code)
            current_price = current_prices.get(code, 0)
            if current_price <= 0: continue
            avg_price = p_item.get('avg_price', 0)
            if avg_price <= 0: continue
            profit_rate = (current_price - avg_price) / avg_price * 100

            # 트레일링 스탑 (5% 활성화 후 고점 대비 5% 콜백) — 넓은 밴드로 잔파도 방어
            if self.check_trailing_stop(code, current_price, activation_pct=5.0, callback_pct=5.0):
                self.sell(code, current_price, reason=f"[{self.TAG}] 트레일링 스탑 익절 (라이딩 종료)")
                self.add_cooldown(code, 2)
                sold_today.add(code)
                continue

            # ATR 3배 하드 손절
            # 예전엔 '그날 후보 목록'에서만 이력을 찾았다. 심4의 유니버스는 당일 상승률
            # 상위 30개라 손실 종목은 구조적으로 후보에 없고, 그때마다 atr_pct=3.0
            # (-9% 고정 손절)이 걸렸다 — 적응형 손절이 가장 필요할 때 고정 비율이었다.
            # 못 재면 이 손절만 건너뛴다. 상수로 메우지 않는다(트레일링은 위에서 이미 판정).
            hist = prior_closes_for(code, candidate_map, view, today, 5)
            if hist is None:
                exit_no_hist.append(code)
                continue
            atr = self.calculate_atr(hist)
            atr_pct = (atr / avg_price) * 100
            if profit_rate <= -(self.ATR_STOP_MULT * atr_pct):
                self.sell(code, current_price, reason=f"[{self.TAG}] ATR {self.ATR_STOP_MULT:g}배 손절 ({profit_rate:.1f}%)")
                self.add_cooldown(code, 3)
                sold_today.add(code)
                continue

        if exit_no_hist:
            # 깔때기는 후보 탈락 장부라 보유 종목을 넣으면 회계가 깨진다.
            print(f"[{self.TAG}] ATR 손절 판정 불가(이력 없음) {len(exit_no_hist)}종목: "
                  f"{', '.join(exit_no_hist)} — 트레일링만 적용")

        # 2. 불타기 (Pyramiding) — 보유 종목 +5% & 미증액 시 1회만
        # is_scaled_out(base)는 부분매도 플래그와 충돌하므로 sim4 전용 'pyramided' 플래그 사용
        # 불타기도 매수다 — 왜 안 했는지가 남아야 한다. 진입 깔때기와 **장부를
        # 나눈다**: 두 판단은 모집단이 다르다(보유 종목 vs 후보). 한 장부에
        # 섞으면 "후보 = 매수 + 탈락" 회계가 깨져 미설명 경고가 무의미해진다.
        pyr = []
        pyr_bought = 0
        for code in list(self.state['portfolio'].keys()):
            if code in sold_today:
                _fn(pyr, code, 'sold_today')
                continue
            p_item = self.state['portfolio'][code]
            current_price = current_prices.get(code, 0)
            if current_price <= 0:
                _fn(pyr, code, 'no_price')
                continue
            avg_price = p_item.get('avg_price', 0)
            if avg_price <= 0:
                _fn(pyr, code, 'no_avg_price')
                continue
            profit_rate = (current_price - avg_price) / avg_price * 100
            # 불타기 추가 조건: 기관 OR 외인 추정 순매수 양수여야 허수 신호 제거
            _s = candidate_map.get(code, {})
            orgn_support = _s.get('orgn_fake_ntby_qty', 0)
            frgn_support = _s.get('frgn_fake_ntby_qty', 0)
            has_inst_support = (orgn_support > 0 or frgn_support > 0)
            if profit_rate < 5.0:
                _fn(pyr, code, 'profit_low', profit=profit_rate)
                continue
            if p_item.get('pyramided', False):
                _fn(pyr, code, 'already_pyramided')
                continue
            if not has_inst_support:
                _fn(pyr, code, 'no_inst', orgn=orgn_support, frgn=frgn_support)
                continue
            add_qty = int(p_item['quantity'] * 0.5)
            cost = add_qty * current_price
            if add_qty <= 0:
                _fn(pyr, code, 'qty_zero', held=p_item['quantity'])
                continue
            if cost > self.state['cash'] * 0.15:
                _fn(pyr, code, 'over_cash_cap', cost=cost, cash=self.state['cash'])
                continue
            if self.buy(code, p_item['name'], current_price, add_qty,
                        reason=f"[{self.TAG}] 불타기 50% (기관{orgn_support:+,}/외인{frgn_support:+,})"):
                pyr_bought += 1
                self.state['portfolio'][code]['pyramided'] = True
                self.save_state(current_prices)
            else:
                _fn(pyr, code, 'insufficient_cash',
                    need=cost, cash=self.state.get('cash', 0))

        # 보유 종목이 모집단이므로 candidates가 아니라 보유 목록을 넘긴다.
        log_funnel('불타기', list(self.state['portfolio'].keys()), pyr, buys=pyr_bought)

        # 3. 진입 (고유동성 + 강한 기간 모멘텀 + 당일 상승 + ADX + 체결강도)
        target_amount = self.calc_nav(current_prices) * self.POSITION_WEIGHT
        # 런당 한 번만 판정한다(종목마다 재계산하면 같은 답을 후보 수만큼 다시 낸다).
        tick_outage = self.tick_power_outage(candidates)
        funnel = []
        bought = 0
        for stock in candidates:
            code = stock['code']
            if len(self.state['portfolio']) >= self.MAX_HOLDINGS:
                _fn(funnel, code, 'max_holdings', held=len(self.state['portfolio']))
                break
            if code in self.state['portfolio'] or code in sold_today:
                _fn(funnel, code, 'held_or_sold_today')
                continue
            if self.is_in_cooldown(code):
                _fn(funnel, code, 'cooldown')
                continue

            # 필드 부재와 값 미달을 가른다 — `get(k, 0)`이면 키 없음이
            # "거래대금 0원"이 되어 유동성 미달로 잘못 읽힌다.
            raw_price, raw_amount = stock.get('price'), stock.get('amount')
            if raw_price is None:
                _fn(funnel, code, 'no_price_field')
                continue
            if raw_amount is None:
                _fn(funnel, code, 'no_amount_field')
                continue
            price = float(raw_price or 0)
            amount = float(raw_amount or 0)
            if price <= 0:
                _fn(funnel, code, 'no_price')
                continue
            if amount < 3_000_000_000:  # 30억 고유동성
                _fn(funnel, code, 'amount', amount=amount)
                continue

            # 진입은 장중 판단이라 오늘 값을 본다(당일 제외는 청산에만 적용): 직전 4개
            # 종가 + 현재가 = 예전 sparkline 5개와 같은 입력. 이력이 없을 때 adx=0.0으로
            # 메우면 'adx_low'(전략 탈락)로 기록돼 "못 재서 안 샀다"가 "추세가 약해
            # 안 샀다"와 섞인다 — 데이터 결손은 별도 사유로 남기고 건너뛴다.
            prior = prior_closes_for(code, candidate_map, view, today, 4)
            if prior is None:
                _fn(funnel, code, 'no_history')
                continue
            sparkline = prior + [price]
            adx = self.calculate_adx(sparkline)
            if adx < 15.0:
                _fn(funnel, code, 'adx_low', adx=adx)  # 슬립 모드
                continue
            if adx >= self.ADX_MAX:
                _fn(funnel, code, 'adx_high', adx=adx)  # 과열 모드
                continue

            period_change = self.calc_period_change(sparkline)
            daily_change = self.parse_change_rate(stock)

            orgn = stock.get('orgn_fake_ntby_qty', 0)
            frgn = stock.get('frgn_fake_ntby_qty', 0)
            has_inst = (orgn > 0 or frgn > 0)
            # 다섯 조건을 한 `if`로 묶으면 "안 샀다"만 남는다. 어느 축이
            # 막았는지가 곧 그날의 답이다.
            if not (5.0 <= period_change <= 40.0):
                _fn(funnel, code, 'period', period=period_change)
                continue
            if daily_change <= 0:
                _fn(funnel, code, 'daily_not_up', change=daily_change)
                continue
            if adx < 20.0:
                _fn(funnel, code, 'adx_entry_low', adx=adx)
                continue
            if not self.validate_tick_power(stock, threshold=120.0, outage=tick_outage):
                _fn(funnel, code, 'tick', tick=stock.get('tick_power'))
                continue
            if not has_inst:
                _fn(funnel, code, 'no_inst', orgn=orgn, frgn=frgn)
                continue
            qty = int(target_amount / price)
            if qty <= 0:
                _fn(funnel, code, 'qty_zero', price=price, target=target_amount)
                continue
            if self.buy(code, stock['name'], price, qty,
                        reason=f"[{self.TAG}] 주도주 탑승 (기간 {period_change:.1f}%, ADX {adx:.1f}, 기관{orgn:+,}/외인{frgn:+,})"):
                bought += 1
            else:
                _fn(funnel, code, 'insufficient_cash',
                    need=qty * price, cash=self.state.get('cash', 0))

        log_funnel(self.TAG, candidates, funnel, buys=bought)
        self.save_state(current_prices)
        return self.calculate_stats(current_prices)
