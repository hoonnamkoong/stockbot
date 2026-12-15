"""
[V50.1] Stage 3 Worker: 전략 판단 + 시뮬레이터 (TradeEngineWorker)
=======================================================
실제 engine.py / simulator 인터페이스에 맞게 수정.
- engine.execute_simulation(candidates, allow_buy) 사용
- sim.run(candidates_list, current_prices=dict) 사용
"""

import os
import time
from src.pipeline.context import PipelineContext
from src.pipeline.workers.base_worker import BaseWorker
from src.data.schemas import StockData, SyncState
from src.data.storage_manager import StorageManager
from src.strategy.registry import get_active_simulators
from src.trade import holding_history as _holding_history
from src.trade.holding_history import attach_holding_history


# 체결강도 조회의 read 타임아웃(초). 이 경로는 2분 매매 루프 안에서 종목당
# 1콜씩 돈다 — 기본 5초에 재시도까지 겹치면 30종목에 30초가 붙어 1분 매매가
# 2분으로 되돌아간다(trade_loop의 LOOP_BUDGET_SEC=85, 첫 바퀴 25초 조건).
_TICK_TIMEOUT_SEC = 2

# 표본 중 이 비율도 안 움직였으면 아직 거래가 시작되지 않은 것으로 본다.
# 정규장 중 KOSPI 시총 상위 100종목의 80% 이상이 **정확히** 0.00%인 상황은
# 실질적으로 개장 직후뿐이다(08-13 09:00: 97종목이 0.00%, 10분 뒤 breadth 95.0).
# 개수가 아니라 비율인 이유: 이 함수는 표본 크기를 가정하지 않는다(호출부의
# 80종목 하한은 _fetch_top100_breadth 쪽 가드다).
MIN_MOVED_RATIO = 0.2


def _median(xs):
    if not xs:
        return 0.0
    s = sorted(xs); n = len(s); m = n // 2
    return float(s[m]) if n % 2 else (s[m - 1] + s[m]) / 2.0


def breadth_from_csv_text(text: str, expected_date: str) -> float | None:
    """KOSPI top100 CSV 텍스트(행: 'YYYYMMDD,종가,종가,...')의 최근 2행으로
    전일 대비 상승 종목 비율(%)을 산출한다.

    마지막 행 날짜가 expected_date(YYYYMMDD)와 다르면 CSV가 아직 오늘 종가를
    반영하지 못한 것(stale) → None을 반환한다. 얼어붙은 값을 정답으로 기록하면
    채점(calibration)이 오염되므로, '측정 불가'는 0/이전값이 아니라 None이다."""
    lines = [l for l in text.split('\n') if l.strip()]
    if len(lines) < 3:  # 헤더 + 데이터 최소 2행
        return None
    prev_cols = lines[-2].split(',')
    curr_cols = lines[-1].split(',')
    if curr_cols[0].strip() != str(expected_date):
        return None  # stale: 오늘 종가 미반영 → 정답 없음

    # 라벨이 오늘이어도 **내용이 전일 복사본이면 '오늘 종가'가 아니다.**
    # 2026-12-08에 개장 전 런이 만든 당일 행이 전일과 97% 동일한 채 위 날짜
    # 검사를 통과했고, 두 행이 같으니 c > p가 영원히 거짓이라 breadth가 0.0%로
    # 기록됐다 — 이 독스트링이 막으려던 바로 그 오염이다. 문턱은 sim0_libero에
    # 한 곳만 두고 같은 헬퍼를 쓴다(모듈 적재 순환을 피해 지연 import).
    from src.strategy.simulators.sim0_libero import rows_are_duplicate

    def _closes(cols):
        out = []
        for x in cols:
            try:
                v = float(x.strip())
            except ValueError:
                v = None
            out.append(v if v and v > 0 else None)
        return out

    dup, _ratio = rows_are_duplicate(_closes(prev_cols[1:]), _closes(curr_cols[1:]))
    if dup:
        return None  # 내용이 전일과 같다 → 하루가 지나지 않았다, 정답 없음

    ups, total = 0, 0
    for p_str, c_str in zip(prev_cols[1:], curr_cols[1:]):
        try:
            p, c = float(p_str.strip()), float(c_str.strip())
            if p > 0:
                total += 1
                if c > p:
                    ups += 1
        except ValueError:
            continue
    return round(ups / total * 100, 1) if total > 0 else None


def _adx(series):
    if len(series) < 2:
        return 0.0
    direction = abs(series[-1] - series[0])
    volatility = sum(abs(series[i] - series[i - 1]) for i in range(1, len(series)))
    return (direction / volatility * 100.0) if volatility else 0.0


def libero_action(after_close: bool, market_hours: bool) -> str | None:
    """리베로가 이번 런에서 할 일.

    15:30~15:49는 두 조건이 함께 참이다. 마감 후 확정을 먼저 판정하지 않으면
    EOD 채점이 영영 돌지 않는다 (태스커의 마지막 신호가 15:30이기 때문).
    """
    if after_close:
        return 'finalize'
    if market_hours:
        return 'nowcast'
    return None


def _quantile(sorted_vals, q):
    """정렬된 값에서 분위수. 선형보간 없이 floor(q·(n-1)) 인덱스.

    보간하면 표본이 85~100으로 흔들릴 때 정의가 미묘하게 따라 움직인다.
    """
    return sorted_vals[int(q * (len(sorted_vals) - 1))]


def market_extras(rates, caps=None, prices=None, volumes=None):
    """top100 응답 → OBS_EXTRA 열들. **재료가 없는 열은 넣지 않는다**(0으로 안 채운다).

    `caps`/`prices`/`volumes`는 헤더 해석에 실패하면 None이다. 그때도 등락률에서
    나오는 열(분위수·상승하락수)은 그대로 채운다.
    """
    out = {}
    if not rates:
        return out

    out['up'] = sum(1 for r in rates if r > 0)
    out['down'] = sum(1 for r in rates if r < 0)

    ordered = sorted(rates)
    for name, q in (('p10', 0.10), ('p25', 0.25), ('p75', 0.75), ('p90', 0.90)):
        out[name] = round(_quantile(ordered, q), 2)

    if caps and len(caps) == len(rates):
        total = sum(caps)
        if total > 0:
            up_cap = sum(c for c, r in zip(caps, rates) if r > 0)
            out['breadth_cap'] = round(up_cap / total * 100, 1)

    if prices and volumes and len(prices) == len(rates) == len(volumes):
        # 정확한 거래대금이 아니다 — 현재가 × 누적거래량은 평균단가를 쓰지 않는다.
        # 절대 수준이 아니라 시각 간 상대 변화를 보는 용도다.
        out['turnover'] = int(sum(p * v for p, v in zip(prices, volumes)) / 1e8)

    return out


class TradeEngineWorker(BaseWorker):
    """
    Stage 3: 전략 판단(BUY/WATCH) + 시뮬레이터 주가 동기화.
    StrategyEngine.execute_simulation()을 통해 전략을 실행합니다.
    """

    # 시뮬레이터 동기화 스테이지가 스스로 비켜주는 시각(스테이지 시작 기준, 초).
    #
    # trading.yml의 timeout-minutes는 3(180초)이고 그 안에서 체크아웃·의존성
    # 설치·토큰·매매·이 스테이지·배포가 함께 돈다. 2026-09-08 실측으로 이
    # 스테이지는 잡 시작 37초 지점에서 시작했다 — 배포에 남길 몫까지 빼면
    # 여기 쓸 수 있는 건 100초 남짓이다.
    #
    # 정상 사이클은 45~61초를 쓴다(2026-09-07 실측). 100초는 정상 사이클을
    # 자르지 않으면서 잘림만 막는 자리다.
    SYNC_STAGE_DEADLINE_SEC = 100

    # top100 종가 wide CSV. 리베로 trend와 6단계 국면이 함께 읽는다.
    TOP100_CLOSE_CSV = 'output/kospi_top100_close.csv'

    def __init__(self, ctx: PipelineContext, storage: StorageManager):
        super().__init__(ctx)
        self.storage = storage
        self._kis_provider = None  # 백필용 KISDataProvider 지연 생성

    def run(
        self,
        stocks: list[StockData],
        sync_state: SyncState,
        skip_program_trading: bool = False,
        paper_owned_elsewhere: set[str] | None = None,
    ) -> tuple[list, list, dict]:
        """
        전략 판단과 선정 종목(final_picks) 산출을 수행합니다.

        skip_program_trading: 이번 사이클의 실전 주문을 다른 워크플로(trading.yml)가
        낸다면 True. 원장 락·중복가드가 막아주긴 하지만, 불필요한 GitHub API
        왕복을 아예 피한다.

        paper_owned_elsewhere: 그 심들의 **페이퍼 쌍둥이도** trading.yml이 갱신·배포
        한다는 뜻이다(2026-08-19: 선택 심 하나가 아니라 버즈 불필요 심 전체 —
        trading.yml이 국면·선택 여부와 무관하게 이 집합을 60초마다 돈다). 여기서
        같은 심을 런 시작 시점 스냅샷으로 다시 돌리면 그 사이(4~5분) 페이퍼
        매매가 되돌아간다 — 파일당 writer는 하나여야 한다.

        Returns:
            (final_picks, simulation_results, sell_candidate)
        """
        # 이 사이클의 시총 유니버스 공유를 **새로 시작한다.** 안 끊으면 다음
        # 사이클이 지난 목록을 본다(`market_cap_universe._TTL_SEC` 참고).
        # 지역 import다 — 이 파일의 데이터 모듈 참조가 그렇게 돼 있고
        # (`_fetch_top100_breadth` 참고), 모듈 최상단에 src import를 더하면
        # PYTHONPATH 없는 워크플로 스텝이 죽은 이력이 있다.
        # 사이클 **시작**에 두는 이유: 실전 경로가 먼저 돌아 캐시를 채우고
        # 페이퍼가 그걸 재사용하는 방향이어야 한다 — `price_override`와 같은
        # 방향이다. 끝에 두면 실전이 채운 것을 지우고 페이퍼가 다시 받는다.
        from src.data import market_cap_universe
        market_cap_universe.reset_top100_cache()

        # 신규 버즈 종목이 없어도 계속 간다. 여기서 빠져나가면 전 페이퍼 심이 그
        # 사이클을 통째로 건너뛰고(보유 종목 손절·익절도 안 된다), 버즈 필요 심이
        # 실전이면 **그 사이클의 실전 매매도 사라진다** — 그 경로의 주문 주체는
        # Stage 3 하나뿐이다. orchestrator Stage 2가 "신규 종목 없어도 Stage 3을
        # 실행하려고" 빈 리스트로 넘겨주는 것도 같은 이유다.
        #
        # 후보가 비어도 안전하다: 심은 현재가 없는 종목을 이미 걸러내고
        # (`if cur <= 0: continue`), 보유 종목 가격은 _run_simulators의 네이버
        # 보강이 채운다.
        candidates = [s.to_dict() for s in stocks]

        # 1. StrategyEngine으로 전략 판단
        try:
            from src.strategy.engine import StrategyEngine
            engine = StrategyEngine()
            # 신규 매수는 정규장 종료(15:30)에 멈춘다. is_market_hours()의 상한은
            # 15:50이라 그걸 쓰면 체결 불가(또는 익일 이월) 매수가 나간다.
            # 프로그램 매매도 같은 차단선을 쓴다 — 갈리면 페이퍼와 실전이 어긋난다.
            allow_buy = self.ctx.is_buy_window()
            simulation_results = engine.execute_simulation(candidates, allow_buy=allow_buy)
            self.log(f"전략 판단 완료: {len(simulation_results)}개 / allow_buy={allow_buy}")
        except Exception as e:
            self.log_error(f"StrategyEngine 실패: {e}")
            # Fallback: 모든 종목을 WATCH로
            simulation_results = [
                {'code': s.code, 'name': s.name, 'signal': 'WATCH', 'reason': 'Engine fallback'}
                for s in stocks
            ]

        # 2. signal 정보를 원본 candidates에 병합
        signal_map = {r['code']: r.get('signal', 'WATCH') for r in simulation_results}
        for c in candidates:
            c['signal'] = signal_map.get(c['code'], 'WATCH')

        # 2.5. 신호 관측 로깅 (순수 관측 — 선정에는 아직 영향 없음)
        # 실패해도 Stage 3 나머지(선정·시뮬레이터·프로그램 매매)를 막지 않는다.
        # Design: ~/.gstack/projects/hoonnamkoong-stockbot/
        #   Hoon_DT-main-design-20260811-222707.md
        try:
            from src.strategy.pick_features import build_features, log_features
            features = build_features(candidates, simulation_results, self.ctx.cycle_id)
            n = log_features(features, log=self.log)
            if n:
                self.log(f"신호 관측 기록 {n}건")
        except Exception as e:
            self.log_error(f"신호 관측 기록 실패(무시하고 계속): {e}")

        # 3. 중복 방지: 당일 이미 선정된 종목 제외
        # 필드명(daily_deep_dive_codes)은 딥다이브 시절 이름 그대로다 — 상태
        # 파일이 db-data를 왕복하므로 이름을 바꾸면 그날 기록이 통째로 날아간다.
        deep_dived = sync_state.daily_deep_dive_codes

        # BUY/WATCH 시그널 중 오늘 아직 안 뽑힌 종목을 전부 모은다 — 순서는
        # 안 본다. 상위 5개는 "먼저 만난 순"이 아니라 fact_score·tick_power
        # 순위 결합(rank_top, pick_features.py)으로 뽑는다.
        eligible = []
        for r in simulation_results:
            if r.get('signal') in ['BUY', 'WATCH'] and r['code'] not in deep_dived:
                # candidates에서 풀 데이터 가져오기
                full = next((c for c in candidates if c['code'] == r['code']), r).copy()
                full['signal'] = r.get('signal', 'WATCH')
                # 엔진 판단 근거(DART/공시 거부 등 포함)를 final_picks까지 실어
                # 보낸다. **지금은 읽는 곳이 없다** — 월별 리서치 엑셀
                # (storage_manager.update_monthly_excel)에는 reason 컬럼이 없고,
                # 랭킹의 engine_reason은 여기가 아니라 simulation_results에서
                # 직접 가져온다(pick_features.py). 딥다이브 리포트가 유일한
                # 소비자였고 2026-08-31에 폐기됐다. 값 자체는 무해하므로 남긴다.
                full['reason'] = r.get('reason', '')
                eligible.append(full)

        from src.strategy.pick_features import rank_top
        final_picks = rank_top(eligible, n=5)

        # 4. 매도 추천 후보는 더 이상 뽑지 않는다.
        # 이 값의 소비자는 딥다이브 리포트 하나뿐이었다(2026-08-31 리포트 폐기).
        # 소비자가 없는데 남겨두면 슬롯마다 잔고 조회 + Gemini 호출이 그대로
        # 나간다. 반환 자리는 유지한다 — 호출부가 3-튜플을 푼다.
        sell_candidate = None

        # 5. 신규 선정 종목 상태 기록 - 브리핑 슬롯에만 수행
        #
        # 예전 게이트는 리포트 슬롯(should_notify)이었다. 리포트가 폐기됐으므로
        # 브리핑 슬롯으로 옮긴다 — **하루 2회라는 주기를 그대로 유지하기
        # 위해서다.** 매 사이클로 풀면 첫 사이클에 후보가 전부 소진돼
        # final_picks가 빈 채로 남고, 같은 슬롯에 기록되는 월별 리서치
        # 엑셀(orchestrator)과 선정 목록이 어긋난다.
        from src.pipeline.daily_brief import should_send_brief
        brief_slot = should_send_brief(
            self.ctx.now_kst, getattr(self.ctx, '_report_data_dir', None))

        if final_picks and brief_slot:
            # 세션은 시계가 아니라 **슬롯**에서 나온다. 12:00 브리핑이 곧 오전
            # 세션이다 — 그 브리핑이 요약하는 구간이 09:00~12:00이다.
            # 예전처럼 `now_kst.hour < 12`로 재면 슬롯이 12:00부터 열리므로
            # 오전이 영영 False가 되어 morning_reported_info가 다시는 안 쌓인다.
            # 시각으로 재는 규칙은 슬롯이 움직일 때마다 같은 식으로 또 깨진다.
            is_morning = brief_slot == '12:00'
            session_name = "오전" if is_morning else "오후"
            self.log(f"[{session_name} 세션] 신규 선정 종목 상태 기록")

            # 당일 중복 선정 방지 리스트에 추가
            for p in final_picks:
                if p['code'] not in sync_state.daily_deep_dive_codes:
                    sync_state.daily_deep_dive_codes.append(p['code'])
            
            # 세션별 일반 보고 리스트에도 추가 (기존 대시보드 호환)
            new_items = [{'code': p['code'], 'name': p['name'], 'rank': p.get('rank', 0)} for p in final_picks]
            if is_morning:
                sync_state.morning_reported_info.extend(new_items)
            else:
                sync_state.afternoon_reported_info.extend(new_items)
            
            sync_state.daily_reported_info.extend(new_items)

            # 세션 완료 여부 (9개 기준)
            total_session = len(sync_state.morning_reported_info if is_morning else sync_state.afternoon_reported_info)
            if is_morning:
                sync_state.morning_complete = total_session >= 9
            else:
                sync_state.afternoon_complete = total_session >= 9
            
            self.storage.save_sync_state(sync_state)
        elif final_picks:
            # 세션 이름을 붙이지 않는다 — 슬롯이 안 열렸으면 어느 세션인지도 없다.
            self.log("브리핑 슬롯 아님 - 종목 상태 기록 생략")

        # 6-0. 버즈 기준선 — 심1의 "평상시 대비" 분모. 오늘 글 수를 적고, 어제까지의
        #      평균을 후보 dict에 **제자리로** 넣는다.
        #
        #      전에는 이 값을 Stage 4의 notifier가 만들었다. 소비자(Stage 3)보다
        #      한 단계 뒤라 심1에 영영 닿지 않았고, `or 1` 폴백이 걸려 비율이 글
        #      수와 같아졌다 — 그 게이트가 배포 이래 죽어 있었다(2026-11-24).
        #      기준선은 오늘을 빼고 계산하므로 record/apply 순서는 결과를 바꾸지
        #      않는다. 제자리 보강이라 아래 페이퍼 경로와 7번 실전 경로가 같은
        #      입력을 본다(심 선택 = 실전 동일 동작).
        try:
            from src.data import buzz_baseline
            _today = self.ctx.now_kst.strftime('%Y-%m-%d')
            buzz_baseline.record(candidates, _today)
            _applied, _total = buzz_baseline.apply(candidates, _today)
            self.log(f"버즈 기준선 {_applied}/{_total}종목 "
                     f"(창 {buzz_baseline.WINDOW_DAYS}거래일, 최소 {buzz_baseline.MIN_DAYS}일)")
        except Exception as e:
            # 실패하면 기준선이 없는 것과 같다 — 심1이 no_buzz_baseline으로 거른다.
            self.log_error(f"버즈 기준선 처리 실패(심1은 측정 불가로 거른다): {e}")

        # 6. 프로그램 매매(실전 계좌 자동 심 운용) — config ON & 유효 시에만 실주문(내부 fail-closed)
        # 버즈 불필요 심은 orchestrator가 Stage 1 이전에 이미 실행했다(skip_program_trading=True).
        #
        # **페이퍼보다 먼저 돈다**(2026-12-07에 뒤집었다). 이유 둘:
        #
        # (1) 같은 숫자. 여기서 받은 현재가 맵을 아래 7절에 `price_override`로
        #     넘기면 페이퍼와 실전이 **같은 조회 결과**를 본다. 전에는 순서가
        #     거꾸로라 같은 피드(KIS)까지만 되고 숫자가 갈렸는데, 그 간격을
        #     재 보니 몇 초가 아니라 **41~80초 이상**이었다 — 런 47748587697의
        #     `시뮬레이터 동기화` 13:22:36→13:23:17이 41초인데 심별 실행 시간은
        #     전부 0.0초였다. 즉 그 41초가 통째로 가격·유니버스 보강이고,
        #     프로그램은 그 뒤에 자기 유니버스를 또 보강한 다음 가격을 읽었다.
        #     트레일링 고점은 running max라 **경로 의존적**이어서 표본 격자가
        #     어긋난 만큼 고점이 영구히 갈린다(`program_trader.py:1311` 주석).
        #
        # (2) 페이퍼 예외가 실전 매매를 죽이지 않는다. 전에는 7절이 6절 뒤라
        #     페이퍼 심이 하나라도 던지면 실주문 블록이 영영 안 돌았다 — 돈
        #     경로가 페이퍼의 인질이었다.
        #
        # 순서를 바꿔도 되는 근거: 두 블록은 같은 `candidates`만 읽고 서로의
        # 산출물을 쓰지 않는다(`simulation_results`는 `:194`에서 이미 확정이고
        # `paper_owned_elsewhere`는 파라미터다). 오히려 프로그램이 먼저 받으면
        # 페이퍼 루프의 in-place 보강을 타지 않은 깨끗한 후보를 본다.
        used_prices: dict | None = None
        if not skip_program_trading:
            try:
                from src.pipeline.workers.program_trader import run_program_trading
                result = run_program_trading(
                    candidates,
                    is_market_hours=self.ctx.is_market_hours(),
                    now_kst=self.ctx.now_kst,
                    log=self.log,
                    log_error=self.log_error,
                    enrich=self._enrich_universe,  # 심 전용 유니버스 보강 — 페이퍼 경로와 동일 적용
                    # 블라인드 보유 현재가를 아래 페이퍼 경로와 **같은 함수**로
                    # 받는다. 안 넘기면 `program_trader.py:1335`가 잔고조회
                    # `prpr`로 폴백하는데, 그 피드로 같은 종목 청산이 약 4시간
                    # 갈린 실측이 `:1315` 주석에 있다.
                    fetch_prices=self._fetch_kis_prices,
                )
                # `None`은 **게이트에 막혀 심을 못 돌렸다**는 뜻이다(예산·원장·
                # 잔고·락). C1(`trading_cycle.py:113`)은 그때 페이퍼 쌍둥이도
                # 건너뛰는데 여기는 다르다 — C3의 페이퍼는 선택심 하나가 아니라
                # 스크래핑 후보로 도는 심 **전체**이고, 실전 선택 여부와 무관하게
                # 대시보드가 실시간이길 기대하는 대상이다. 그래서 아래는 그냥
                # 돈다. 넘길 가격만 없는 것이다.
                if result:
                    _, used_prices = result
            except Exception as e:
                self.log_error(f"프로그램 매매 실행 실패(무시하고 계속): {e}")

        # 7. 시뮬레이터 실행 (Registry에서 자동 로드; sim0_libero는 run_regime_stage()가 별도로 돔)
        #
        # `price_override=used_prices`: 위 6절의 실전 경로가 **방금 본 그 숫자**를
        # 그대로 쓴다. `:646`에서 종목코드 겹치는 것만 덮는 오버레이라 심을 여럿
        # 돌리는 이 경로에서도 안전하다 — 맵에 없는 종목은 기존 블라인드 보강이
        # 그대로 처리한다.
        #
        # ⚠ 부수 효과: 오버레이가 **선택심이 아닌 페이퍼 심**에도 겹치는 종목에
        # 걸린다(예: 프로그램이 심5일 때 심1의 보유 종목이 심5 유니버스에 있으면).
        # 같은 KIS 엔드포인트의 수십 초 차이 값이라 품질은 중립이거나 오히려 새
        # 값이지만, 그 심의 트레일링 고점 표본 격자가 한 번 바뀐다. 선택심만
        # 골라 넘기려면 C1의 `only_sim_id`에 해당하는 기구가 필요한데 C3는
        # 심 전체를 돌려서 쓸 수 없고, 선택심 id도 `run_program_trading`이
        # 안 돌려준다. 최소 변경을 골랐다.
        #
        # `allow_price_fallback=False`인 이유(2026-12-04): 켜 두면 블라인드 보유
        # (그날 후보에서 밀려난 보유 종목)의 현재가를 **네이버 일봉**으로 채운다
        # (`_fetch_portfolio_prices`). 그런데 위 6절의 실전 경로는 같은 종목을
        # KIS 시세로 보므로 **페이퍼와 실전이 다른 가격으로 트레일링을 판정한다**
        # — 2026-12-01에 같은 종목 청산이 약 4시간 갈린 그 구조다
        # (`program_trader.py:1315` 주석이 그 실측을 적어 뒀다).
        #
        # 끄면 `:637`의 KIS 블라인드 보강이 대신 돈다 — 실전과 **같은 함수**다.
        # 네이버 일봉은 장중에 전일 종가에서 박제될 수 있어(2026-08-04 실전 0체결
        # 사고의 그 피드) 끄는 쪽이 피드 품질로도 낫다. KIS로도 못 구한 종목은
        # 값을 지어내지 않고 그 심을 이번 사이클 건너뛴다(`:646`).
        try:
            self._run_simulators(candidates, exclude_sim_ids=paper_owned_elsewhere,
                                 allow_price_fallback=False,
                                 price_override=used_prices)
        except Exception as e:
            # **감싸는 것이 이 순서의 대가다.** 6절에서 이미 실주문이 나갔을 수
            # 있는데 여기서 예외가 밖으로 나가면 `scraper.yml:140`의
            # `Deploy Data`가 `if: success()`라 건너뛰어진다 — 주문은 나가고 심
            # 상태만 안 올라가는 그 모양이다(2026-11-26, 166런 중 성공 1건).
            # 그래서 삼키고 사이클을 끝까지 돌려 배포가 일어나게 한다.
            #
            # 다만 삼키면 잡이 초록이 되어 `scraper.yml:322`의
            # `Notify on failure`가 **안 울린다.** `log_error`는 print라 Actions
            # 로그 줄로만 남고, 그걸로는 아무도 모른다 — 2026-08-13에 하루치
            # 매수가 통째로 사라진 걸 아무도 모른 이유가 정확히 그것이다.
            # 그래서 사람 경로로 올린다.
            self.log_error(f"페이퍼 심 동기화 실패(실전 매매는 이미 완료됨): {e}")
            try:
                from src import alerts
                alerts.send_alert_once(
                    'paper_sync_failed_after_real_trade',
                    f'<b>페이퍼 심 동기화 실패</b>\n\n'
                    f'실전 매매가 이미 끝난 사이클에서 페이퍼 심이 예외를 '
                    f'던졌습니다. 이번 사이클만큼 대시보드의 페이퍼 성과가 실제 '
                    f'계좌와 벌어집니다 — 승자를 뽑아 실전에 올리는 판단의 근거가 '
                    f'그만큼 흐려집니다.\n\n{type(e).__name__}: {e}',
                    now=self.ctx.now_kst, cooldown_min=60, log=self.log)
            except Exception as ae:
                self.log_error(f"페이퍼 동기화 실패 알림 발송 실패: {ae}")

        return final_picks, simulation_results, sell_candidate

    def run_regime_stage(self) -> str | None:
        """Sim0(리베로) 국면 갱신 — 스크래핑 전에 사이클당 정확히 한 번 돈다(E3).

        top100 라이브 실측만으로 국면을 계산한다(E2: candidates=[]로 호출해도
        breadth/momentum/trend는 산출된다). Sim10의 순서 가변 라우팅
        (needs_buzz=dynamic)이 이 결과를 읽으므로, 스크래핑 전에 매매를
        내보내려면 스크래핑 전에 국면도 갱신돼 있어야 한다.

        사이클당 한 번만 부르는 것이 원칙이다(writer는 trade_loop 하나).

        [2026-09-29] 국면은 6단계 판정(sim0_libero.advance_regime6)이 정한다.
        확정 규칙이 **일 단위**(같은 단계 2일 연속)라 호출 주기는 더 이상 평활
        시간상수가 아니다 — 같은 날 여러 번 불러도 '어제까지 확정 + 오늘 원시
        단계'로 다시 계산될 뿐 후보 일수가 쌓이지 않는다. 옛 5런 최빈값
        (_confirm_regime)은 폐기됐다. regime_history는 표시용 최근 5개다.

        비용은 제약이 아니다 — 라이브 경로(_fetch_top100_breadth)는 네이버 시총
        페이지 최대 4장이고 실측 3.7초다. "종목당 1콜 ~100콜"은 런 결측을 사후
        복원하는 _backfill_breadth_kis의 비용이지 이 경로가 아니다.
        _run_simulators()는 그래서 분석기 심(IS_ANALYZER)을 건너뛴다 — 여기가
        유일한 실행 지점이다.

        반환: 확정 국면(current_regime) 문자열, 또는 판단 불가 시 None.
        """
        live_breadth = None  # {'breadth','momentum','sample','codes','extra'} | None
        try:
            live_breadth = self._fetch_top100_breadth()
            if live_breadth:
                self.log(f"  top100 라이브 breadth: {live_breadth['breadth']:.1f}% (표본 {live_breadth['sample']})")
        except Exception as e:
            self.log_error(f"top100 라이브 breadth 수집 실패: {e}")

        from src.strategy.registry import get_analyzer_simulator
        try:
            sim = get_analyzer_simulator()
        except Exception as e:
            self.log_error(f"분석기 심 로드 실패(국면 판단 스킵): {e}")
            return None

        sim.live_market_metrics = {
            'breadth': live_breadth['breadth'], 'momentum': live_breadth['momentum'],
            'trend': self._top100_trend_from_csv(),  # None이면 Sim0가 버즈 ADX로 폴백(candidates=[]라 0.0)
            'sample': live_breadth['sample'],
        } if live_breadth else None
        # 6단계 국면 입력: 종가 CSV(trend와 같은 파일, trading.yml이 db-data에서 복사)
        # + 장중 현재가. 라이브가 없어도 CSV는 넘긴다 — 지난 날은 종가로 커밋한다.
        from src.strategy.simulators import sim0_libero
        from src.data.market_features import fetch_market_features
        sim.regime6_inputs = {
            'closes': sim0_libero.load_top100_closes(self.TOP100_CLOSE_CSV),
            'live': live_breadth.get('live') if live_breadth else None,
        }

        try:
            result = sim.run([], current_prices={})
        except Exception as e:
            self.log_error(f"{sim.__class__.__name__} 실행 실패: {e}")
            return None
        self.log(f"  {sim.__class__.__name__} 완료 (국면: {result.get('current_regime')})")

        # 리베로 나우캐스트: 장중엔 시간당 실측·예측·채점, 마감 후엔 EOD 확정 채점
        now_kst = self.ctx.now_kst
        action = libero_action(
            after_close=self.ctx.is_after_market_close(),
            market_hours=self.ctx.is_market_hours(),
        )
        try:
            if action == 'finalize':
                # 마감 후 라이브 등락률 = 확정 종가 기준. 실패 시 당일 갱신 CSV 폴백.
                actual_eod = live_breadth['breadth'] if live_breadth else self._get_actual_breadth_from_csv()
                sim.finalize_eod(actual_eod, now_kst=now_kst)
                self._append_regime_observation(now_kst, live_breadth)
            elif action == 'nowcast' and live_breadth:
                codes = live_breadth['codes']
                # 외부 피처는 **있으면 좋은 것**이다. 야후가 429를 주거나 느려도
                # 나우캐스트 본체(실측·예측·채점)는 그대로 돌아야 하므로 여기서
                # 삼킨다. 개별 심볼 실패는 fetch 안에서 None으로 처리된다.
                #
                # 버킷당 한 번만 긷는다. 기록 쪽 멱등성은 `update_nowcast` 안에
                # 있지만 그건 **수집을 막지 않는다** — 이 블록은 장중 2분 바퀴마다
                # 돌아서, 묻지 않으면 이미 채운 버킷에서도 왕복 4번(최대 32초)을
                # 버린다. 바퀴 하나가 70~95초인 예산에서 그 꼬리가 매매를 멈춘다.
                features = None
                if not sim.has_feature_for(now_kst):
                    try:
                        features = fetch_market_features(log=self.log)
                    except Exception as e:
                        self.log_error(f"외부 피처 수집 실패(무시): {e}")
                sim.update_nowcast(
                    live_breadth['breadth'], now_kst=now_kst,
                    backfill=lambda hhmm: self._backfill_breadth_kis(hhmm, codes),
                    features=features)
                self._append_regime_observation(now_kst, live_breadth)
        except Exception as e:
            self.log_error(f"리베로 나우캐스트 처리 실패(무시): {e}")

        return result.get('current_regime')

    def _run_simulators(self, candidates: list[dict], only_sim_id: str | None = None,
                        allow_price_fallback: bool = True,
                        universe_override: list[dict] | None = None,
                        price_override: dict | None = None,
                        exclude_sim_id: str | None = None,
                        exclude_sim_ids: set[str] | None = None,
                        include_only_sim_ids: set[str] | None = None) -> None:
        """
        YAML Manifest의 active 시뮬레이터들을 실행합니다.
        실제 simulator.run(candidates, current_prices=dict) 시그니처 사용.
        [Fix] 포트폴리오 보유 종목 중 오늘 Buzz Filter 이탈 종목의
              현재가를 네이버에서 별도 조회하여 current_prices에 보강합니다.

        분석기 심(sim0_libero)은 여기서 돌지 않는다 — run_regime_stage()가
        사이클당 한 번 별도로 돈다(E3).

        only_sim_id: 지정하면 그 심 하나만 돈다. trade_loop(60초 주기)가 실전 선택
          심의 페이퍼 쌍둥이만 갱신하는 데 쓴다 — 전 심을 2분마다 돌리면 런이
          153초로 120초 창을 넘겨 매 사이클이 겹친다(2026-08-06 실측).
        allow_price_fallback: False면 네이버 직접 조회(_fetch_portfolio_prices)를
          하지 않는다. lite 경로는 "스크래핑을 하지 않는다"가 전제라 이 폴백이 살아
          있으면 2분마다 네이버를 두드리게 된다. 가격을 못 구한 보유 종목이 있는
          심은 이번 사이클을 건너뛴다 — 0으로 폴백해 허위 손절을 내지 않는다.
        exclude_sim_id: 그 심을 여기서 돌리지 않는다. trading.yml이 60초 루프로
          이미 돌리고 배포하는 심을 스크래퍼가 자기 스냅샷(런 시작 시점)에서 다시
          돌리면, data/*.json 통째 배포가 그 4~5분치 페이퍼 매매를 되돌린다
          (lost update). 파일당 writer는 하나여야 한다. 심의 신원은 클래스가
          아니라 **상태 파일**로 본다 — 같은 클래스의 변형이 여럿 있을 수 있다.
        universe_override: 프로그램 매매가 방금 확정한 유니버스를 그대로 쓴다
          (only_sim_id와 함께 쓴다). 이게 없으면 오프틱 사이클이 유니버스를 두 번
          만든다 — 실전 경로에서 한 번, 여기서 또 한 번. 부하가 두 배인 것보다
          파리티가 문제다: 두 조회는 수십 초 차이라 서로 다른 '당일 등락률 상위
          30'을 볼 수 있고, 그러면 실전과 그 페이퍼 쌍둥이가 다른 유니버스로
          판단한다.
        price_override: 프로그램 매매가 방금 본 현재가 맵을 그대로 쓴다
          (universe_override와 함께). 유니버스보다 더 엄격한 이유는 트레일링
          고점이 running max라 **경로 의존적**이기 때문이다 — 두 경로가 가격을
          따로 조회하면 표본 격자가 어긋난 만큼 고점이 영구히 갈리고, 한 번 놓친
          스파이크는 복구되지 않는다. 2026-12-01 실측: 페이퍼 get_price_quote와
          실전 잔고조회 prpr이 갈려 같은 종목 청산이 4시간 벌어졌다. 같은 공식이
          아니라 같은 숫자를 봐야 한다. 조회 중복도 함께 없어진다.
        exclude_sim_ids: exclude_sim_id의 복수형(2026-08-19). trading.yml이 60초
          루프로 이제 버즈 불필요 심 전체를 돌리므로, scraper.yml은 그 전체
          집합을 자기 10분 스윕에서 빼야 한다 — 하나만 빼던 시절과 이유는 같다
          (lost update). exclude_sim_id와 함께 줘도 되고(둘 다 합집합으로 제외),
          단일 값만 남기지 않는 이유는 기존 호출부(단일 선택심 제외)를 건드리지
          않기 위해서다.
        include_only_sim_ids: 주어지면 이 집합의 상태 파일에 해당하는 심만
          돈다(그 외는 전부 제외). trading.yml의 60초 루프가 버즈 불필요 심들만
          골라 돌리는 데 쓴다 — only_sim_id(정확히 1개)의 다중 버전이다.
        """
        try:
            _stage_started = time.monotonic()
            # 1. 오늘 candidates 기반으로 현재가 구성
            current_prices = {
                s['code']: s.get('price', s.get('current_price', 0))
                for s in candidates if s.get('code')
            }
            if only_sim_id:
                # 인스턴스에는 매니페스트 id가 붙어 있지 않다. 이름으로 하나만 만든다.
                # initial_cash는 기본값(매니페스트의 심 자본)을 쓴다 — 페이퍼 쌍둥이는
                # 다른 심과 같은 조건이어야 비교가 성립한다(프로그램 예산이 아니다).
                from src.strategy.registry import get_simulator_by_id
                one = get_simulator_by_id(only_sim_id)
                if one is None:
                    self.log(f"시뮬레이터 동기화: '{only_sim_id}' 로드 실패 — 생략")
                    return
                simulators = [one]
            else:
                simulators = [s for s in get_active_simulators()
                              if not getattr(s, 'IS_ANALYZER', False)]
                skip_files = self._state_files_of(exclude_sim_ids)
                one_skip = self._state_file_of(exclude_sim_id)
                if one_skip:
                    skip_files.add(one_skip)
                if skip_files:
                    simulators = [s for s in simulators
                                  if os.path.basename(getattr(s, 'state_file', '')) not in skip_files]
                    self.log(f"  제외 — trading.yml이 이 심들의 writer다: "
                             f"{exclude_sim_id or ''} {sorted(exclude_sim_ids or [])}")
                if include_only_sim_ids is not None:
                    keep_files = self._state_files_of(include_only_sim_ids)
                    simulators = [s for s in simulators
                                  if os.path.basename(getattr(s, 'state_file', '')) in keep_files]
            self.log(f"시뮬레이터 동기화 시작 ({len(simulators)}개 활성, {len(current_prices)}개 현재가)")

            # 2. 포트폴리오 종목 중 현재가 미확보된 코드 수집
            missing_codes = set()
            for sim in simulators:
                for code in sim.state.get('portfolio', {}).keys():
                    if code not in current_prices or current_prices[code] == 0:
                        missing_codes.add(code)

            # 3. 미확보 종목 현재가를 네이버에서 조회하여 보강
            if missing_codes and allow_price_fallback:
                self.log(f"  현재가 미확보 {len(missing_codes)}개 종목 네이버 보강 조회")
                extra = self._fetch_portfolio_prices(list(missing_codes))
                current_prices.update(extra)
                self.log(f"  보강 결과: { {k: v for k, v in extra.items()} }")
            elif missing_codes:
                self.log(f"  현재가 미확보 {len(missing_codes)}개 — 네이버 보강 생략"
                         f"(lite 경로). 자체 유니버스로 못 채우는 심은 건너뜁니다.")

            # 3.5. 자체 유니버스를 쓰는 심들이 이번 사이클에 조회할 종목을 먼저
            # 모아 종목코드 기준으로 한 번만 보강한다(위 _merge_own_universes 참고).
            # universe_override가 있으면(only_sim_id 경로) 그 심은 이미 유니버스를
            # 확정받았으니 여기서 새로 만들 게 없다.
            #
            # 새 자체유니버스 심이 매니페스트에 추가되거나 기존 심이 교체돼도
            # 이 for 루프(get_active_simulators가 넘겨주는 목록)에 들어오기만
            # 하면 아무 배선 없이 이 캐시를 자동으로 나눠 쓴다 — 특정 심 id를
            # 여기 하드코딩하지 않는 이유다.
            own_universes: list[list[dict] | None] = [None] * len(simulators)
            enriched_by_code: dict[str, dict] = {}
            if not universe_override:
                # [계측] 이 스테이지("버즈 불필요 페이퍼 심 동기화")는 정상 런이
                # 45~61초, 2026-09-07 03:42Z 런은 156초를 쓰고 잡 타임아웃(3분)에
                # 잘렸다. 스테이지 통짜 소요만 남아 있어 어느 구간인지 몰랐다 —
                # 구간을 나눠 남긴다. 값이 없으면 다음에도 같은 자리에서 막힌다.
                _t = time.monotonic()
                for i, sim in enumerate(simulators):
                    if getattr(sim, 'IS_EOD', False):
                        continue
                    own_universes[i] = sim.get_universe()
                # **심별 개수를 남긴다.** 공유 보강 비용은 유일 종목 수에 선형이고
                # (`_pace`가 전역 직렬이라 종목당 0.35초가 상수다) 그 수를 키운 심이
                # 누구인지가 지연의 전부다. 2026-11-26에 풀이 126→177종목으로 늘어
                # 루프가 +15초가 되고 장중 런의 99%가 잘렸는데, 이 줄이 없어서
                # "어느 심이 키웠나"를 심 등록부와 병합 이력 대조로 **추론**해야 했다.
                # 다음 증가도 추론으로 때우지 않게 한다.
                self.log(f"  [계측] 자체 유니버스 수집 {time.monotonic() - _t:.1f}초"
                         f" — {self._universe_sizes_line(simulators, own_universes)}")
                pool = self._merge_own_universes([u for u in own_universes if u])
                if pool:
                    _t = time.monotonic()
                    enriched_by_code = {s['code']: s for s in self._enrich_universe(pool)
                                        if s.get('code')}
                    self.log(f"  자체 유니버스 공유 보강: 종목 {len(pool)}개 "
                             f"({sum(len(u) for u in own_universes if u)}건 중복 제거) "
                             f"[계측] {time.monotonic() - _t:.1f}초")

            sim_secs: dict[str, float] = {}

            # 보유 이력 공급자 지연 생성. 루프 밖에 둔다 — 반복마다 재정의할 이유가 없다.
            def _provider():
                if getattr(self, '_kis_provider', None) is None:
                    self._kis_provider = _holding_history.make_kis_provider()
                return self._kis_provider

            for i, sim in enumerate(simulators):
                # 잘리는 것과 스스로 비켜주는 것은 다르다. 잘리면 잡이 cancelled가
                # 되고 뒤에 있는 배포 스텝이 통째로 죽어 그 사이클의 심 상태가
                # db-data에 안 올라간다 — 게다가 실패 알림까지 나간다(게이트가
                # `job.status != 'success'`다). 남은 심은 다음 사이클이 돈다.
                #
                # 예산은 **스테이지 시작부터** 잰다. 앞의 유니버스 수집·공유 보강도
                # 같은 3분을 쓰기 때문에, 심 루프만 재면 이미 늦은 뒤에 시작한다.
                elapsed = time.monotonic() - _stage_started
                if elapsed > self.SYNC_STAGE_DEADLINE_SEC:
                    self.log(f"  동기화 데드라인 초과({elapsed:.0f}초 > "
                             f"{self.SYNC_STAGE_DEADLINE_SEC}초) — 남은 "
                             f"{len(simulators) - i}개 심은 다음 사이클로")
                    break
                _t_sim = time.monotonic()
                try:
                    # 일봉 전략은 장중 10분 루프에서 돌 이유가 없다 —
                    # scripts/run_eod_sims.py가 마감 후 1회 돌린다.
                    if getattr(sim, 'IS_EOD', False):
                        continue
                    # 넘겨받은 유니버스가 있으면 다시 만들지 않는다. 빈 리스트는
                    # '유니버스가 비었다'가 아니라 '넘겨받은 게 없다'로 읽는다 —
                    # 빈 유니버스로 돌리면 보유 종목 현재가가 통째로 사라져
                    # 허위 손절이 난다.
                    sim_candidates = universe_override or None
                    if sim_candidates is None:
                        own_universe = own_universes[i]
                        if own_universe:
                            # 위에서 이미 보강한 공유 풀에서 이 심의 순서대로
                            # 되돌려준다 — 심마다 사본을 줘야 뒤이어 도는 다른
                            # 심의 in-place 변경이 이 심의 후보를 오염시키지 않는다.
                            sim_candidates = [dict(enriched_by_code[s['code']])
                                              for s in own_universe
                                              if s.get('code') in enriched_by_code]
                    if sim_candidates:
                        sim_prices = dict(current_prices)
                        sim_prices.update({
                            s['code']: s.get('price', s.get('current_price', 0))
                            for s in sim_candidates if s.get('price', 0) > 0
                        })
                    else:
                        sim_candidates = candidates
                        sim_prices = current_prices

                    # 프로그램 경로가 이번 사이클에 이미 받은 현재가를 그대로 쓴다.
                    # 중복 조회를 없애는 것보다 **같은 숫자를 본다**는 쪽이 중요하다
                    # (위 price_override 설명). 이 맵에 없는 종목은 아래 블라인드
                    # 보강이 그대로 처리한다 — 페이퍼만 들고 있는 종목이 그 경우다.
                    if price_override:
                        sim_prices = {**sim_prices,
                                      **{c: float(px) for c, px in price_override.items() if px}}

                    # 네이버 폴백을 끈 경로(lite)에서는 보유 종목이 그날 자체 유니버스
                    # (등락률·수급 상위 30)에서 밀려나면 현재가가 비어 있을 수 있다.
                    # 그렇다고 바로 건너뛰면 그 종목이 다시 랭킹에 들 때까지 심 전체가
                    # (진입도 청산도) 영구히 멈춘다 — 2026-08-19 23:57 lite 루프 전환
                    # 이후 심2/4/8/9가 이렇게 멈췄다. 네이버 스크래핑은 느려 lite
                    # 예산엔 못 쓰지만, KIS 단건 시세는 이미 이 파일의 다른 곳
                    # (_backfill_breadth_kis)에서 같은 페이스로 쓰는 만큼 가볍다 —
                    # 블라인드 종목(보통 1~4개)만 보강한다.
                    if not allow_price_fallback:
                        blind = [c for c in sim.state.get('portfolio', {})
                                 if not sim_prices.get(c)]
                        if blind:
                            _t = time.monotonic()
                            sim_prices.update(self._fetch_kis_prices(blind))
                            self.log(f"  [계측] {sim.__class__.__name__} KIS 블라인드 "
                                     f"보강 {len(blind)}종목 {time.monotonic() - _t:.1f}초")
                            blind = [c for c in blind if not sim_prices.get(c)]
                        if blind:
                            # 0을 현재가로 넘기면 심이 −100% 손실로 읽고 허위 손절을
                            # 낸다. KIS 보강도 실패한 종목만 모르는 값을 지어내지
                            # 않고 이번 사이클을 건너뛴다(상폐·조회 오류 등).
                            self.log(f"  {sim.__class__.__name__} 건너뜀 — 보유 "
                                     f"{len(blind)}종목 현재가 측정 불가 {blind}")
                            continue

                    # 손실 중인 보유 종목은 방향성 후보 목록에서 구조적으로 빠진다.
                    # 그 심이 실제로 보는 후보(sim_candidates) 기준으로 이력 유무를
                    # 판정해야 심이 닿지 못하는 이력 때문에 공급을 건너뛰지 않는다.
                    attach_holding_history(sim, sim_candidates, _provider,
                                           log=self.log, log_error=self.log_error)
                    sim.run(sim_candidates, current_prices=sim_prices)
                    self.log(f"  {sim.__class__.__name__} 완료")
                except Exception as e:
                    self.log_error(f"시뮬레이터 실패 ({sim.__class__.__name__}): {e}")
                finally:
                    # finally인 이유: 위 본문은 IS_EOD·측정 불가에서 continue로
                    # 빠진다. 그 경로를 안 세면 "건너뛴 심이 오래 걸렸다"가
                    # 계측에서 사라진다 — 잘린 런에서 마지막으로 보인 줄이
                    # 정확히 그 건너뜀이었다.
                    name = sim.__class__.__name__
                    sim_secs[name] = sim_secs.get(name, 0.0) + time.monotonic() - _t_sim

            slowest = sorted(sim_secs.items(), key=lambda kv: -kv[1])
            self.log("시뮬레이터 동기화 완료 [계측] 심별 "
                     + ', '.join(f'{k} {v:.1f}s' for k, v in slowest))
        except Exception as e:
            self.log_error(f"시뮬레이터 전체 실패: {e}")

    @staticmethod
    def _merge_own_universes(universes: list[list[dict]]) -> list[dict]:
        """여러 심의 get_universe() 결과를 종목코드 기준으로 합친다 — 중복 종목은 한 번만.

        2026-08-19 실측: Sim4/4-1/9는 완전히 같은 30종목을, Sim2/8은 77%
        겹치는 종목을 각자 따로 보강해(_enrich_universe) 65초가 나왔다.
        같은 코드가 여러 심 유니버스에 나오면 필드를 합집합으로 합친다 —
        이미 채워진(참인) 값은 나중에 보는 심의 결손·0으로 덮어쓰지 않는다
        (enrich_kis가 조회 실패를 0으로 채우지 않는 것과 같은 원칙). 이걸
        어기면 어느 심의 원본이 먼저/나중에 도느냐에 따라 다른 심이 쓰는
        필드가 조용히 사라진다.
        """
        merged: dict[str, dict] = {}
        for universe in universes:
            for stock in universe:
                code = stock.get('code')
                if not code:
                    continue
                if code not in merged:
                    merged[code] = dict(stock)
                else:
                    dst = merged[code]
                    for k, v in stock.items():
                        if v and not dst.get(k):
                            dst[k] = v
        return list(merged.values())

    @staticmethod
    def _state_file_of(sim_id: str | None) -> str | None:
        """매니페스트가 그 심에 물려둔 상태 파일 이름. 못 찾으면 None.

        못 찾았다고 전 심을 돌리는 쪽으로 fail한다 — 제외에 실패해 한 번 겹치는
        것이 심을 통째로 빠뜨리는 것보다 낫다.
        """
        if not sim_id:
            return None
        try:
            from src.strategy.registry import get_sim_registry
            for s in get_sim_registry(include_analyzers=True):
                if s['id'] == sim_id:
                    return s['state_file']
        except Exception:
            pass
        return None

    @staticmethod
    def _state_files_of(sim_ids: set[str] | None) -> set[str]:
        """_state_file_of의 복수형. 못 찾은 id는 조용히 빠진다(단일 버전과 같은 fail 방향)."""
        if not sim_ids:
            return set()
        out = set()
        try:
            from src.strategy.registry import get_sim_registry
            reg = {s['id']: s['state_file'] for s in get_sim_registry(include_analyzers=True)}
            out = {reg[sid] for sid in sim_ids if sid in reg}
        except Exception:
            pass
        return out

    def _enrich_universe(self, stocks: list[dict]) -> list[dict]:
        """
        sim.get_universe() 반환 종목에 sparkline + per/pbr 보강.
        DataFetcher를 거치지 않은 종목이므로 별도 enrichment 필요.
        """
        from concurrent.futures import ThreadPoolExecutor
        from src.core import net
        from src.data import naver_api
        from src.strategy.simulators.base_simulator import hist_fingerprint

        # get_universe()가 자체적으로 price를 안 준 종목(Sim6 고정 리터럴 등)은
        # fetch_sparkline이 네이버 frgn(일봉) 값으로 price를 채운다 — 장중엔
        # 전일 종가에서 박제될 수 있다(아래 change_rate와 같은 함정, 08-19 실측:
        # BEAR 국면 종일 유지에도 Sim6가 하루 종일 매수 0건). 여기서 미리
        # 표시해 두고, 이후 enrich_kis가 실시간 KIS 현재가로 덮어쓴다.
        for s in stocks:
            s['_needs_live_price'] = not s.get('price')

        def fetch_sparkline(stock):
            code = stock.get('code', '')
            if not code:
                return stock
            # [2026-09-11] 옛 item/frgn 표 → 네이버 JSON API(같은 재료, 최신이 앞).
            # 표를 긁던 코드는 09-10 이관 뒤 표를 못 찾아 아래 필드를 전부 조용히 비웠다.
            rows = naver_api.investor_trend(code, days=25, policy=net.FAST)
            if rows:
                # [가격 이력 계약] 종가 이력은 25행(날짜 포함, 과거→최신)이어야 당일을
                # 빼고도 20일 채널이 선다. 스크래퍼 경로가 이미 채워 온 후보는 덮지 않는다.
                if 'price_history' not in stock:
                    hist = [{'date': r['date'], 'close': r['close']}
                            for r in reversed(rows) if r['close'] is not None]
                    stock['price_history'] = hist
                    stock['hist_fp'] = hist_fingerprint(hist)
                # 아래 수급 계열(frgn_net_20d·orgn_net_20d·amount_ma20 등)은 이름이 20일이다.
                # 요청을 25행으로 넓혔으니 여기서 20행으로 되돌려 놓지 않으면 값이 조용히
                # 25일 평균이 되어 이름과 값이 어긋난다(심2 회피 게이트 분포가 바뀐다).
                rows = rows[:20]
                # price/current_price는 get_universe()가 이미 KIS 라이브 값으로
                # 채워왔다면 덮어쓰지 않는다 — 이 표는 일봉이라 장중에
                # 전일 값에서 멈춰 있을 수 있다(Sim6가 6주간 거래 0건이던 원인과 동일
                # 함정). 2026-08-04: 이 덮어쓰기가 Sim4-1의 라이브 판단가를 지워
                # 실전 계좌가 하루 종일 매수 0건이었다(check_buy_drift가 계속 차단).
                # 유니버스 자체에 price가 없을 때(Sim6 고정 리터럴)만 이 값을 쓴다.
                if not stock.get('price'):
                    stock['price'] = rows[0]['close']
                    stock['current_price'] = stock['price']
                # [구 종가 이력 제거] 여기서 채우던 sparkline_price·range_history는 날짜가 없어
                # 오늘이 섞였는지 알 수 없었다. 심5 채널 등은 위에서 채운 price_history
                # (날짜 포함)를 prior_closes_for로 읽는다 — 자체 유니버스 심도 같은 보강을 탄다.
                hold_now = rows[0]['foreign_hold_ratio']
                if len(rows) >= 2 and hold_now is not None:
                    stock['foreign_rate'] = hold_now
                    # [Sim8] foreign_change: info 축 세 항 중 하나. 이게 없으면 횡단면
                    # z가 퇴화해 info가 전 종목 비고 진입이 원천 차단된다.
                    # 같은 표의 어제 행이라 추가 콜 0.
                    if rows[1]['foreign_hold_ratio'] is not None:
                        stock.setdefault('foreign_change',
                                         round(hold_now - rows[1]['foreign_hold_ratio'], 3))
                # [Sim2] 20일 누적 외국인 순매매(거래량 대비 %). 하루짜리 foreign_change와
                # 달리 추세를 본다 — 2026-08-20 KOSPI 규칙마이닝 실측: 20일 누적이 매도
                # 국면(하위20%, 대략 -5% 이하)이면 그날 하루 반짝 매수는 노이즈였고
                # 10일 후에도 시장평균 대비 저조했다(-0.64%p/-1.22%p). 같은 표(20일치)에서
                # 재활용 — 추가 호출 0.
                ratios = [r['foreign_net'] / r['volume'] * 100 for r in rows
                          if r['volume'] and r['foreign_net'] is not None]
                if ratios:
                    stock.setdefault('frgn_net_20d', sum(ratios) / len(ratios))

                # [Sim12] 기관 20일 누적 수급·20일 평균 거래대금·외인 보유율 5일 변화.
                # frgn_net_20d와 같은 표에서 재활용(추가 호출 0). 2026-08-20 KOSPI
                # 규칙마이닝: "기관 20일 순매도 + 고PER" 조합이 단독 효과의 4배가
                # 넘는 회피 신호였다(fwd_10d -8.78%p/-8.48%p) — 그 게이트의 재료.
                orgn_ratios = [r['organ_net'] / r['volume'] * 100 for r in rows
                               if r['volume'] and r['organ_net'] is not None]
                if orgn_ratios:
                    stock.setdefault('orgn_net_20d', sum(orgn_ratios) / len(orgn_ratios))

                amounts = [r['close'] * r['volume'] for r in rows if r['volume'] is not None]
                if amounts:
                    stock.setdefault('amount_ma20', sum(amounts) / len(amounts))

                if len(rows) >= 6 and 'foreign_rate' in stock \
                        and rows[5]['foreign_hold_ratio'] is not None:
                    stock.setdefault('frgn_hold_chg_5d',
                                     round(stock['foreign_rate'] - rows[5]['foreign_hold_ratio'], 3))
            return stock

        with ThreadPoolExecutor(max_workers=10) as ex:
            enriched = list(ex.map(fetch_sparkline, stocks))

        # per/pbr/sector_name + 수급 보강 (Sim3 가치페어, Sim4/4-1 has_inst 조건용)
        # 종목당 최대 2콜(get_price_quote + get_investor_trend_estimate)을 순차로
        # 돌면 30종목에 수십 초가 든다 — sparkline과 같은 방식으로 병렬화한다.
        # kis 인스턴스를 스레드끼리 공유하는 이유는 스파크라인 단계와 같다: 그래야
        # get_price_quote의 인스턴스 캐시가(같은 종목이 중복 조회될 때) 의미가 있다.
        try:
            import threading
            from src.trade.kis_data_provider import KISDataProvider
            kis = KISDataProvider()

            # KIS 유량제한은 초당 20건(trade_engine.py의 다른 자리 주석 참고)인데
            # 이 아래 ThreadPoolExecutor(10)는 종목당 최대 3콜을 아무 간격 없이
            # 쏜다. 종목 수가 적을 때(개별 심 30종목)는 우연히 안 걸렸을 뿐, 08-19
            # 실측에서 풀을 89종목으로 합치자(연속 버스트가 길어지자) 종목당
            # 0~3.4%가 quote 응답 전체 결손(가짜 실패, 재조회하면 정상 값)으로
            # 조용히 삼켜졌다(`_get`이 rt_cd≠0에 재시도하지 않는 설계라 그대로
            # 빈 값이 된다). 유니버스를 합쳐 콜 수 자체는 줄었지만 그만큼 한
            # 버스트에 몰리면서 순간 동시 요청이 늘어난 탓이다. 종목마다 최대
            # 3콜이 이 잠금을 거치므로 전체 처리량은 최대 초당 (1/PACE_INTERVAL)
            # 콜로 묶인다 — 병렬 스레드 수(10)와 무관하게 유량제한 아래로 눌러둔다.
            # 조회 실패를 **센다**(2026-12-04까지 세지 않았다). 아래 세 블록이
            # 모두 `except Exception: pass`라 **몇 종목이 왜 결손인지 아무 데도
            # 남지 않았다.** 값을 0으로 지어내지는 않으므로(세 블록 모두 "값이
            # 있을 때만 붙인다") 거짓 수치는 안 생기지만, 하류 심이 '측정 불가'로
            # 거르는 이유를 사람이 못 본다 — 2026-08-19에 종목당 0~3.4%가 quote
            # 전체 결손이던 것도 별도 조사로만 알아냈다.
            #
            # 예외만 세면 절반이다. KIS는 `rt_cd≠0`에 **빈 dict**를 주고
            # `_get`이 재시도하지 않으므로, 가장 흔한 결손이 예외가 아니라
            # 빈 응답이다(08-19의 '가짜 실패'가 그것이다).
            #
            # `pace_lock`과 **다른 락**을 쓴다 — 페이싱 락을 재사용하면 집계가
            # 페이싱 대기와 직렬화된다.
            miss_lock = threading.Lock()
            miss: dict[str, int] = {}

            def _miss(kind: str):
                with miss_lock:
                    miss[kind] = miss.get(kind, 0) + 1

            pace_lock = threading.Lock()
            pace_state = {'last': 0.0}
            PACE_INTERVAL = 1.0 / 10  # 20건/초 한도에서 50% 여유(08-19 실측: 15건/초도 간헐 결손)

            def _pace():
                with pace_lock:
                    now = time.monotonic()
                    wait = pace_state['last'] + PACE_INTERVAL - now
                    if wait > 0:
                        time.sleep(wait)
                        now = time.monotonic()
                    pace_state['last'] = now

            def enrich_kis(stock):
                code = stock.get('code', '')
                needs_live_price = stock.pop('_needs_live_price', False)
                if not code:
                    return stock
                # PER/PBR + 등락률 + 52주 고저
                if (not (stock.get('per') and stock.get('pbr'))
                        or 'change_rate' not in stock or 'w52_hgpr' not in stock):
                    try:
                        _pace()
                        quote = kis.get_price_quote(code)
                        if not quote:
                            _miss('quote:빈응답')
                        for k in ('per', 'pbr', 'sector_name'):
                            if quote.get(k):
                                stock[k] = quote[k]
                        # get_universe()가 price를 안 준 종목은 price도 같은 이유로
                        # 실시간 KIS 값으로 덮어쓴다 — 네이버 frgn 값은 장중 전일
                        # 종가일 수 있어 '가격 > 이동평균' 진입 필터가 어긋난다.
                        if needs_live_price and quote.get('price'):
                            stock['price'] = quote['price']
                            stock['current_price'] = quote['price']
                        # get_universe()가 amount(거래대금)를 안 준 종목도 마찬가지다.
                        # 2026-08-20 실측: Sim11(감시목록이 code+name+pivot_price만
                        # 주는 리터럴)에서 amount가 항상 결손 → 유동성 게이트가
                        # `0 < MIN_AMOUNT`로 전량 탈락시켰다 — Sim5의 06-17 함정과
                        # 같은 유형(조회 실패를 0으로 읽으면 안 되는데, 여긴 아예
                        # 필드 자체가 없었다). 이미 amount가 있는 심(랭킹 API가
                        # 직접 준 값)은 덮어쓰지 않는다.
                        if 'amount' not in stock and quote.get('amount'):
                            stock['amount'] = quote['amount']
                        # 고정 유니버스(코드+이름만 든 리터럴)는 등락률이 없어 심의
                        # '당일 상승' 조건이 영원히 거짓이 된다 — Sim6가 6주간 거래
                        # 0건이던 원인이다. 네이버 frgn 페이지는 일봉이라 장중에 전일
                        # 값이 박제될 수 있어, 실시간인 KIS 현재가(prdy_ctrt)를 쓴다.
                        # 조회 실패(price=0)를 0%로 채우면 '보합'이라는 거짓이 되므로
                        # 그때는 키를 붙이지 않는다.
                        if 'change_rate' not in stock and quote.get('price'):
                            rate = quote.get('change_rate_pct', 0.0)
                            stock['change_rate'] = f"+{rate:.2f}%" if rate >= 0 else f"{rate:.2f}%"
                        # [Sim8] 52주 고저 — 앵커 판정(_nearness)의 재료. 0으로 채우면
                        # 앵커가 0으로 나뉘므로, 값이 있을 때만 붙인다.
                        for _f in ('w52_hgpr', 'w52_lwpr'):
                            if _f not in stock and quote.get(_f):
                                stock[_f] = quote[_f]
                        # [Sim9] 갭소진 판정 재료. 자체 유니버스(등락률 상위)로 들어온
                        # 종목엔 이 필드들이 없어 갭 계산 전에 전량 continue됐다.
                        for _f in ('open_price', 'day_high', 'day_low', 'prev_close'):
                            if _f not in stock and quote.get(_f):
                                stock[_f] = quote[_f]
                    except Exception as e:
                        _miss(f'quote:{type(e).__name__}')
                # 체결강도 — Sim4/4-1 진입 게이트(validate_tick_power)의 재료다.
                # 이게 없으면 유니버스 전체가 tick_power 0으로 보이고, 게이트는
                # 그걸 '전량 결손 = 측정이 죽었다'로 읽어 **전 종목을 막는다**.
                # 2026-08-13에 실전 계좌가 하루 종일 매수 0건이던 직접 원인이다.
                # 이 함수는 프로그램 경로와 페이퍼 경로가 **같이** 쓰므로 파리티가
                # 깨진 건 아니었다 — 양쪽이 똑같이 멎어 있었다.
                # 실패는 0.0으로 오므로 값이 있을 때만 붙인다 — 0을 적으면
                # '측정 불가'와 '체결강도 0'이 합쳐진다.
                if 'tick_power' not in stock:
                    try:
                        _pace()
                        tp = kis.get_tick_power(code, timeout=_TICK_TIMEOUT_SEC)
                        if tp:
                            stock['tick_power'] = tp
                        else:
                            _miss('tick_power:빈응답')
                    except Exception as e:
                        _miss(f'tick_power:{type(e).__name__}')
                # 수급 — 유니버스 자체에 이미 값이 있으면 덮어쓰지 않음
                if 'frgn_fake_ntby_qty' not in stock or 'orgn_fake_ntby_qty' not in stock:
                    try:
                        _pace()
                        trend = kis.get_investor_trend_estimate(code)
                        if not trend:
                            _miss('investor_trend:빈응답')
                        stock.setdefault('frgn_fake_ntby_qty', trend.get('frgn_fake_ntby_qty', 0))
                        stock.setdefault('orgn_fake_ntby_qty', trend.get('orgn_fake_ntby_qty', 0))
                    except Exception as e:
                        _miss(f'investor_trend:{type(e).__name__}')
                return stock

            with ThreadPoolExecutor(max_workers=10) as ex:
                enriched = list(ex.map(enrich_kis, enriched))

            # `self.log`를 쓰지 않는다 — 이 함수는 ctx 없이도 불린다(아래 DART
            # 블록 주석에 그 이유가 있다). 아무것도 안 빠진 런은 조용하다.
            if miss:
                detail = ' · '.join(f'{k} {v}' for k, v in sorted(miss.items()))
                print(f'[Enrich] KIS 결손 {sum(miss.values())}건'
                      f'/{len(enriched)}종목 — {detail}')
        except Exception as e:
            # 여기까지 오면 보강이 **통째로** 안 돈 것이다(공급자 생성 실패 등).
            # 그걸 조용히 넘기면 전 종목이 per·tick_power 없이 내려가고, 하류
            # 게이트는 그걸 '전량 결손'으로 읽어 매수를 전부 막는다
            # (2026-08-13 실전 0체결이 그 모양이었다).
            print(f'[Enrich] KIS 보강 전체 실패 — 전 종목이 per·체결강도·수급 '
                  f'없이 내려간다: {type(e).__name__}: {e}')

        # DART 재무 — 심3의 TTM 밸류(per_ttm·pbr_ttm)와 심11의 성장률.
        # KIS 종목분석 7종이 2026-11-11 16:00에 막혀(FHKST66430300 → 404) 심3은
        # 판정 전부 `no_ttm_val`, 심11은 100% `no_eps`가 됐다. 분기 보고서는
        # 분기당 한 번만 바뀌므로 캐시만 읽는다 — 여기서 API를 부르지 않는다.
        # 이 함수는 프로그램(실전) 경로와 페이퍼 경로가 **같이** 쓴다(파리티).
        # self.log를 쓰지 않는다 — 이 함수는 ctx 없이도 불린다(보강 로직만 쓰는
        # 호출부·테스트가 그렇게 만든다). ctx를 참조하면 보강 전체가 죽는다.
        try:
            from src.data import dart_fundamentals
            _applied, _total = dart_fundamentals.apply(enriched)
            if _total:
                print(f"[Enrich] DART 재무 {_applied}/{_total}종목")
        except Exception as e:
            # 캐시가 없으면 심3·심11이 각자 측정 불가로 거른다 — 0을 넣지 않는다.
            print(f"[Enrich] DART 재무 적용 실패(심3·심11은 측정 불가로 거른다): {e}")

        return enriched

    @staticmethod
    def _universe_sizes_line(simulators, own_universes) -> str:
        """`Sim10Orchestrator 100 · Sim4Bull 30 · …` — 많이 요청한 순.

        합계도 같이 낸다. 합계와 유일 종목 수의 차가 중복 제거량이고, 그 둘이
        벌어지면 "심을 지웠는데 풀이 커졌다" 같은 모양을 바로 읽을 수 있다
        (2026-11-26: 요청 232건 → 유일 177종목).
        """
        sizes = [(sim.__class__.__name__, len(uni))
                 for sim, uni in zip(simulators, own_universes) if uni]
        if not sizes:
            return '자체 유니버스 심 없음'
        sizes.sort(key=lambda kv: -kv[1])
        total = sum(n for _, n in sizes)
        return (f"요청 {total}건: "
                + ' · '.join(f'{name} {n}' for name, n in sizes))

    @staticmethod
    def _breadth_momentum(rates):
        """top100 등락률 리스트 → (breadth%, momentum median). 측정 불가면 None.

        측정 불가는 둘이다:
          - 빈 리스트
          - **아직 안 움직인 장** — 등락률이 0이 아닌 종목이 표본의
            MIN_MOVED_RATIO 미만이면 개장 전/직후라 값이 없는 것이다.

        두 번째가 2026-08-06부터 리베로 예측을 통째로 망가뜨렸다. 그날부터 첫
        관측이 09:00 정각으로 앞당겨졌는데, 네이버 시총 페이지는 그 시각에
        아직 전일 종가라 100종목이 전부 0.00%로 보인다. `r > 0`이 하나도 없으니
        breadth 0으로 기록됐고, `finalize_eod`가 그날 **첫** EOD 예측을
        calibration에 쓰므로 예측값이 통째로 0이 됐다(08-13: 09:00에 3.0,
        10분 뒤 95.0). 표본 수 가드(80 미만이면 None)는 "표본은 100개인데 전부
        안 움직였다"를 잡지 못한다.

        **0.00과 음수는 다르다.** 전 종목이 하락한 날은 측정 가능한 날이고
        breadth 0이 정답이다 — 그걸 '측정 불가'로 버리면 진짜 폭락일을 잃는다.
        """
        if not rates:
            return None
        if sum(1 for r in rates if r != 0) < len(rates) * MIN_MOVED_RATIO:
            return None
        ups = sum(1 for r in rates if r > 0)
        return round(ups / len(rates) * 100, 1), round(_median(rates), 2)

    def _top100_trend_from_csv(self, csv_path='output/kospi_top100_close.csv', lookback=10):
        """종가 시계열 CSV(wide)에서 종목별 ADX 근사의 median. 실패 시 None."""
        import csv as _csv
        try:
            with open(csv_path, 'r', encoding='utf-8-sig') as f:
                rows = list(_csv.reader(f))
        except Exception:
            return None
        if len(rows) < 3:
            return None
        header = rows[0]
        data = rows[1:][-lookback:]
        adxs = []
        for col in range(1, len(header)):
            series = []
            for r in data:
                if col < len(r):
                    try:
                        series.append(float(r[col]))
                    except ValueError:
                        pass
            if len(series) >= 2:
                adxs.append(_adx(series))
        return round(_median(adxs), 1) if adxs else None

    def _fetch_top100_breadth(self):
        """네이버 시총 상위 KOSPI top100 장중 등락률 → 실측 국면 지표.

        fetch_kospi_top100.py와 동일 소스(src.data.naver_api 시총 목록). 표본이 80
        미만이면 부분 실패로 보고 None (왜곡된 실측으로 채점 오염 방지).

        반환: {'breadth','momentum','sample','codes','extra'} 또는 None.
        `extra`는 OBS_EXTRA의 부분집합이다 — 시총·현재가·거래량 중 빈 값이 있으면
        등락률에서 나오는 열만 담긴다.

        [2026-09-11] 원천이 sise_market_sum HTML 표 → 네이버 JSON API다. 09-10에 옛
        페이지가 stock.naver.com으로 302되자 표를 못 찾아 None이 됐고, 리베로
        나우캐스트가 조용히 스킵됐다(src/data/naver_api.py 독스트링).
        """
        from src.core import net
        from src.data import naver_api

        rows = naver_api.stock_list('marketValue', 'KOSPI', 100, policy=net.FAST)
        rows = [r for r in (rows or []) if r['change_rate'] is not None]
        if len(rows) < 80:
            return None
        codes = [r['code'] for r in rows]
        rates = [r['change_rate'] for r in rows]
        caps = [r['market_cap'] for r in rows]
        prices = [r['price'] for r in rows]
        volumes = [r['volume'] for r in rows]
        bm = self._breadth_momentum(rates)
        if bm is None:
            # 표본은 찼는데 아직 안 움직였다(개장 직후). 여기서 언팩하면 터지고,
            # 0으로 적으면 08-06~08-13처럼 리베로 예측이 통째로 0이 된다.
            return None

        def _clean(xs):
            return xs if all(x is not None for x in xs) else None

        return {
            'breadth': bm[0], 'momentum': bm[1], 'sample': len(codes), 'codes': codes,
            'extra': market_extras(rates, _clean(caps), _clean(prices), _clean(volumes)),
            # 리베로 6단계 국면의 장중 행. 현재가가 없는 종목은 뺀다(0으로 채우지 않는다).
            'live': {r['code']: {'price': r['price'], 'change_rate': r['change_rate']}
                     for r in rows if r['price']},
        }

    def _append_regime_observation(self, now_kst, live_breadth) -> None:
        """국면 관측 이력에 한 건 남긴다 — 10분 해상도, 분 단위 시각.

        라벨러·하네스·판정기가 학습·검증에 쓰는 유일한 원천이다. 나우캐스트의
        `measurements`는 시간당 1건만 남기므로(`_hour_label`) 여기를 대신할 수 없다.

        `live_breadth`가 없으면(수집 실패) 아무것도 쓰지 않는다 — 없는 관측을
        지어내면 이력이 오염된다. 기록 실패가 매매를 막지도 않되 조용히 넘기지도 않는다.
        """
        if not live_breadth:
            return
        try:
            from src.strategy.regime_observations import append_observation, month_path
            from src.strategy.regime_state import read_regime
            # 그 순간 심들을 게이팅하고 있던 국면을 같이 남긴다. 관측치로 다시
            # 계산한 값이 아니라 **봇이 읽은 값**이다 — 임계값도 코드도 나중에
            # 바뀌므로 재계산은 당시 판단을 복원하지 못한다.
            #
            # 2026-08-30에 "심6이 BEAR 창(08-18~21)에 왜 0건이었나"를 소급으로
            # 답할 수 없었다. 라벨이 남는 곳이 없었기 때문이다.
            #
            # 읽기 실패는 빈 칸이다(SIDEWAYS로 채우지 않는다) — 모르는 것과
            # '횡보였다'는 다르다. read_regime이 이미 그 계약을 지킨다.
            # 워커에는 data_dir가 없다. read_regime의 기본값(레포 data/)이
            # 심들이 읽는 것과 같은 파일이다.
            regime, bull_score = read_regime()
            extra = dict(live_breadth['extra'] or {})
            extra['regime'] = regime
            extra['bull_score'] = bull_score
            append_observation(
                month_path(now_kst),
                now_kst.strftime('%Y-%m-%d %H:%M'),
                live_breadth['breadth'], live_breadth['momentum'],
                self._top100_trend_from_csv(),
                live_breadth['sample'], 'top100_live',
                extra=extra)
        except Exception as e:
            self.log_error(f"국면 관측 이력 기록 실패: {e}")

    def _backfill_breadth_kis(self, hhmm: str, codes: list) -> float | None:
        """KIS 당일분봉으로 특정 시각(HH:MM)의 top100 breadth 복원 — 런 결측 백필 전용.

        종목당 1콜(총 ~100콜, 유량제한 초당 20건 고려 0.06s 간격). 표본 80 미만이면 None.
        """
        import time as _time
        if not codes:
            return None
        if self._kis_provider is None:
            from src.trade.kis_data_provider import KISDataProvider
            self._kis_provider = KISDataProvider()
        hhmmss = hhmm.replace(':', '') + '00'
        self.log(f"  [백필] {hhmm} 시점 breadth 복원 시작 ({len(codes)}종목, KIS 분봉)")
        ups, total = 0, 0
        for code in codes:
            d = self._kis_provider.get_minute_price_at(code, hhmmss)
            if d:
                total += 1
                if d['price'] > d['prev_close']:
                    ups += 1
            _time.sleep(0.06)
        if total < 80:
            self.log_error(f"  [백필] 표본 부족({total}) — 채점 보류")
            return None
        breadth = round(ups / total * 100, 1)
        self.log(f"  [백필] {hhmm} breadth={breadth}% (표본 {total})")
        return breadth

    def _get_actual_breadth_from_csv(self, csv_path: str = 'output/kospi_top100_close.csv') -> float | None:
        """KOSPI top100 CSV의 최근 2행으로 오늘 실제 브레드스(상승 종목 비율%) 산출.
        CSV 마지막 행이 오늘 날짜가 아니면(stale) None — 얼어붙은 값을 정답으로 쓰지 않는다."""
        try:
            with open(csv_path, 'r', encoding='utf-8-sig') as f:
                text = f.read()
        except Exception as e:
            self.log_error(f"KOSPI 브레드스 CSV 산출 실패: {e}")
            return None
        expected_date = self.ctx.now_kst.strftime('%Y%m%d')
        return breadth_from_csv_text(text, expected_date)

    def _fetch_portfolio_prices(self, codes: list) -> dict:
        """
        Buzz Filter 이탈 종목의 현재가를 네이버에서 직접 조회합니다.
        네이버 basic API의 closePrice — 장중엔 현재가, 마감 뒤엔 종가다.
        못 얻은 종목은 넣지 않는다(0을 넣으면 '가격 0'이 된다).
        """
        from src.data import naver_api

        prices = {}
        for code in codes:
            price = naver_api.current_price(code)
            if price:
                prices[code] = price
                self.log(f"    {code}: {prices[code]:,}원")
            else:
                self.log_error(f"    {code} 현재가 조회 실패")
        return prices

    def _fetch_kis_prices(self, codes: list) -> dict:
        """블라인드 보유 종목의 현재가를 KIS 단건 시세로 보강한다(lite 경로 전용).

        네이버 스크래핑(_fetch_portfolio_prices)보다 훨씬 가볍다 — 이미 인증된
        토큰을 재사용하는 REST 콜 하나다(get_price_quote). 초당 20건 유량제한을
        고려해 코드당 0.06초 페이스를 둔다(_backfill_breadth_kis와 동일 페이스).
        블라인드 종목은 보통 사이클당 1~4개라 lite 예산에 무리가 없다.
        """
        import time as _time
        if self._kis_provider is None:
            from src.trade.kis_data_provider import KISDataProvider
            self._kis_provider = KISDataProvider()
        prices = {}
        for code in codes:
            try:
                quote = self._kis_provider.get_price_quote(code)
                if quote.get('price'):
                    prices[code] = quote['price']
                    self.log(f"    {code}: {prices[code]:,}원 (KIS)")
            except Exception as e:
                self.log_error(f"    {code} KIS 현재가 조회 실패: {e}")
            _time.sleep(0.06)
        return prices

