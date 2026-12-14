import json
import math
import csv
import os
import datetime
from datetime import timedelta, timezone

from src.trade import fees
from src.core import clock


def get_kst_now():
    # [V8.9.9.21] 시스템 환경과 무관하게 한국 표준시(UTC+9) 강제 적용
    return clock.now()


def get_kst_date():
    """KST 달력 날짜. 보유일수·쿨다운 만료 판정은 전부 이걸 쓴다.

    `date.today()`는 시스템 로컬 날짜라 러너가 UTC면 KST 자정~09시 구간에서 하루
    뒤처진다. 그 창에 심이 돌면(밤 수동 dispatch, cron 대지연) 보유일수가 1일
    어긋나 강제청산·타임스탑이 밀리거나 당겨진다.
    """
    return get_kst_now().date()


# 심 초기자본의 **단일 원천**이다. 2026-09-01까지 이 값이 파이썬 16곳
# (각 심의 __init__ 기본값)과 TS 4곳에 각각 박혀 있었고, 기반 클래스의
# 기본값만 5,000,000으로 달랐다 — 새 심이 인자를 빠뜨리면 조용히 500만이 됐다.
#
# 분모가 갈리면 대시보드와 텔레그램이 다른 수익률을 말한다. 그 사고는 이미
# 한 번 났다(리셋 예수금 200만 전환 때). TS는 이 값을 생성물로 받는다
# — scripts/gen_sim_registry.py가 여기서 읽어 SIM_INITIAL_CASH로 내보낸다.
DEFAULT_INITIAL_CASH = 3_000_000


def log_funnel(label, candidates, funnel, orders=None, *,
               buys=None, seen=None, regime=None, diag_id=None,
               details=None, early_exit_breaks=True) -> None:
    """"후보 N → 매수 B | 탈락: 이유별 분포"를 한 줄로. **모든 심의 유일한 형식.**

    2026-09-01까지 이 로직이 심마다 사본으로 있었다(여섯 벌). 사본이 갈리면
    같은 사고를 여섯 번 고쳐야 하고, 실제로 같은
    `if held >= MAX_HOLDINGS: break`가 다섯 심에서 다섯 번 다 기록을 빠뜨렸다.

    인자로 흡수한 심별 차이:
      regime    국면을 함께 찍는 심(12·13)
      diag_id   한 줄 로그로 부족해 파일에도 남기는 심(6·9·12·13).
                Actions 로그는 며칠 뒤 사라지므로 db-data에 남겨야 소급된다.
      seen      루프가 실제로 들여다본 후보 수. 조기종료가 있으면 후보 수와
                다르고, 그 차이는 '평가 안 함'이지 '설명 못 함'이 아니다.
      details   심 고유의 추가 줄(예: 심3의 저평가 탈락 상세)
      early_exit_breaks
                max_holdings에서 `break`하는 심은 뒤를 안 보지만(심5·9-1·11 등),
                `continue`하는 심(심8)은 끝까지 본다. 후자에서 미설명 경고를
                꺼버리면 게이트가 가장 많은 심에서 감시가 사라진다.

    **진단이 심을 죽이면 안 되므로 통째로 삼킨다.** 네트워크는 쓰지 않는다.
    """
    try:
        from collections import Counter
        orders = orders or []
        if buys is None:
            buys = sum(1 for o in orders if o.get('action') == 'BUY')
        n = len(candidates)
        if not n and not funnel:
            return

        if diag_id:
            try:
                from src.data import sim_diag
                sim_diag.append(
                    diag_id,
                    [dict(f, decision='skip') for f in funnel]
                    + [dict(code=o.get('code'), reason='entry', decision='entry')
                       for o in orders if o.get('action') == 'BUY'],
                    log=lambda *_: None)
            except Exception:
                pass

        # 결정 스냅샷 — **전 심이 여기로 들어온다.** diag_id와 달리 호출부가
        # 아무것도 넘기지 않아도 되는 이유: 심별 파일이 아니라 하루 한 파일이라
        # 심이 늘어도 배포 매니페스트·제외 목록에 자리가 늘지 않는다.
        # 그림자 운전(이관 3단계)에서 폰과 옛 경로를 비교할 유일한 재료다.
        try:
            from src.data import decision_log, sim_diag as _sd
            decision_log.append(
                decision_log.build_rows(
                    label, candidates, funnel, orders,
                    runner=decision_log.runner_name(),
                    cycle_id=_sd.current_cycle(),
                    ts=clock.now().strftime('%Y-%m-%d %H:%M:%S')),
                log=lambda *_: None)
        except Exception:
            pass

        head = f'[{label} 깔때기]' + (f' 국면={regime}' if regime else '')
        if not funnel:
            # 전량 매수했으면 탈락 기록이 없는 게 맞다. 그때도 경고하면
            # 정상 상황에 경고가 뜨고, 상시 뜨는 경고는 아무도 안 본다.
            if buys == n:
                print(f'{head} 후보 {n} → 매수 {buys} (전량 진입)')
            elif buys > n:
                # 모집단보다 많이 샀다 = 회계가 깨졌다(장부를 섞었거나 모집단을
                # 잘못 넘겼다). `>=`로 두면 이걸 '전량 진입'으로 삼킨다.
                print(f'{head} ⚠️ 후보 {n}인데 매수 {buys} — 회계가 깨졌다')
            else:
                print(f'{head} ⚠️ 후보 {n}인데 탈락 기록이 없다(매수 {buys})')
            return

        parts = ', '.join(f'{k} {v}' for k, v in
                          Counter(f['reason'] for f in funnel).most_common())
        examined = n if seen is None else seen
        gap = examined - buys - len(funnel)
        # `break`로 루프를 끊는 이유들. 그 뒤 후보는 '평가 안 함'이지
        # '설명 못 함'이 아니다. 심마다 이름이 달라 목록으로 둔다.
        _EARLY = {'max_holdings', 'below_rank_cutoff'}
        skip_warn = early_exit_breaks and any(
            f.get('reason') in _EARLY for f in funnel)
        mark = '' if (gap == 0 or skip_warn) else f' | ⚠️ 미설명 {gap}'
        print(f'{head} 후보 {n} → 매수 {buys} | 탈락: {parts}{mark}')
        for line in (details or []):
            print(f'   {line}')
    except Exception:
        pass


def prior_closes(history, today_ymd, n):
    """`today_ymd` 행을 뺀 마지막 n개 종가(과거→최신). 못 만들면 None.

    `today_ymd` 행뿐 아니라 그보다 미래 날짜 행도 뺀다(룩어헤드 방지).

    이력이 날짜 없는 float 배열이던 시절엔 오늘의 미완성 봉이 섞였는지, 길이가
    충분한지, 빈 배열이 '자료 없음'인지 '후보 밖'인지를 소비자가 알 수 없었다.
    날짜가 계약의 근거라 형식·중복·정렬이 어긋나면 일부만 쓰지 않고 통째로 None.
    거래일 연속성은 일부러 보지 않는다 — 연휴 공백에 거짓 None이 나면 적응형
    청산이 통째로 꺼진다. 길이가 모자라도 패딩하지 않고 None(값을 지어내지 않는다).
    """
    try:
        if not history or n <= 0:
            return None
        prev = None
        for r in history:
            d = r.get('date')
            if not (isinstance(d, str) and len(d) == 8 and d.isdigit()):
                return None
            if prev is not None and d <= prev:  # 중복·역순 모두 여기서 걸린다
                return None
            prev = d
        closes = []
        for r in history:
            # 오늘 행(미완성 봉)과 아직 오지 않은 날은 '직전 종가'가 아니다.
            # 룩어헤드 방지용 — 깨진 날짜와 달리 이력이 깨진 게 아니므로 버리고 계속.
            if r['date'] >= today_ymd:
                continue
            c = r.get('close')
            if c is None or isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or c <= 0:
                continue
            closes.append(float(c))
        if len(closes) < n:
            return None
        return closes[-n:]
    except Exception:
        return None


# 후보가 이미 가진 이력이 이보다 짧으면 공급기(holding_history)가 KIS에서 다시 받고,
# history_of는 그때 공급분을 쓴다. 소비자 최대 요구는 심5의 직전 종가 20개이고 당일 행이
# 하나 더 붙으므로 21행이다. 두 곳이 같은 숫자를 봐야 해서 한 곳(여기)에만 둔다.
MIN_CAND_HISTORY = 21


def history_of(code, cand_by_code, price_history):
    """후보 이력이 충분(MIN_CAND_HISTORY행 이상)하면 그것을, 아니면 공급분을 쓴다.

    존재 여부만 보면 2행짜리 후보 이력이 공급분(KIS 25행)을 가려, 콜은 쓰고도
    prior_closes가 None을 줘 적응형 청산이 꺼진다. 공급분이 없으면 짧아도 후보 것을
    돌려준다(없는 것보다 낫고, 길이 판정은 prior_closes가 한다). 둘 다 없으면 None.
    """
    ph = (cand_by_code.get(code) or {}).get('price_history')
    supplied = (price_history or {}).get(code) or None
    if ph and (len(ph) >= MIN_CAND_HISTORY or not supplied):
        return ph
    return supplied or ph or None


def prior_closes_for(code, cand_by_code, view, today_ymd, n):
    """history_of + prior_closes. view에 price_history 키가 없어도 죽지 않는다."""
    h = history_of(code, cand_by_code, (view or {}).get('price_history') or {})
    return prior_closes(h, today_ymd, n)


def hist_fingerprint(history):
    """'<첫날짜>-<끝날짜>-<길이>-<종가합>'. 입력 해시에 넣는 창 식별자. 빈 이력은 ''."""
    if not history:
        return ''
    total = 0.0
    for r in history:
        try:
            total += float(r.get('close') or 0)
        except (TypeError, ValueError):
            continue  # 지문은 식별자라 변환 불가 값은 건너뛴다 — input_hash를 죽이면 안 된다
    return f"{history[0].get('date')}-{history[-1].get('date')}-{len(history)}-{total:.4f}"


def initial_state(cash):
    """리셋 직후의 상태 shape. **이 함수가 정본이다.**

    대시보드의 리셋 버튼(TS)도 같은 shape로 파일을 써야 한다. 손으로 두 벌 적던
    시절에는 한쪽에 키가 늘어도 아무도 몰랐고, 대시보드로 리셋한 심만 다른 상태로
    시작했다. 지금은 scripts/gen_sim_registry.py가 이 함수를 호출해 TS의
    buildResetState를 생성한다 — 여기 키를 고치고 생성기를 안 돌리면
    tests/test_sim_registry_consistency.py가 실패한다.
    """
    return {
        "initial_cash": cash,
        "cash": cash,
        "invested": 0,
        "portfolio": {},
        "peak_nav": cash,
        "total_fees": 0,
        "history": [cash],
        "daily_trades": [],
        "cooldown_codes": {},
    }


# 매매 기록 CSV의 열. roi 두 개가 **맨 뒤**인 것이 의도다 — 아래 ensure_csv_header 참고.
CSV_HEADER = ["timestamp", "symbol", "action", "price", "quantity",
              "total_amount", "reason", "roi", "roi_amount"]


def ensure_csv_header(path):
    """기록 파일의 헤더를 최신 열 목록으로 맞춘다.

    파일이 없으면 헤더만 쓴다. 이미 있고 헤더가 구 포맷(roi 없음)이면 **첫 줄만**
    바꿔 쓴다 — 데이터 행은 건드리지 않는다. roi 열이 맨 뒤라서 기존 7개 값의
    위치가 그대로 유지되고, 없는 두 값은 '모른다'로 읽힌다.

    데이터 행을 csv로 다시 인코딩하지 않는 이유: 사유의 따옴표 처리를 다시
    거치면서 원본이 미묘하게 달라질 수 있다. 텍스트 그대로 옮긴다.
    임시 파일 후 os.replace — 중간에 죽어도 원장이 반토막 나지 않는다.
    """
    header_line = ','.join(CSV_HEADER)
    if not os.path.exists(path):
        with open(path, 'w', encoding='utf-8-sig', newline='') as f:
            csv.writer(f).writerow(CSV_HEADER)
        return

    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        lines = f.read().split('\n')
    if not lines or not lines[0].strip():
        return
    if [c.strip() for c in lines[0].strip().split(',')] == CSV_HEADER:
        return

    lines[0] = header_line
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
        f.write('\n'.join(lines))
    os.replace(tmp, path)


class TradeLog:
    """
    [V8.5.0] 단일 매매 기록 데이터 구조
    """
    def __init__(self, symbol, side, price, qty, reason):
        self.timestamp = get_kst_now().strftime('%Y-%m-%d %H:%M:%S')
        self.symbol = symbol
        self.side = side # BUY or SELL
        self.price = price
        self.qty = qty
        self.reason = reason


class BaseSimulator:
    """
    [Strategy DNA Engine] 모든 시뮬레이터의 부모 클래스.
    - V8.6.2: 상태 영속성(JSON), 실시간 NAV 산출, 3M 초기화
    """
    # 요율 정의는 src/trade/fees.py 하나다. 여기 숫자를 직접 적으면 실전 원장과
    # 갈리고, 그 어긋남이 2026-08-10까지 프로그램 매매 실현손익에서 수수료가
    # 통째로 빠져 있던 형태였다. 클래스 속성으로 남겨 두는 건 하위 심의 오버라이드
    # 호환 때문이다.
    BUY_FEE_RATE = fees.BUY_FEE_RATE    # 매수 수수료율
    SELL_FEE_RATE = fees.SELL_FEE_RATE  # 매도 수수료율
    SELL_TAX_RATE = fees.SELL_TAX_RATE  # 증권거래세율
    IS_ANALYZER = False      # True면 매매하지 않는 분석기(리베로). reset 시 자본 부여 제외
    IS_EOD = False           # True면 장중 10분 루프에서 제외하고 마감 후 1회만 실행(일봉 전략)

    def __init__(self, name, initial_cash=DEFAULT_INITIAL_CASH):
        self.name = name
        self.initial_cash = initial_cash
        # 보유 종목 이력(엔진이 sim.run 직전에 채운다). 안 채우면 {} = 현행 동작.
        self.price_history = {}
        self.data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'data')
        os.makedirs(self.data_dir, exist_ok=True)
        
        # 상태 및 로그 파일 경로
        self.state_file = os.path.join(self.data_dir, f"sim_{name.lower()}_state.json")
        self.log_file = os.path.join(self.data_dir, f"sim_{name.lower()}_log.json")
        self.csv_file = os.path.join(self.data_dir, f"trade_history_sim_{name.lower()}.csv")
        
        self.load_state()

    def load_state(self):
        """[V8.9.9.18] 상태 로드 및 보호 로직 보강"""
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, 'r', encoding='utf-8-sig') as f:
                    content = f.read().strip()
                    if not content:
                        raise ValueError("File is empty")
                    data = json.loads(content)
                
                # 필수 필드 존재 여부 확인
                if 'cash' in data and 'portfolio' in data:
                    self.state = data
                    # 신규 필드 마이그레이션
                    self.state.setdefault('initial_cash', self.initial_cash)
                    # state가 정본이다 — 리셋이 생성자 기본값과 다른 금액으로
                    # 바뀌었으면 self.initial_cash(분모로 쓰는 인스턴스 속성)도
                    # 따라가야 한다. 안 그러면 profit_rate·turnover가 옛 기본값
                    # 기준으로 계산된다.
                    self.initial_cash = self.state['initial_cash']
                    self.state.setdefault('peak_nav', data.get('cash', self.initial_cash))
                    self.state.setdefault('total_fees', 0)
                    self.state.setdefault('daily_trades', [])
                    self.state.setdefault('history', [self.initial_cash])
                    
                    # 포트폴리오 내 고점 데이터 보정
                    for code, item in self.state['portfolio'].items():
                        item.setdefault('peak_price', item.get('avg_price', 0))

                    self.state.setdefault('cooldown_codes', {})
                    
                    print(f"[Sim] {self.name} 상태 로드 성공 (잔고: {self.state['cash']:,}원)")
                else:
                    # 필드가 부족한 경우 부분 복구 시도 (초기화 대신 최대한 유지)
                    print(f"[Warning] {self.name} 필수 필드 누락. 데이터 보정 시도.")
                    self.state = data
                    self.state.setdefault('cash', self.initial_cash)
                    self.state.setdefault('portfolio', {})
            except Exception as e:
                print(f"[Critical] {self.name} 상태 파일 손상 ({e}). 백업을 확인하세요.")
                # 파일이 깨진 경우 즉시 초기화하지 않고 일단 멈추거나 기본값 설정
                self.reset_state()
        else:
            print(f"[Info] {self.name} 신규 시뮬레이터 시작 (기존 파일 없음)")
            self.reset_state()


    OBSERVATION_KEY = 'observations'

    def observation_log(self):
        """관찰 기록 전용 목록. `history`와 섞지 않는다.

        관찰 심(17·18·19)이 국면·단계 변화를 `history`에 쌓고 있었다. 그런데
        `history`는 **NAV 숫자 배열**이다(위 템플릿의 `[cash]`, load_state의
        `setdefault('history', [initial_cash])`). 그래서 두 가지가 섞였다:
          - 목록 첫 원소가 초기자본 숫자다 — 관찰 기록에 `0`이 한 줄 박힌다
          - 이름이 거짓이 된다(숫자 시계열이라고 적힌 자리에 dict가 들어간다)

        옛 기록은 처음 호출될 때 한 번 옮긴다. 비어 있을 때만 옮기므로 반복
        호출해도 중복되지 않는다.

        ⚠ 리셋은 여전히 이 기록을 지운다 — `buildResetState`가 템플릿 전체를
        새로 쓰고 옛 상태를 보지 않는다. 그건 리셋 경로를 고쳐야 하는 별개 일이다.
        """
        log = self.state.setdefault(self.OBSERVATION_KEY, [])
        old = self.state.get('history')
        if not log and isinstance(old, list):
            moved = [x for x in old if isinstance(x, dict)]
            if moved:
                log.extend(moved)
                kept = [x for x in old if not isinstance(x, dict)]
                self.state['history'] = kept or [self.initial_cash]
        return log

    def reset_state(self):
        """[V8.6.2 Hotfix] 5,000,000원 클린 시작"""
        print(f"[Sim] {self.name} 상태를 {self.initial_cash:,}원으로 초기화합니다.")
        self.state = initial_state(self.initial_cash)
        
        # [Fix] 상태 초기화 시 기존 로그 및 CSV 파일도 함께 삭제하여 히스토리 불일치 해결
        if os.path.exists(self.log_file):
            try:
                os.remove(self.log_file)
            except Exception as e:
                print(f"[Warning] {self.name} 로그 파일 삭제 실패: {e}")
                
        if os.path.exists(self.csv_file):
            try:
                os.remove(self.csv_file)
            except Exception as e:
                print(f"[Warning] {self.name} CSV 파일 삭제 실패: {e}")
                
        self.save_state()

    def save_state(self, current_prices=None):
        """상태 및 실시간 분석 통계 영속성 저장"""
        try:
            current_nav = self.state['cash'] + self.state['invested']
            if current_nav > self.state.get('peak_nav', 0):
                self.state['peak_nav'] = current_nav
            
            # [V8.9.9.12] 저장 시점에 통계를 계산하여 포함 (Radar Chart 연동용)
            # [V8.9.9.35 Fix] 저장 시점에 통계를 계산하여 포함 (수익률 동기화 필수)
            # [Fix] current_prices가 제공된 경우(run() 종료 시)에만 통계 갱신 — buy/sell 중복 파싱 제거
            if current_prices is not None:
                try:
                    stats = self.calculate_stats(current_prices)
                    full_stats = self.get_normalized_stats(current_prices)
                    
                    self.state['raw_stats'] = stats
                    self.state['normalized_stats'] = full_stats['normalized']
                    
                    calc_fees = stats.get('total_fees', 0)
                    if calc_fees > self.state.get('total_fees', 0):
                        self.state['total_fees'] = calc_fees
                except Exception as e:
                    print(f"[Sim Warning] {self.name} 성과 지표 업데이트 건너뜀: {e}")

        except Exception as e:
            print(f"[Sim Critical] {self.name} 상태 필드 접근 오류: {e}")

        # 어떠한 경우에도 파일은 최대한 저장 시도
        try:
            with open(self.state_file, 'w', encoding='utf-8') as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[Sim Critical] {self.name} 파일 쓰기 실패: {e}")

    def log_trade(self, action, code, name, quantity, price, reason, roi_pct=None, roi_amount=None):
        """매매 이력 기록 (CSV append only — JSON 이중 기록 제거로 I/O 최적화)

        roi 두 열은 **사유 뒤**에 있다. 앞에 끼우면 기존 파일의 7번째 값(사유)이
        roi로 읽혀 기록이 통째로 어긋난다. 뒤에 두면 구 포맷 행은 그 두 값이
        비어 있는 것으로 읽히고(=모른다), 헤더 한 줄만 승급하면 된다.

        대시보드가 이 열 이름으로 값을 찾는다(src/lib/trade-history-csv.ts).
        한쪽만 바꾸면 조용히 어긋나는 경계다.
        """
        timestamp = get_kst_now().strftime('%Y-%m-%d %H:%M:%S')
        ensure_csv_header(self.csv_file)
        with open(self.csv_file, 'a', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([
                timestamp, f"{name}({code})", action,
                int(price), quantity, int(quantity * price), reason,
                # 모르는 값은 빈 칸이다. 0을 쓰면 '실현손익 0원'과 구분이 사라진다.
                '' if roi_pct is None else f"{roi_pct:+.2f}",
                '' if roi_amount is None else int(round(roi_amount)),
            ])

    def buy(self, code, name, price, quantity, reason=""):
        """매수 로직: 포트폴리오 즉시 업데이트 및 저장"""
        cost = quantity * price
        fee = cost * self.BUY_FEE_RATE
        total_cost = cost + fee
        if self.state['cash'] < total_cost:
            # 통째로 거부하는 대신 **살 수 있는 만큼으로 줄인다.** 거부하면 그 칸이
            # 통째로 비어 투입률이 떨어지는데, 줄여 사면 남은 현금만큼은 일한다.
            # 분산(5종목)과 투입률을 둘 다 지키는 유일한 방법이다.
            #
            # 0.20 × 5 = 100%라 평소에는 거의 발동하지 않는다 — 수수료와 주수
            # 올림 오차로 막내가 몇 원 모자랄 때만 탄다. 발동이 잦아지면 비중이
            # 과한 것이니 로그 빈도를 그 신호로 쓴다. 0.23(합 115%)으로 재면
            # 막내가 9%짜리 반쪽이 되고 최대/최소가 2.55배로 벌어졌다.
            #
            # 1주도 못 사면 그때는 False다 — 비싼 종목에서 난다.
            affordable = int(self.state['cash'] / (price * (1 + self.BUY_FEE_RATE))) if price > 0 else 0
            if affordable <= 0:
                return False
            print(f"[{self.name}] 매수 축소 {code} {quantity}주 → {affordable}주 "
                  f"@{price:,.0f} (현금 {self.state['cash']:,.0f}) — "
                  f"비중 상한이 100%를 넘어 막내를 현금에 맞췄다")
            quantity = affordable
            cost = quantity * price
            fee = cost * self.BUY_FEE_RATE
            total_cost = cost + fee
        self.state['cash'] -= total_cost
        self.state['invested'] += cost
        self.state['total_fees'] = self.state.get('total_fees', 0) + fee # 수수료 누적
        if 'raw_stats' in self.state:
            self.state['raw_stats']['cash'] = self.state['cash']
        if code in self.state['portfolio']:
            old_item = self.state['portfolio'][code]
            old_q = old_item['quantity']
            old_p = old_item.get('avg_price', old_item.get('price', 0))
            new_q = old_q + quantity
            new_p = ((old_q * old_p) + cost) / new_q
            self.state['portfolio'][code]['quantity'] = new_q
            self.state['portfolio'][code]['avg_price'] = new_p
            # 평균 단가가 바뀌어도 고점은 초기화하지 않거나 유지 (전략에 따라 다름)
            if price > self.state['portfolio'][code].get('peak_price', 0):
                self.state['portfolio'][code]['peak_price'] = price
        else:
            self.state['portfolio'][code] = {
                "name": name, 
                "quantity": quantity, 
                "avg_price": price, 
                "entry_date": get_kst_now().strftime('%Y-%m-%d'),
                "peak_price": price,
                "is_scaled_out": False  # [Sim 3용] 분할 매수/매도 여부
            }
        self.log_trade("BUY", code, name, quantity, price, reason)
        self.save_state()
        return True

    @classmethod
    def sell_tax_rate(cls, code):
        """매도 거래세율. 면세 ETF(fees.TAX_EXEMPT_ETF_CODES)면 0, 아니면 이 심의 세율."""
        return 0.0 if code in fees.TAX_EXEMPT_ETF_CODES else cls.SELL_TAX_RATE

    def sell(self, code, price, quantity=None, reason=""):
        """매도 로직: 포트폴리오 즉시 업데이트 및 저장"""
        if code not in self.state['portfolio']: return False
        p_item = self.state['portfolio'][code]
        q_to_sell = quantity if quantity is not None else p_item['quantity']
        q_to_sell = min(q_to_sell, p_item['quantity'])
        gross = q_to_sell * price
        fee = gross * self.SELL_FEE_RATE
        tax = gross * self.sell_tax_rate(code)
        net = gross - fee - tax
        self.state['total_fees'] = self.state.get('total_fees', 0) + (fee + tax)
        avg_price = p_item.get('avg_price', 0)
        is_win = net > (q_to_sell * avg_price)
        self.state['cash'] += net
        self.state['invested'] = max(0, self.state['invested'] - (q_to_sell * avg_price))
        if 'raw_stats' in self.state:
            self.state['raw_stats']['cash'] = self.state['cash']
        today_str = get_kst_now().strftime('%Y-%m-%d')
        self.state.setdefault('daily_trades', []).append({"date": today_str, "is_win": is_win})
        if q_to_sell >= p_item['quantity']:
            del self.state['portfolio'][code]
        else:
            self.state['portfolio'][code]['quantity'] -= q_to_sell
            self.state['portfolio'][code]['is_scaled_out'] = True # 일부 매도 발생 시 플래그 설정
        # 실현 ROI: 원가 대비 실수령. 원가를 모르면(평단 0) 만들지 않는다 — 측정 불가다.
        # 매도측 비용(수수료·세금)은 반영되고 매수 수수료는 안 들어간다:
        # buy()가 평단을 체결가로만 만들기 때문이다(매수 수수료는 현금에서만 빠진다).
        cost_basis = q_to_sell * avg_price
        roi_amount = (net - cost_basis) if cost_basis > 0 else None
        roi_pct = (roi_amount / cost_basis * 100) if roi_amount is not None else None
        self.log_trade("SELL", code, p_item['name'], q_to_sell, price, reason,
                       roi_pct=roi_pct, roi_amount=roi_amount)
        self.save_state()
        return True

    def update_peak_prices(self, current_prices):
        """[V2] 모든 보유 종목의 고점(Peak)을 실시간 업데이트"""
        updated = False
        for code, p_item in self.state['portfolio'].items():
            curr_p = current_prices.get(code, 0)
            if curr_p > p_item.get('peak_price', 0):
                p_item['peak_price'] = curr_p
                updated = True
        if updated:
            self.save_state()

    @staticmethod
    def calculate_atr(closes: list, period: int = 5) -> float:
        """[V60.1 Patch] 변동성(ATR) 계산 및 하한값(Fallback) 설정"""
        if len(closes) < 2:
            return 1.0 # 최소 변동폭 1원 설정 (나누기 0 방지)
        
        diffs = []
        for i in range(1, len(closes)):
            diffs.append(abs(closes[i] - closes[i-1]))
        
        if not diffs: return 1.0
        atr = sum(diffs[-period:]) / len(diffs[-period:])
        return max(atr, 1.0) # ATR이 0이 되지 않도록 보장

    @staticmethod
    def tick_power_outage(candidates: list) -> bool:
        """이번 런에서 체결강도 측정이 통째로 죽었는가.

        후보가 없으면 장애가 아니다 — 0/0을 장애로 부르면 조용한 날마다 운다.
        """
        return bool(candidates) and all(not c.get('tick_power') for c in candidates)

    @staticmethod
    def validate_tick_power(stock_data: dict, threshold: float = 120.0,
                            outage: bool = False) -> bool:
        """[V60.0] 수급의 힘(체결강도)이 임계치를 넘는지 확인합니다.
        KIS API 실패로 0.0인 경우, 데이터 없음 ≠ 수급 나쁨이므로 조건 스킵(통과).

        [2026-08-12] 단, **전량 결손(outage)이면 면제하지 않는다.** 개별 종목의 0은
        종목 사정(신규상장·거래정지)일 수 있지만, 런 전체가 0인 건 측정이 죽었다는
        뜻이고 그때 면제는 게이트를 통째로 없앤다. 실제로 inquire-ccnl 응답을
        dict로 잘못 읽던 동안 이 조건이 한 달 넘게 존재하지 않았는데, 그 사실이
        로그에는 '정상 통과'로 보였다. 면제의 방향이 매수를 더 내보내는 쪽이라
        더 나빴다.
        """
        tp = float(stock_data.get('tick_power', 0.0) or 0.0)
        if tp == 0.0:
            return not outage
        return tp >= threshold

    @staticmethod
    def calculate_adx(closes: list) -> float:
        """
        [V2] ADX (Average Directional Index) 근사치 계산 (Efficiency Ratio 사용)
        - closes: 최근 종가 리스트 (과거 -> 최신)
        - 반환값: 0 ~ 100 사이의 추세 강도. 20 미만은 횡보, 25 이상은 강한 추세장으로 판단.
        """
        if len(closes) < 2:
            return 0.0
            
        direction = abs(closes[-1] - closes[0])
        volatility = sum(abs(closes[i] - closes[i-1]) for i in range(1, len(closes)))
        
        if volatility == 0:
            return 0.0
            
        er = direction / volatility
        return er * 100.0

    def add_cooldown(self, code: str, days: int):
        """손절 후 재진입 금지 기간 등록. expire 당일은 아직 쿨다운 해제 안 됨."""
        expire = (get_kst_date() + timedelta(days=days)).isoformat()
        self.state.setdefault('cooldown_codes', {})[code] = expire
        self.save_state()

    @staticmethod
    def cooldown_active(cooldown_codes, code):
        exp = cooldown_codes.get(code)
        return bool(exp) and get_kst_date().isoformat() < exp

    def is_in_cooldown(self, code: str) -> bool:
        """쿨다운 기간 중이면 True (expire date 당일부터 재진입 허용)."""
        return self.cooldown_active(self.state.get('cooldown_codes', {}), code)

    def get_universe(self):
        """심 전용 1차 스크리닝 유니버스. None이면 공통 버즈 후보 사용."""
        return None

    @staticmethod
    def calc_period_change(closes: list) -> float:
        """[Sim4/6] 기간 변동률(%). 프로덕션 후보에 period_change_rate가 없어 호출부가 넘긴 종가 리스트로 계산."""
        if not closes or len(closes) < 2:
            return 0.0
        start = closes[0]
        end = closes[-1]
        if start <= 0:
            return 0.0
        return (end - start) / start * 100.0

    @staticmethod
    def parse_change_rate(stock_data: dict) -> float:
        """당일 등락률을 실수로 정제. change_rate는 '±X.XX%' 문자열로 저장됨."""
        cr = stock_data.get('change_rate', stock_data.get('daily_change_rate', 0))
        if isinstance(cr, str):
            try:
                return float(cr.replace('%', '').replace('+', '').strip())
            except ValueError:
                return 0.0
        return float(cr or 0)

    def check_trailing_stop(self, code, current_price, activation_pct=5.0, callback_pct=3.0):
        """
        [V2] 수익률이 activation_pct 이상 도달 후 고점 대비 callback_pct 하락 시 매도 신호
        """
        if code not in self.state['portfolio']: return False
        p_item = self.state['portfolio'][code]
        
        avg_p = p_item.get('avg_price', 0)
        peak_p = p_item.get('peak_price', avg_p)
        if avg_p <= 0: return False
        
        profit_rate = (current_price - avg_p) / avg_p * 100
        drop_from_peak = (peak_p - current_price) / peak_p * 100 if peak_p > 0 else 0
        
        # 수익이 한번이라도 5%를 찍었고, 고점에서 3% 빠지면 익절 실행
        if profit_rate >= activation_pct or peak_p > (avg_p * (1 + activation_pct/100)):
            if drop_from_peak >= callback_pct:
                return True
        return False

    def _load_trade_logs(self):
        """CSV에서 매매 기록을 파싱합니다. **CSV가 유일한 소스다.**

        예전에는 `sim_<name>_log.json`이 있으면 그쪽을 우선했다(마이그레이션 호환).
        그런데 그 파일을 쓰는 코드는 이미 없어서(reset에서 지우기만 한다), writer
        없는 파일이 reader를 가로채는 구조였다 — 어느 배포 목록·제외 목록에도 없어
        누가 올려도 아무도 모르고, 승률·수익률이 여기서 나오므로 가려진 순간
        대시보드의 성과 숫자가 통째로 낡은 사본이 된다(2026-08-09 제거).
        """
        logs = []
        if os.path.exists(self.csv_file):
            try:
                with open(self.csv_file, 'r', encoding='utf-8-sig') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        symbol = row.get('symbol', '')
                        code = symbol.split('(')[-1].rstrip(')') if '(' in symbol else symbol
                        logs.append({
                            'code': code,
                            'action': row.get('action', 'BUY'),
                            'price': float(row.get('price', '0').replace(',', '')),
                            'quantity': int(row.get('quantity', 0)),
                            'amount': float(row.get('total_amount', '0').replace(',', '')),
                            'timestamp': row.get('timestamp', '')
                        })
            except Exception as e:
                print(f"[Sim Warning] {self.name} CSV 파싱 실패: {e}")
        return logs

    def calculate_stats(self, current_prices=None):
        """성과 지표 정밀 산출"""
        current_prices = current_prices or {}
        eval_invested = 0
        for code, item in self.state['portfolio'].items():
            cur_p = current_prices.get(code, item.get('avg_price', item.get('price', 0)))
            eval_invested += (item['quantity'] * cur_p)
        current_nav = self.state['cash'] + eval_invested
        
        logs = self._load_trade_logs()
        
        win_rate = 0
        pf = 1.0
        turnover = 0
        freq = 0
        total_fees = self.state.get('total_fees', 0)
        
        if logs:
            trades = []
            temp_avg = {}
            total_volume = 0
            for l in logs:
                c = l.get('code', '')
                q = l.get('quantity', 0)
                p = l.get('price', 0)
                amt = l.get('amount', p * q)
                total_volume += amt
                action = l.get('action', 'BUY')
                
                if action == "BUY":
                    if c not in temp_avg:
                        temp_avg[c] = {'qty': q, 'avg_price': p}
                    else:
                        old_q = temp_avg[c]['qty']
                        old_p = temp_avg[c]['avg_price']
                        new_q = old_q + q
                        new_p = ((old_q * old_p) + (p * q)) / new_q if new_q > 0 else p
                        temp_avg[c] = {'qty': new_q, 'avg_price': new_p}
                elif action == "SELL":
                    if c in temp_avg and temp_avg[c]['qty'] > 0:
                        buy_p = temp_avg[c]['avg_price']
                        pl = (p - buy_p) * q
                        trades.append(pl)
                        temp_avg[c]['qty'] = max(0, temp_avg[c]['qty'] - q)
            
            if trades:
                win_rate = (len([t for t in trades if t > 0]) / len(trades) * 100)
                gp = sum([t for t in trades if t > 0])
                gl = abs(sum([t for t in trades if t < 0]))
                pf = gp / gl if gl > 0 else (99.0 if gp > 0 else 1.0)
            
            # 자본 회전율: 총 거래대금 / 초기자본
            turnover = total_volume / self.initial_cash if self.initial_cash > 0 else 0
            
            # 거래 빈도: 시작일로부터 현재까지 하루 평균 거래 횟수
            try:
                if len(logs) > 0:
                    start_date = datetime.datetime.strptime(logs[0]['timestamp'], '%Y-%m-%d %H:%M:%S')
                    now_kst = get_kst_now().replace(tzinfo=None)
                    days = (now_kst - start_date).days + 1
                    freq = len(logs) / days
            except Exception as e:
                print(f"[Sim Warning] {self.name} 거래빈도 계산 실패: {e}")
                freq = len(logs)
 
            # [V8.9.9.14] 수수료 소급 계산 (state에 수수료가 0인 경우 로그 기반 추정)
            if total_fees == 0 and total_volume > 0:
                # 평균 거래 수수료+세금 약 0.1%(매수 0.015, 매도 0.2) -> 평균 0.1% 적용
                total_fees = total_volume * 0.001 
            
        mdd = 0
        peak = self.state.get('peak_nav', current_nav)
        if current_nav > peak:
            peak = current_nav
            self.state['peak_nav'] = peak
        mdd = (peak - current_nav) / peak * 100 if peak > 0 else 0
        
        return {
            "cash": self.state['cash'],
            "total_asset": current_nav,
            "profit_rate": ((current_nav - self.initial_cash) / self.initial_cash) * 100 if self.initial_cash > 0 else 0,
            "holdings_count": len(self.state['portfolio']),
            "win_rate": win_rate,
            "profit_factor": pf,
            "mdd": mdd,
            "turnover": turnover,
            "frequency": freq,
            "total_fees": total_fees,
            "current_prices": current_prices
        }

    def get_normalized_stats(self, current_prices=None):
        """[V8.9.9.12] 5대 지표 분석 결과 정규화 (Radar Chart용)"""
        raw = self.calculate_stats(current_prices)
        norm = {
            "승률": min(100, max(0, raw['win_rate'])),
            "수익팩터": min(100, raw['profit_factor'] * 20),
            "MDD": max(0, 100 - raw['mdd'] * 3), 
            "거래빈도": min(100, raw['frequency'] * 5), 
            "자본회전율": min(100, raw['turnover'] * 2)
        }
        return {"raw": raw, "normalized": norm, "portfolio": self.state['portfolio']}

    def calc_nav(self, current_prices=None):
        """사이징 기준 자본 = 현금 + 보유 평가액.

        분모를 initial_cash로 고정하면 수익금이 영구 유휴 현금으로 남고(재투자 불가),
        손실 후에는 반대로 과투입된다. 시세 조회 실패는 0이 아니라 취득원가로 폴백한다
        (0 폴백 시 NAV가 꺼져 사이징이 근거 없이 쪼그라듦).
        """
        current_prices = current_prices or {}
        equity = 0
        for code, item in self.state['portfolio'].items():
            px = current_prices.get(code) or item.get('avg_price', item.get('price', 0))
            equity += item['quantity'] * px
        return self.state['cash'] + equity

    def _view(self, current_prices=None):
        """decide 함수에 넘길 읽기 전용 상태 뷰."""
        return {
            'portfolio': self.state['portfolio'],
            'cash': self.state['cash'],
            'initial_cash': self.initial_cash,
            'nav': self.calc_nav(current_prices),
            'cooldown_codes': self.state.get('cooldown_codes', {}),
            'price_history': getattr(self, 'price_history', None) or {},
        }

    def _apply(self, orders, current_prices=None):
        """decide가 반환한 Order 리스트를 실제 매매로 실행."""
        for o in orders:
            if o['action'] == 'BUY':
                # 반환값을 버리면 안 된다. `buy()`는 현금이 모자라면 False만 돌려주고
                # 아무 흔적을 남기지 않는다 — 주문은 만들어졌는데 체결이 없으니
                # 로그에서 "신호가 없어 안 샀다"와 구분되지 않는다.
                #
                # `buy()`가 모자란 칸을 현금에 맞춰 줄이므로 여기까지 오는 건
                # **1주도 못 사는 경우뿐**이고, 그건 비싼 종목에서만 난다.
                if not self.buy(o['code'], o['name'], o['price'], o['quantity'],
                                reason=o.get('reason', '')):
                    cost = o['quantity'] * o['price']
                    print(f"[{self.name}] 매수 불발 {o['code']} {o['quantity']}주 "
                          f"@{o['price']:,.0f} (필요 {cost:,.0f} / 현금 "
                          f"{self.state.get('cash', 0):,.0f}) — 1주도 못 산다")
                    continue
                if o.get('playbook') and o['code'] in self.state['portfolio']:
                    self.state['portfolio'][o['code']]['playbook'] = o['playbook']
            elif o['action'] == 'SELL':
                self.sell(o['code'], o['price'], quantity=o.get('quantity'), reason=o.get('reason', ''))
                if o.get('mark_partial') and o['code'] in self.state['portfolio']:
                    self.state['portfolio'][o['code']]['partial_sold'] = True
                    self.state['portfolio'][o['code']]['partial_sold_date'] = get_kst_date().isoformat()
            if o.get('cooldown'):
                self.add_cooldown(o['code'], o['cooldown'])
