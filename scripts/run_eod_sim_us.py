"""US 심 EOD 워치리스트 배치 — 하루 1회, 미국장 마감 이후 실행.

무거운 계산(US Sim1: 추세 템플릿·VCP 압축·실적 가속, US Sim2: 채널 상단/하단·ATR)을
여기서 끝내고 심마다 자기 워치리스트 파일에 남긴다. 장중 루프(us_trade_loop.py)는
그 파일만 읽고 실시간가로 진입/청산 문턱만 본다(program-trading-parity 원칙).

야후 OHLCV는 종목당 한 번만 받아 두 심 판정에 같이 쓴다(호출을 두 배로 늘리지
않는다). 두 판정은 서로 독립이다 — US Sim1이 탈락해도 US Sim2는 별도로 평가한다.
SEC EDGAR는 US Sim1의 추세 템플릿을 통과한 종목에만 조회한다(유니버스 전체에
펀더멘털을 조회하면 EDGAR 콜이 수백~수천 건이 된다). US Sim2는 펀더멘털이 필요
없다 — 대신 EOD 시점의 평균거래대금으로 후보를 미리 좁힌다(모듈 docstring 참고,
장중 루프가 워치리스트 전 종목을 매 사이클 실시간 조회하므로 워치리스트가 커지면
타임아웃·야후 차단 리스크가 생긴다).

    PYTHONPATH=. python scripts/run_eod_sim_us.py
"""
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src import alerts  # noqa: E402
from src.data.us_universe import (  # noqa: E402
    fetch_us_universe, filter_universe, load_universe, save_universe)
from src.data.us_ohlcv import fetch_daily_ohlcv  # noqa: E402
from src.data.us_fundamentals import fetch_cik_map, fetch_eps_revenue_growth  # noqa: E402
from src.data.us_factors import compute_signals, fetch_company_facts  # noqa: E402
from src.data.us_short_interest import fetch_latest_short_interest  # noqa: E402
from src.strategy.simulators.us_calendar import watchlist_target_date  # noqa: E402
from src.strategy.simulators.us_sim1_minervini import (  # noqa: E402
    build_watchlist_entry as build_sim1_entry,
    save_watchlist as save_sim1_watchlist,
    _sma,
    _trend_template_ok,
    MA_EXIT_WINDOW as SIM1_MA_EXIT_WINDOW,
)
from src.strategy.simulators.us_sim2_donchian import (  # noqa: E402
    build_watchlist_entry as build_sim2_entry,
    cap_watchlist as cap_sim2_watchlist,
    save_watchlist as save_sim2_watchlist,
    CHANNEL_DAYS as SIM2_CHANNEL_DAYS,
)
from src.strategy.simulators.us_sim3_liquidity import (  # noqa: E402
    build_watchlist as build_sim3_watchlist,
    save_watchlist as save_sim3_watchlist,
)
from src.strategy.simulators import us_sim4_avoid as sim4  # noqa: E402

MIN_HISTORY_DAYS = 220

# 일봉을 못 받은 종목이 이만큼 쌓이면 유니버스가 썩기 시작한 것으로 본다.
# 폴백이 정상 상태가 된 뒤(2026-12-18, 나스닥이 Actions IP를 차단) 판정 대상을
# 날짜에서 내용으로 옮긴 결과다 — "스크리너가 또 실패했다"는 매 런 같은 사실이라
# 정보가 없지만, 이 카운터는 상폐·티커 불일치가 쌓이면 **실제로 오른다**.
# 20건 = 993종목의 약 2%. 2026-12-18 실측 베이스라인은 0건이다(런 로그에
# `종목 조회 실패 N건` 줄이 한 번도 안 찍혔다 — `if failures:` 조건이라 0이면 안 나온다).
OHLCV_FAILURE_ALERT_MIN = 20

# 미수신이 유니버스의 이 비율을 넘으면 원인이 유니버스가 아니다. net.FAST는
# breaker_streak=3이라 야후가 429·장애를 내면 차단기가 열리고, 열린 동안은 종목당
# 0.15초 슬립뿐이므로 **수백 건이 즉시 실패로 누적된다**(같은 증폭 사례: 스크래퍼
# 348/395 중 breaker_open 324). 그걸 "유니버스가 낡았다"로 부르면 사람이 갱신
# 스크립트를 돌려 보고 겹침 100%를 확인하는 헛걸음을 하고, 걷어내려던 도배가
# 트리거만 바꿔 되살아난다. 둘은 대응이 다르므로 알림도 달라야 한다.
OHLCV_FAILURE_BROKEN_RATIO = 0.5

# fetch_fundamentals(SEC EDGAR) 한 콜이 내부적으로 최대 4개 HTTP 요청을 낸다.
# SEC 정책상 10 req/s 이하를 지켜야 하므로, 트렌드 템플릿을 통과해 실제로
# EDGAR를 호출하는 종목마다 호출 직후 슬립을 준다.
FUNDAMENTALS_RATE_LIMIT_SLEEP_SEC = 0.15

# 야후 비공식 API는 지속적인 고속 요청에 429로 소프트 차단을 건다.
# 유니버스 전체(최대 1000종목)를 무지연으로 때리지 않도록 종목마다 슬립을 준다.
YAHOO_RATE_LIMIT_SLEEP_SEC = 0.15


def build_watchlists_for_universe(universe, cik_map, fetch_ohlcv, fetch_fundamentals,
                                  sim1_held=(), avg_volumes=None, stats=None):
    """오케스트레이션. 네트워크 함수는 주입 — 테스트에서 모킹한다.

    반환: (sim1_watchlist, sim2_watchlist, sim3_watchlist). 세 판정은 서로 독립이라
    한쪽이 탈락해도 다른 쪽은 계속 평가한다.

    US Sim3(기준선)은 판정이 없다 — 여기서 모은 (심볼, 이름, 평균거래대금)을
    그대로 정렬해 상위 N을 뽑을 뿐이다. 그래서 추가 네트워크 호출이 0이다.

    sim1_held: US Sim1이 지금 보유 중인 심볼. 진입 자격을 잃어도 ma50만 실은
    **청산 판정용** 항목으로 워치리스트에 남긴다(pivot_price=None이라 다시 살
    수는 없다). 안 그러면 50일선 이탈 청산이 구조적으로 발화하지 않는다 —
    _trend_template_ok가 `price > ma50`을 요구하므로 50일선을 깬 종목은
    정의상 워치리스트에 못 오르기 때문이다.

    avg_volumes: dict를 주면 {심볼: 최근 20일 평균 거래량(주)}을 채운다. US Sim4가
    공매도 잔고를 '며칠치 거래량인가'로 바꾸는 데 쓴다 — 이미 받은 일봉에서 나오므로
    추가 호출이 없다."""
    out1 = {}
    out2 = {}
    liquidity_rows = []
    failures = 0
    for row in universe:
        symbol = row['symbol']
        # 상장폐지·신규상장·티커 표기 불일치는 1000종목 규모에선 늘 몇 건 나온다.
        # 한 종목의 조회 실패가 배치 전체를 죽이면 그날 워치리스트가 통째로 빈다.
        try:
            bars = fetch_ohlcv(symbol)
        except Exception:
            failures += 1
            bars = None
        time.sleep(YAHOO_RATE_LIMIT_SLEEP_SEC)
        if bars is None or len(bars) < MIN_HISTORY_DAYS:
            continue
        closes = [b['close'] for b in bars]
        price = closes[-1]
        daily_closes = closes[:-1]
        w52_window = bars[-252:] if len(bars) >= 252 else bars
        w52_hgpr = max(b['high'] for b in w52_window)
        w52_lwpr = min(b['low'] for b in w52_window)
        name = row.get('name', symbol)

        # 두 심이 공유하는 평균거래대금(최근 SIM2_CHANNEL_DAYS일, 종가×거래량 평균).
        # 장중 루프의 실시간 amount(당일 누적 거래량×가격)는 개장 직후 몇 시간은
        # 실제 유동성과 무관하게 작게 나온다 — 여기서 계산한 EOD 값을 흐름·청산
        # 게이트의 유동성 문턱으로 쓰고, 실시간 amount는 거래대금 급증(z-score)
        # 판정에만 남긴다.
        volumes = [b.get('volume') or 0 for b in bars[:-1]]
        recent_dollar = [c * v for c, v in zip(daily_closes[-SIM2_CHANNEL_DAYS:],
                                                volumes[-SIM2_CHANNEL_DAYS:])]
        avg_dollar_volume = sum(recent_dollar) / len(recent_dollar) if recent_dollar else 0.0
        if avg_volumes is not None:
            recent_volume = [v for v in volumes[-SIM2_CHANNEL_DAYS:] if v]
            if recent_volume:
                avg_volumes[symbol] = sum(recent_volume) / len(recent_volume)

        # US Sim3(기준선) — 판정 없이 전 종목을 모아 두고, 아래에서 상위 N만 남긴다.
        liquidity_rows.append((symbol, name, avg_dollar_volume))

        # US Sim1 — 추세 템플릿 통과 종목만 EDGAR 조회.
        if _trend_template_ok(price, daily_closes, w52_hgpr, w52_lwpr):
            cik = cik_map.get(symbol)
            if cik:
                fund = fetch_fundamentals(cik)
                time.sleep(FUNDAMENTALS_RATE_LIMIT_SLEEP_SEC)
                entry1 = build_sim1_entry({
                    'symbol': symbol, 'name': name, 'price': price,
                    'daily_closes': daily_closes, 'w52_hgpr': w52_hgpr, 'w52_lwpr': w52_lwpr,
                    'eps_growth_yoy': fund.get('eps_growth_yoy'),
                    'revenue_growth_yoy': fund.get('revenue_growth_yoy'),
                    'avg_dollar_volume': avg_dollar_volume,
                })
                if entry1:
                    out1[symbol] = entry1

        # US Sim1 보유 종목은 위에서 탈락했어도 ma50만 실어 남긴다 — 청산 전용.
        if symbol in sim1_held and symbol not in out1:
            ma50 = _sma(closes, SIM1_MA_EXIT_WINDOW)
            if ma50 is not None:
                out1[symbol] = {'name': name, 'pivot_price': None, 'ma50': ma50,
                                'avg_dollar_volume': avg_dollar_volume}

        # US Sim2 — 펀더멘털 불필요. 위에서 이미 계산한 평균거래대금으로 후보를 좁힌다.
        entry2 = build_sim2_entry(name, daily_closes, avg_dollar_volume)
        if entry2:
            out2[symbol] = entry2
    if stats is not None:
        # 대입이지 누적이 아니다 — 같은 dict를 재사용해도 이번 런의 값이어야 한다.
        stats['failures'] = failures
    if failures:
        print(f'[EOD-US] 종목 조회 실패 {failures}건 (건너뜀)')
    # US Sim2는 셋업 판정을 통과한 종목이 수백 개가 된다(2026-08-26 실측 930).
    # 장중 루프의 호출 예산에 맞춰 거래대금 상위만 남긴다 — 판정 뒤에 자른다.
    capped2 = cap_sim2_watchlist(out2)
    if len(capped2) < len(out2):
        print(f'[EOD-US] US Sim2 워치리스트 {len(out2)}→{len(capped2)}종목 (거래대금 상위 상한)')
    return out1, capped2, build_sim3_watchlist(liquidity_rows)


# US Sim4 점수 산출이 믿을 만한지 가르는 하한. 풀이 이보다 얇거나 공매도 잔고가
# 이보다 비면 그 달 점수는 내지 않는다 — 절반만 채워진 순위로 40종목을 갈아치우는
# 것보다 지난달 목록을 한 달 더 드는 편이 낫다.
SIM4_MIN_POOL_RATIO = 0.8
SIM4_MIN_SHORT_COVERAGE = 0.8
# SEC 정책(10 req/s 이하). companyfacts는 종목당 한 번이다.
SIM4_FACTS_SLEEP_SEC = 0.15


def refresh_sim4_watchlist(universe, cik_map, avg_volumes, today, asof,
                           fetch_facts, fetch_short_interest, sleep=time.sleep):
    """US Sim4 감시목록. **달이 바뀔 때만** 점수를 새로 낸다. 반환: 상태 문자열.

    달이 같으면 직전 목록을 날짜만 바꿔 다시 쓴다(읽는 쪽이 날짜에 fail-closed다).
    새로 낼 수 없으면 직전 목록을 **옛 score_month 그대로** 이어 쓴다 — 그러면 심은
    교체하지 않고 보유를 유지한다. 지어낸 점수로 교체하지 않는다."""
    month = today[:6]
    prev = sim4.read_watchlist_file()
    prev_entries = prev.get('entries') if isinstance(prev.get('entries'), dict) else {}
    if prev_entries and prev.get('score_month') == month:
        sim4.save_watchlist(prev_entries, today, month, prev.get('meta'))
        return 'carried'

    def give_up(why):
        alerts.send_alert(
            '<b>US Sim4 점수 산출 실패 — 이번 달 교체 보류</b>\n\n'
            f'{why}\n\n'
            + ('지난달 목록을 그대로 둡니다(보유 유지).' if prev_entries
               else '직전 목록도 없어 이 심은 매매하지 않습니다.'))
        if prev_entries:
            sim4.save_watchlist(prev_entries, today, prev.get('score_month'), prev.get('meta'))
        return 'failed'

    try:
        si_date, short_interest = fetch_short_interest()
    except Exception as e:
        return give_up(f'공매도 잔고 조회 실패: {type(e).__name__}: {e}')

    # 한 회사(CIK)에 티커가 여럿 달린다 — 보통주 말고도 상장 채권·우선주(T의 TBB,
    # CMCSA의 CCZ)가 모회사 시총을 단 채 스크리너에 나온다. 2026-10-06 실제 실행에서
    # 그 둘이 상위 40에 들었다. SEC 목록에서 그 회사의 **첫 티커**만 보통주로 본다.
    primary = {}
    for ticker, cik in cik_map.items():
        primary.setdefault(cik, ticker)

    rows = []
    scanned = 0
    for row in sorted(universe, key=lambda r: -float(r.get('market_cap') or 0)):
        if len(rows) >= sim4.POOL_SIZE or scanned >= sim4.POOL_SIZE * 2:
            break
        symbol = row['symbol']
        cik = cik_map.get(symbol)
        if not cik:
            continue            # SEC에 보고하지 않는 종목(외국 상장사 ADR 일부)
        if primary[cik] != symbol:
            continue            # 같은 회사의 다른 증권(채권·우선주·다른 주식 클래스)
        scanned += 1
        facts = fetch_facts(cik)
        sleep(SIM4_FACTS_SLEEP_SEC)
        if facts is None:
            continue
        signals = compute_signals(facts, asof)
        signals['si_dtc'] = sim4.days_to_cover(short_interest.get(symbol), avg_volumes.get(symbol))
        if sum(1 for k in sim4.SCORE_SIGNALS if signals.get(k) is not None) < sim4.MIN_SIGNALS:
            continue
        rows.append({'code': symbol, 'name': row.get('name', symbol),
                     'market_cap': float(row['market_cap']), **signals})

    if len(rows) < SIM4_MIN_POOL_RATIO * sim4.POOL_SIZE:
        return give_up(f'재무 신호를 얻은 종목이 {len(rows)}개뿐입니다(필요 {sim4.POOL_SIZE}).')
    covered = sum(1 for r in rows if r['si_dtc'] is not None)
    if covered < SIM4_MIN_SHORT_COVERAGE * len(rows):
        return give_up(f'공매도 잔고가 붙은 종목이 {covered}/{len(rows)}개뿐입니다(결제일 {si_date}).')

    entries = sim4.build_watchlist(sim4.score_pool(rows))
    sim4.save_watchlist(entries, today, month,
                        {'short_interest_date': si_date, 'pool': len(rows),
                         'scored_on': asof.isoformat()})
    print(f'[EOD-US] US Sim4 점수 갱신 — 풀 {len(rows)}종목(SEC 조회 {scanned}), '
          f'공매도 잔고 {covered}종목(결제일 {si_date}), 감시목록 {len(entries)}종목')
    return 'scored'


def main():
    # 이 배치가 죽으면 다음 거래일 미국 심은 통째로 0건이 된다. 예외는 알린 뒤
    # 그대로 올린다 — 삼키면 잡이 초록으로 끝나 실패가 두 겹으로 묻힌다.
    # (2026-08-26: 08-24·08-25 두 번 다 유니버스 조회에서 죽었는데 이틀 동안
    #  아무도 몰랐다. 빨간 X가 Actions 로그에만 남았기 때문이다.)
    try:
        _run()
    except Exception as e:
        alerts.send_alert(
            '<b>US EOD 워치리스트 배치 실패</b>\n\n'
            f'{type(e).__name__}: {e}\n\n'
            '다음 거래일 미국 심은 한 건도 매매하지 않습니다.')
        raise


def resolve_universe(path: str) -> tuple[list[dict], bool]:
    """(유니버스, 직전 것을 쓴 건가).

    스크리너가 죽어도 워치리스트는 만든다. 2026-08-24·25에 나스닥 소프트 차단으로
    이 배치가 예외로 죽었고 미국 심 3개가 그 세션을 워치리스트 없이 보냈다 —
    매매도 손절도 0건이다.

    유니버스는 **상장 종목 목록**이라 하루 이틀 낡아도 거의 안 변한다. 워치리스트가
    아예 없는 것보다 낫다.

    **2026-12-18부터 폴백은 예외가 아니라 정상 상태다.** 나스닥이 GitHub Actions(Azure)
    출발 트래픽을 막아 runner에서 스크리너에 닿는 방법이 없고(read 60초를 줘도 무응답,
    같은 코드가 로컬에서는 0.7초에 성공), 유니버스는 분기 1회 수동 갱신으로 간다
    (scripts/refresh_us_universe.py). 그래서 여기서 알림을 보내지 않는다 — 매 런 같은
    사실을 알리면 하루 2통이 되고, 도배는 침묵과 같다.

    조용해지는 것은 **알림뿐이고 로그는 아니다.** 위 print가 사유를 남긴다. 그리고
    판정은 날짜가 아니라 내용으로 옮겼다 — 일봉을 못 받은 종목이
    OHLCV_FAILURE_ALERT_MIN건을 넘으면 _run이 알린다. 유니버스가 실제로 썩으면
    그 카운터가 먼저 오른다.
    """
    try:
        return filter_universe(fetch_us_universe(limit=1000)), False
    except Exception as e:
        # 알림은 지나가고 로그는 남는다. 2026-12-17~18 3연속 폴백 때 런 로그에
        # 원인이 한 줄도 없어 타임아웃·4xx·소프트 차단을 가를 수 없었다 —
        # 셋은 대응이 서로 다르다. load_universe가 또 터져도 사유는 남게 먼저 찍는다.
        print(f'[EOD-US] 유니버스 조회 실패({type(e).__name__}: {e})')
        prev = load_universe(path)
        if not prev:
            # 빈 유니버스로 "정상 종료"하면 워치리스트 0종목이 정상처럼 보인다.
            raise RuntimeError(
                f'유니버스 조회 실패({type(e).__name__}: {e})이고 직전 유니버스도 '
                '없다 — 워치리스트를 만들 수 없다.') from e
        return prev, True


def load_sim1_holdings(data_dir: str) -> set:
    """US Sim1이 지금 보유 중인 심볼. 없으면 빈 집합(그날은 종전 동작).

    시뮬레이터를 인스턴스화하지 않는다 — BaseSimulator.load_state는 상태 파일이
    없으면 reset_state로 넘어가 거래 이력 CSV를 지운다. 여기서는 읽기만 한다.
    파일명 규칙은 BaseSimulator.__init__(sim_<name.lower()>_state.json)와 같다."""
    path = os.path.join(data_dir, 'sim_us1minervini_state.json')
    try:
        with open(path, encoding='utf-8-sig') as f:
            held = set((json.load(f).get('portfolio') or {}).keys())
    except Exception as e:
        # 조용히 빈 집합으로 넘어가면 청산 지표가 빠진 채 초록으로 끝난다.
        print(f'[EOD-US] US Sim1 상태를 못 읽었다({type(e).__name__}: {e}) — '
              '보유 종목 청산 지표(ma50)가 워치리스트에 실리지 않는다')
        return set()
    print(f'[EOD-US] US Sim1 보유 {len(held)}종목 — 청산 지표를 워치리스트에 함께 싣는다')
    return held


def _run():
    data_dir = os.path.join(os.path.dirname(__file__), '..', 'data')
    universe_path = os.path.join(data_dir, 'us_universe.json')
    universe, stale = resolve_universe(universe_path)
    if not stale:
        # 폴백일 때는 저장하지 않는다 — 같은 내용을 다시 쓰면 커밋 시각이 갱신돼
        # 신선도 감사가 "방금 갱신됨"으로 속는다.
        save_universe(universe, universe_path)
    print(f'[EOD-US] 유니버스 {len(universe)}종목'
          + (' (직전 것 재사용)' if stale else ''))

    cik_map = fetch_cik_map()
    avg_volumes = {}
    stats = {}
    watchlist1, watchlist2, watchlist3 = build_watchlists_for_universe(
        universe, cik_map, fetch_daily_ohlcv, fetch_eps_revenue_growth,
        sim1_held=load_sim1_holdings(data_dir), avg_volumes=avg_volumes, stats=stats)
    # 아직 안 끝난 가장 가까운 세션 — 장중에 돌리면 오늘치로 찍혀 그 자리에서
    # 쓰인다. 마감 뒤 정규 배치(22:00 UTC)는 지금까지처럼 다음 거래일이다.
    today = watchlist_target_date()
    save_sim1_watchlist(watchlist1, today)
    save_sim2_watchlist(watchlist2, today)
    save_sim3_watchlist(watchlist3, today)
    print(f'[EOD-US] US Sim1 워치리스트 {len(watchlist1)}종목, '
          f'US Sim2 워치리스트 {len(watchlist2)}종목, '
          f'US Sim3 워치리스트 {len(watchlist3)}종목 저장 (날짜 {today})')

    # US Sim4는 맨 뒤에 따로 돈다. 여기서 예외가 나도 위 세 심의 워치리스트는 이미
    # 저장됐다 — 한 달에 한 번 도는 점수 산출이 매일 도는 세 심을 죽이면 안 된다.
    try:
        status = refresh_sim4_watchlist(
            universe, cik_map, avg_volumes, today, dt.datetime.now(dt.timezone.utc).date(),
            fetch_company_facts, fetch_latest_short_interest)
        print(f'[EOD-US] US Sim4 워치리스트: {status} (날짜 {today})')
    except Exception as e:
        alerts.send_alert(
            '<b>US Sim4 워치리스트 실패</b>\n\n'
            f'{type(e).__name__}: {e}\n\n다음 거래일 이 심은 교체하지 않습니다.')
        print(f'[EOD-US] US Sim4 워치리스트 실패: {type(e).__name__}: {e}')

    # 유니버스가 썩기 시작했는가. 폴백이 정상 상태가 된 뒤 이것이 1차 판정이다 —
    # 날짜(신선도 감사)는 분기 주기에 맞춰 느슨해졌고, 그 완화는 이 알림이 받친다.
    # 아래 "전부 비었습니다"보다 앞에 둔다. 둘 다 해당하면 둘 다 가는 것이 맞다 —
    # "유니버스가 낡았다"와 "오늘 한 종목도 못 골랐다"는 서로 다른 사실이다.
    ohlcv_failures = stats.get('failures')
    if ohlcv_failures is None:
        # 같은 호출이 항상 채우므로 여기 오면 배선이 끊긴 것이다. 0으로 접으면
        # "측정 불가"와 "실패 없음"이 같은 모양이 된다.
        print('[EOD-US] 일봉 미수신 건수를 받지 못했다 — 측정 불가(stats 배선 확인)')
    elif ohlcv_failures >= OHLCV_FAILURE_ALERT_MIN:
        share = ohlcv_failures / len(universe) if universe else 0
        if share >= OHLCV_FAILURE_BROKEN_RATIO:
            alerts.send_alert(
                '<b>US 일봉 조회 경로 고장 의심</b>\n\n'
                f'유니버스 {len(universe)}종목 중 {ohlcv_failures}종목'
                f'({share * 100:.0f}%)이 일봉 조회에 실패했습니다'
                f'(문턱 {OHLCV_FAILURE_ALERT_MIN}건).\n\n'
                '이 비율은 상장폐지가 쌓인 모양이 아닙니다. 야후 쪽 차단이나 '
                'net 차단기(breaker_open)를 먼저 보세요 — 유니버스를 갱신해도 '
                '바뀌지 않습니다.')
        else:
            alerts.send_alert(
                '<b>US 유니버스가 낡았을 수 있습니다</b>\n\n'
                f'유니버스 {len(universe)}종목 중 {ohlcv_failures}종목이 일봉 조회에 '
                f'실패했습니다(문턱 {OHLCV_FAILURE_ALERT_MIN}건).\n\n'
                '상장폐지·티커 변경이 쌓였거나, 야후 일봉 경로가 일부 막혔을 수 '
                '있습니다 — 둘은 대응이 다릅니다. 전자라면 로컬에서 '
                '<code>python scripts/refresh_us_universe.py</code>를 돌려 갱신하세요'
                '(runner는 나스닥에 차단돼 스스로 갱신하지 못합니다).')

    # 예외 없이 끝나도 셋이 전부 비면 결과는 배치가 죽은 것과 같다. 심마다 판정이
    # 다른데 동시에 0이 되는 건 정상 결과가 아니라 입력 쪽 고장에 가깝다
    # (US Sim3는 판정이 없어 유니버스만 살아 있으면 늘 채워진다).
    if not (watchlist1 or watchlist2 or watchlist3):
        alerts.send_alert(
            '<b>US 워치리스트가 전부 비었습니다</b>\n\n'
            f'유니버스 {len(universe)}종목을 훑었으나 세 심 모두 0종목입니다 (날짜 {today}).\n'
            '야후 OHLCV 또는 SEC EDGAR 조회를 확인하세요.')


if __name__ == '__main__':
    main()
