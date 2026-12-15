from .base_simulator import BaseSimulator, get_kst_date, DEFAULT_INITIAL_CASH, log_funnel, prior_closes_for
from src.core import clock
from datetime import datetime

# base의 순수 헬퍼(Task 3에서 @staticmethod로 전환됨)를 재사용 — 중복 정의 없음.
# decide 본문은 이 로컬 이름들을 그대로 쓴다.
_adx = BaseSimulator.calculate_adx
_period_change = BaseSimulator.calc_period_change
_parse_change_rate = BaseSimulator.parse_change_rate
_validate_tick = BaseSimulator.validate_tick_power
_cooldown_active = BaseSimulator.cooldown_active


def _holding_days(p_item, today):   # sim4-1 고유(base에 없음)
    s = p_item.get('entry_date', '')
    try:
        return (today - datetime.strptime(s, '%Y-%m-%d').date()).days if s else 0
    except Exception:
        return 0


def _partial_days(p_item, today):   # sim4-1 고유(base에 없음)
    s = p_item.get('partial_sold_date', '')
    try:
        return (today - datetime.strptime(s, '%Y-%m-%d').date()).days if s else 0
    except Exception:
        return 0



def _slots_used(portfolio, sold, target_amount):
    """점유 슬롯을 **자본으로** 센다 — 종목 개수가 아니라.

    왜 개수로는 안 되나: 칸이 작아지는 경로가 셋인데, 작아져도 개수로는 온전한
    한 칸을 통째로 막는다.
      ① +5% 1차 분할익절로 수량이 반이 된 칸
      ② 실전 지정가의 부분체결
      ③ `int(target_amount / price)` 내림 — 89,200원짜리는 1주가 슬롯의 14%
    그리고 이 심엔 보충 경로가 없다(`code in portfolio` → continue, 불타기는
    심4-2 담당). 그래서 5칸이 차는 순간 남은 예수금을 쓸 방법이 사라진다.
    2026-12-15 실전 실측: 투입률 67.6%(보유원가 4,129,735 / 계좌가치 6,108,250)인데
    깔때기는 `max_holdings`로 끝났다 — 자본 환산 3.38슬롯에서 걸린 것이다.

    **칸당 상한(min(1.0, ...))을 두지 않는다.** 같은 함수를 쓰는 심4-2는 불타기로
    한 칸을 여러 슬롯 크기로 키우는데, 그걸 1.0으로 세면 과투입을 허용한다.
    `quantity * avg_price`는 원가이므로(가격 변동으로 안 움직인다) 있는 그대로
    더하면 그게 곧 투입 자본이다.

    1차 분할익절 주문이 이 사이클에 막 나간 칸은 `sold`에 안 들어가므로(부분
    매도라 `mark_partial`만 붙는다) 한 사이클 동안 원가 전액으로 셈된다 —
    다음 사이클에 저절로 맞춰지고, 과소가 아니라 **과대** 계산이라 과투입
    방향으로는 틀리지 않는다.
    """
    if target_amount <= 0:
        return float(len(portfolio) - len(sold))
    invested = sum(p.get('quantity', 0) * p.get('avg_price', 0)
                   for c, p in portfolio.items() if c not in sold)
    return invested / target_amount


MAX_HOLDINGS = 5
POSITION_WEIGHT = 0.20  # 종목당 NAV 대비 비중 (2026-12-15: 0.19→0.20, 실측 투입률 92.4%→98.3%)
# 자본 환산 슬롯이 남아도 종목 수는 여기서 끊는다. 부분체결이 반복되면 작은 칸이
# 계속 늘 수 있어서, 자본 게이트 하나만으로는 이름이 무한히 번진다.
#
# 2026-12-16: 8 → 6. `MAX_HOLDINGS`(5)가 이 심의 설계 의도이고, 자본 게이트는
# 거기서 **작아진 칸을 메우라고** 넣은 것이지 종목을 늘리라고 넣은 게 아니다.
# 8은 그 의도에서 세 칸이나 떨어져 있었다. 6은 "온전한 다섯 칸 + 메우는 한 칸"이다.
# 대가는 명시해 둔다 — 2026-12-15 실전 수치 재계산에서 투입률 기대가
# 100.0%(매수 2건)에서 87.8%(1건)로 내려간다. 남는 12.2%p가 종목 수 상한의
# 가격이다.
MAX_NAMES = 6
# 새 칸을 열려면 자본이 이만큼은 남아 있어야 한다. 주수 내림이 남기는 부스러기로
# 칸을 열면 안 되기 때문이다 — 1,100원짜리 다섯 칸을 채우면 잔여가 슬롯의 0.4%라,
# 문턱이 없으면 2주짜리 칸이 생겨 왕복 수수료만 물고 청산 로직까지 타게 된다.
# 반대로 메우려는 구멍(2026-12-15 실전 67.6%)은 **한 슬롯 가까이**였다.
MIN_NEW_SLOT = 0.5
# ADX 상한(2026-08-05, 심4+4-1 합산 26건 실거래 재집계로 확정):
# [0,40)→승률88.9%/+11.22%, [40,60)→100%/+13.46%, [60,80)→50%/-2.63%, [80,100]→28.6%/-6.25%.
# 60을 기점으로 승률·평균ROI가 뒤집힌다 — 추세가 이미 다 나온(과열) 종목을 진입시켜
# 반전에 물리는 패턴으로 해석. 구간당 4~9건이라 정밀한 임계값까진 못 정해 구간 경계인
# 60을 그대로 쓴다.
ADX_MAX = 60.0

# 매입가 복귀 손절. +5% 분할익절을 이미 찍은(모멘텀이 한 번 검증된) 종목이 본전으로
# 되돌아오면 남은 수량을 정리한다.
#
# 2026-08-20에 버퍼 -1.5%를 뒀다가 **2026-09-16에 0으로 원복했다.** 사후 측정 결과:
#
#   비용은 기계적이다 — BE손절이 걸리려면 가격이 0%를 반드시 먼저 통과하므로
#   버퍼 폭만큼 매번 확정적으로 나쁜 가격에 나간다. 실측 8건 평균 -1.60pp.
#   편익은 확률적이다 — 밴드에서 되돌아 나와야 한다. 밴드 진입 약 9건 중
#   +10% 2차익절까지 회복 0건, 어떤 형태로든 플러스 청산 1건(11%)으로
#   손익분기 필요확률 14.2%에 미달. 순 -7.9pp / 19포지션(실계좌 9거래일 약 -13,040원).
#   표본이 작을 때 확정 비용과 저확률 편익을 맞바꾼 구조라 기댓값이 음(-)이었다.
#
# 완화의 원래 관찰("며칠 더 버텼으면 더 나았다")은 완화 후에도 재현된다
# (페이퍼 T+1 71%, 평균 +6.8pp). 틀린 건 관찰이 아니라 **폭**이었다 — 이 포지션들을
# 실제로 죽이는 되돌림 깊이는 -2~-4%대라 -1.5%는 "넓은 손절의 비용만 내고 편익은
# 못 받는" 자리였다. 그 패턴을 잡으려면 가격 완충이 아니라 **시간 완충**(연속 N사이클
# 0% 하회 요구)이어야 하고, 그건 별도 설계다.
#
# ⚠ 08-20 완화의 근거였던 "9건 중 67~88%, 평균 +2.7~+14.2pp"는 **재현 불가**다 —
# db-data에 2026-07 가격 데이터가 없어 9건 중 6건을 측정할 수 없고, 재현 가능한
# 3건 중 1건은 T+1 -11pp/T+5 -16pp다. 산출 스크립트도 안 남아 있다.
#
# 순수 하드손절(-3%)은 그대로 둔다 — 그쪽 30건 중 21건은 즉시 반등 근거가 약했다.
BREAKEVEN_STOP_PCT = 0.0


def _fn(funnel, code, reason, **vals):
    """왜 안 샀는지 한 줄 남긴다(심3·심5·심9와 같은 방식).

    2026-08-14: 체결강도 게이트를 고쳐 유니버스 30종목 중 25~27개가 통과하는데도
    실전 계좌는 하루 종일 `sim4_bull_daytrading: 주문 없음`이었다. 어제 고친 건
    필요조건이었지 충분조건이 아니었고, 뒤 게이트 중 무엇이 막는지는 로그에
    아무것도 남지 않았다.

    이 심은 **실전 계좌가 실제로 돌리는 심**이라 여기서 못 사면 그날 매매가
    통째로 없다. 추측으로 임계값을 만지지 말고 먼저 센다.
    """
    if funnel is None:
        return
    funnel.append({'code': code, 'reason': reason, **vals})


def decide_bull_daytrade(view, candidates, current_prices, funnel=None):
    """[Sim4-1] 단타 결정. 순수 함수 — 매매·상태 없음. Order 리스트 반환."""
    orders = []
    portfolio = view['portfolio']
    today = get_kst_date()
    # 1. 청산
    sold = set()
    for code in list(portfolio.keys()):
        p = portfolio[code]
        cur = current_prices.get(code, 0)
        if cur <= 0:
            continue
        avg = p.get('avg_price', 0)
        if avg <= 0:
            continue
        pr = (cur - avg) / avg * 100
        if not p.get('partial_sold', False):
            if _holding_days(p, today) >= 2:
                orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': None,
                               'reason': "[단타] 2일 경과 모멘텀 소멸 강제청산", 'cooldown': 1, 'mark_partial': False})
                sold.add(code); continue
            if pr <= -3.0:
                orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': None,
                               'reason': f"[단타] 손절 ({pr:.1f}%)", 'cooldown': 2, 'mark_partial': False})
                sold.add(code); continue
            if pr >= 5.0:
                half = p['quantity'] // 2
                if half > 0:
                    orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': half,
                                   'reason': f"[단타] 1차 분할 익절 +5% ({pr:.1f}%)", 'cooldown': None, 'mark_partial': True})
        else:
            if _partial_days(p, today) >= 5:
                orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': None,
                               'reason': "[단타] 5일 경과 2차 강제청산", 'cooldown': 1, 'mark_partial': False})
                sold.add(code); continue
            if pr <= BREAKEVEN_STOP_PCT:
                orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': None,
                               'reason': f"[단타] 매입가 복귀 손절 ({pr:.1f}%)", 'cooldown': 2, 'mark_partial': False})
                sold.add(code); continue
            if pr >= 10.0:
                orders.append({'action': 'SELL', 'code': code, 'price': cur, 'quantity': None,
                               'reason': f"[단타] 2차 전량 익절 +10% ({pr:.1f}%)", 'cooldown': 2, 'mark_partial': False})
                sold.add(code); continue
    # 2. 진입
    target_amount = view['nav'] * POSITION_WEIGHT
    held = _slots_used(portfolio, sold, target_amount)
    names = len(portfolio) - len(sold)
    # 런당 한 번만 판정한다(종목마다 재계산하면 같은 답을 후보 수만큼 다시 낸다).
    tick_outage = BaseSimulator.tick_power_outage(candidates)
    # 이력은 후보가 아니라 공급분(view['price_history'])에서도 읽는다. 날짜는 단일 시계에서 —
    # UTC 러너에선 datetime.now()가 KST 0~9시에 하루 어긋난다. 시그니처에 today를 더하면
    # sim10_orchestrator 호출이 깨지므로 함수 안에서 얻는다.
    today_ymd = clock.date_compact()
    cand_by_code = {s['code']: s for s in candidates if s.get('code')}
    for stock in candidates:
        # 보유 상한도 **안 산 이유**다. 2026-09-01에 실전 심이 이 갈래를 기록하지
        # 않아 "후보 30 중 23만 설명되는" 로그가 나왔고, 그날 매매 0건의 원인을
        # 소급 추론해야 했다. 여기서 끊기면 뒤 후보는 평가조차 안 되므로,
        # 몇 개를 안 봤는지가 남아야 후보 수와 탈락 수의 합이 맞는다.
        if held > MAX_HOLDINGS - MIN_NEW_SLOT or names >= MAX_NAMES:
            _fn(funnel, '_gate', 'max_holdings', held=round(held, 2), names=names)
            break
        code = stock['code']
        if code in portfolio or code in sold or _cooldown_active(view['cooldown_codes'], code):
            _fn(funnel, code, 'held_or_cooldown'); continue
        price = float(stock.get('price', 0))
        amount = float(stock.get('amount', 0))
        if price <= 0:
            _fn(funnel, code, 'no_price'); continue
        if amount < 3_000_000_000:
            _fn(funnel, code, 'amount', amount=amount); continue
        # 진입은 장중 판단이라 오늘 값을 본다: 직전 4개 종가 + 현재가 = 5값. 예전 끝값은
        # 네이버 일봉 마지막 종가(장중엔 전일에 멈춰 있을 수 있음)였고 이제는 실제로 체결될
        # 현재가다. ADX·기간 두 소비자가 같은 리스트를 쓰므로 한 번만 만든다.
        # 이력 결손은 'adx_low'(전략 탈락)와 섞지 않고 별도 사유로 남긴다.
        prior4 = prior_closes_for(code, cand_by_code, view, today_ymd, 4)
        if prior4 is None:
            _fn(funnel, code, 'no_history'); continue
        sparkline = prior4 + [price]
        adx = _adx(sparkline)
        if adx < 20.0:
            _fn(funnel, code, 'adx_low', adx=adx); continue
        if adx >= ADX_MAX:
            _fn(funnel, code, 'adx_high', adx=adx); continue
        period_change = _period_change(sparkline)
        daily_change = _parse_change_rate(stock)
        has_inst = (stock.get('orgn_fake_ntby_qty', 0) > 0 or stock.get('frgn_fake_ntby_qty', 0) > 0)
        # 예전엔 아래 다섯을 한 `if`로 묶어 두어, 통과 못 하면 **무엇 때문인지
        # 알 수 없었다.** 2026-08-14: 체결강도 게이트를 고쳐 25~27/30이 통과하는데도
        # 하루 종일 `주문 없음`이었는데, 어느 조건에서 죽는지 로그에 아무것도
        # 남지 않았다. 조건을 쪼개서 센다.
        if not (5.0 <= period_change <= 40.0):
            _fn(funnel, code, 'period', period=period_change, adx=adx); continue
        if daily_change <= 0:
            _fn(funnel, code, 'daily_down', daily=daily_change, adx=adx); continue
        if not _validate_tick(stock, 120.0, outage=tick_outage):
            _fn(funnel, code, 'tick', tick=stock.get('tick_power', 0), adx=adx); continue
        if not has_inst:
            _fn(funnel, code, 'no_inst', adx=adx, period=period_change); continue
        qty = int(target_amount / price)
        if qty <= 0:
            _fn(funnel, code, 'qty_zero', price=price, target=target_amount)
        else:
            orders.append({'action': 'BUY', 'code': code, 'name': stock['name'], 'price': price,
                           'quantity': qty, 'cooldown': None,
                           'reason': f"[단타] 탑승 (기간 {period_change:.1f}%, ADX {adx:.1f}, 기관{stock.get('orgn_fake_ntby_qty',0):+,}/외인{stock.get('frgn_fake_ntby_qty',0):+,})"})
            held += (qty * price) / target_amount if target_amount > 0 else 1
            names += 1
    return orders


class BullMomentumDayTradingSimulator(BaseSimulator):
    """
    [Sim 4-1] 상승 모멘텀 단타형 (Bull-Momentum Day Trading)
    - 진입: Sim4와 동일 (상승률 상위 유니버스, ADX+수급+모멘텀 필터)
    - 청산: 분할 익절 (+5% 절반 / +10% 전량) + 타이트 손절/강제청산
    - 불타기 없음. 빠른 회전율 목표.
    """
    def __init__(self, initial_cash=DEFAULT_INITIAL_CASH):
        super().__init__("BullDayTrade", initial_cash)

    def get_universe(self):
        """코스피 당일 상승률 상위 30개 종목 (Sim4와 동일)."""
        try:
            from src.trade.kis_data_provider import KISDataProvider
            return KISDataProvider().get_fluctuation_rank(market='0001', sort='0', limit=30)
        except Exception:
            return None

    def run(self, candidates, current_prices=None):
        current_prices = current_prices or {}
        self.update_peak_prices(current_prices)
        funnel = []
        orders = decide_bull_daytrade(self._view(current_prices), candidates,
                                      current_prices, funnel=funnel)
        log_funnel('Sim4-1', candidates, funnel, orders)
        self._apply(orders, current_prices)
        self.save_state(current_prices)
        return self.calculate_stats(current_prices)

