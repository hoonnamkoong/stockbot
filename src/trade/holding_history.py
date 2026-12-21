"""보유 종목 가격 이력 공급.

청산 로직은 '그날 후보 목록'에서 보유 종목의 이력을 찾는다. 그런데 엔진은 심마다
방향성 유니버스(예: 오늘의 상승률 상위 30)만 넘기므로, 손실 중인 보유 종목은
구조적으로 목록에 없다. 그러면 이력 기반 청산 판정이 조용히 **꺼진다**.
그래서 보유 종목은 후보 유무와 상관없이 KIS 일봉으로 이력을 반드시 채운다.

'꺼진다'이지 '고정 %로 퇴화한다'가 아니다. 고정 폴백은 2026-11-28 `36ea69439`가
제거했고(심4 `atr_pct=3.0` → -9% 고정 손절), 지금 소비자는 전부 판정을 건너뛴다
(sim1·3·4·4-3·5 전수 확인). 두 서술은 위험의 방향이 반대다 — 고정 %라면 손절선이
남지만 실제로는 그 사이클에 ATR 손절선이 **없다**. 사람이 읽는 알림 문구가 이
파일의 서술을 그대로 쓰므로, 낡은 표현을 여기 남기면 알림으로 되살아난다.
"""
import time

from src.core import clock

# 소비자 중 최대 필요량이 직전 종가 20개(심5 MIN_HISTORY). 휴장·결손 여유 5일.
# KIS는 한 번 호출에 최대 100행을 주므로 종목당 1콜이면 충분하다.
HISTORY_DAYS = 25

# 같은 종목의 공급 실패 알림 반복 억제(분). 사이클이 2분이라 억제가 없으면 한 종목이
# 하루 수백 건을 쏟고, 그 도배는 알림이 없는 것과 같다. 별도 상태 파일을 만들지 않고
# src/alerts.py의 기존 alert_dedup.json(배포 배선이 있는 것)을 쓴다.
SUPPLY_ALERT_COOLDOWN_MIN = 60

# 공급 실패가 **연속 이만큼의 런**에서 나와야 알린다.
#
# 왜: 2026-12-21 14:43 KST(런 50737229196), KIS가 일봉 TR에 HTTP 500을 한 번 주고
# 종목 하나(보유 1개)의 공급이 실패해 🚨 장애 알림이 나갔다. 그런데 그 한 런뿐이었고
# (장중 120런 중 1런) 2분 뒤 다음 런이 스스로 복구했다 — `_get`은 500을 일부러
# 재시도하지 않고, `get_daily_history`는 실패를 캐시하지 않으므로 설계대로다.
# 알림은 사실이되 범위가 한 사이클이었고, 거짓에 가까운 알림은 진짜 알림을 가린다.
#
# 문턱 2는 2026-12-17 `906d91661`(같은 부류를 닫은 선례)의 READINESS_ALERT_RUNS와
# 같은 값이고, 세는 장치도 그때와 같은 `alerts.bump_outage_streak`을 쓴다 — 새 상태
# 파일도 새 헬퍼도 만들지 않는다.
#
# 같은 런 안의 재시도는 기각했다: 레포의 명시적 정책 2곳(kis_data_provider `_get`,
# core/net)을 뒤집는 일이고, 편익은 120런에 1건인데 비용은 모든 KIS 호출에 걸린다.
SUPPLY_ALERT_RUNS = 2

# 후보가 이미 가진 이력이 MIN_CAND_HISTORY행보다 짧으면 조회한다. 존재 여부만 보면
# 2행짜리 이력이 공급을 막아 prior_closes가 None을 주고 청산 판정이 다시 꺼진다.
# 상수는 소비자 쪽(history_of)과 공유해야 해서 base_simulator에 정의하고 가져온다.
from src.strategy.simulators.base_simulator import MIN_CAND_HISTORY  # noqa: E402


def make_kis_provider():
    """공급자 생성 지점. 생성 시 인증·네트워크를 건드리므로 테스트가 여기를 막는다."""
    from src.trade.kis_data_provider import KISDataProvider
    # 디스크 캐시는 런 사이에 살아남지 않는다(어떤 워크플로도 kis_financial_cache.json을
    # 복원·배포하지 않는다). 그런데 persist면 조회마다 전체 파일을 다시 쓴다
    # (최대 15회/사이클). 같은 런 안의 중복 조회는 클래스 레벨 _disk_cache가 막는다.
    return KISDataProvider(persist_disk_cache=False)


# 이 프로세스의 공급 집계. 판정(알릴까 말까)은 여기서 하지 않고 루프가 끝난 뒤
# `finalize_supply_alert`가 한 번 한다.
#
# 왜 심 단위로 판정할 수 없나: attach_holding_history는 심마다 불리고, 실제 사고에서
# **성공한 심이 먼저 돌고 실패한 심이 나중에 왔다**(2026-12-21: BullRide 3종목 성공 →
# BullTightStop에서 000155 실패). 심 하나를 보고 "이 런이 장애다/아니다"를 말할 수 없다.
#
# 발송을 심 루프 밖으로 뺀 이유는 그대로 유효하다 — 심마다 동기 발송하면 텔레그램
# 장애 때 심당 최대 ~30초(타임아웃 15초 x 재시도)가 쌓이고, SYNC_STAGE_DEADLINE_SEC
# (심 사이에서만 검사)가 뒤 심들을 잘라 주문은 나가고 심 상태가 안 올라간다.
_supply_fetched = 0       # 네트워크에 나간 조회 수. '측정 불가'와 '정상'을 가르는 분모다
_supply_failed: list = []  # 공급 실패 종목(순서 유지, 중복 제거)
_finalized = False        # 판정은 런당 한 번. 두 번 세면 한 런이 문턱을 혼자 넘는다


def _reject_reason():
    """공급 실패의 사유를 공급자의 거부 집계에서 꺼낸다. 기록이 없으면 ''.

    2026-12-03 326030 공급 실패를 진단하는 데 런 로그를 뒤져야 했다. 알림은
    "KIS가 이력을 주지 않아"라고만 말하고 실제 사유는 다른 줄
    (`[KIS 거부] FHKST03010100 HTTP 500`)에 있었다 — 그 줄에는 종목코드도
    '공급'도 '실패'도 없어서 틀린 표현으로 두 번 찾았다. 사람이 같은 길을 다시
    걷지 않도록 알림이 사유를 들고 간다.

    형식은 EOD 쪽 `_report_sim11_fetch`와 같게 둔다 — 같은 집계를 읽으니 같은
    모양이어야 한다(reject_counts는 (tr_id, 거부코드) -> 횟수).

    빈 문자열은 '사유 없음'이 아니라 **'기록 없음'**이다. 연결 차단기가 걸리면
    `_get`이 네트워크에 나가지 않고 {}를 돌려주며 거부를 남기지 않는다 — 그 둘을
    합치면 '측정 불가'를 '문제 없음'으로 읽게 된다.

    값(종목코드·파라미터)은 싣지 않는다 — `_log_reject`와 같은 이유다(public 레포).
    """
    try:
        from src.trade.kis_data_provider import KISDataProvider
        tr = KISDataProvider.TR_DAILY_HISTORY
        return ', '.join(f'{t} {code}x{n}'
                         for (t, code), n in sorted(KISDataProvider.reject_counts.items())
                         if t == tr and n)
    except Exception:
        return ''


def _alert_supply_failed(codes, log, *, streak=None, now=None):
    """(a) 공급 실패 — KIS가 이 보유 종목들의 일봉을 주지 않았다 — 만 알린다.

    런당 **한 통**으로만 보낸다(키 하나, 본문에 종목 목록). 키를 하나로 두면 종목별
    키가 alert_dedup.json에 쌓이는 문제도 같이 사라진다. 발송 시점을 루프 밖으로
    뺀 이유는 `_supply_fetched` 주석에 있다.

    (b) 공급은 됐으나 이력이 짧아 prior_closes_for가 None을 주는 경우는 여기서 알리지
    않는다(심1·심4가 로그 한 줄만 남긴다). 문구에 그 구분을 박아 두어, 무음 심을
    진단하는 사람이 이 알림이 없다고 (b)까지 없다고 읽지 않게 한다.
    알림 경로의 어떤 실패도 매매 경로로 올리지 않는다 — 알리려던 문제보다 나빠진다.
    """
    try:
        from src import alerts
        alerts.send_alert_once(
            key='hist_missing',
            text=(f"보유 종목 {len(codes)}개({', '.join(codes)})의 일봉 공급 실패 — KIS가 "
                  f"이력을 주지 않아 이력 기반 청산 판정(ATR 손절·RSI2 과열 등)이 이번 "
                  f"사이클 꺼집니다. 고정 %로 대체하지 않으므로 그 손절선은 "
                  f"<b>없습니다</b>(트레일링·고정 하드손절은 그대로 돕니다).\n"
                  f"사유: {_reject_reason() or '기록 없음 — 연결 차단기면 네트워크에 나가지 않아 거부가 안 남는다'}\n"
                  + (f"지속: 연속 {streak}런째입니다(문턱 {SUPPLY_ALERT_RUNS}런 — "
                     f"한 사이클 blip은 알리지 않습니다).\n" if streak else "")
                  + f"참고: 공급은 됐지만 이력이 짧아 못 쓰는 경우는 이 알림과 별개이며 "
                    f"여기서 알리지 않습니다(심1·심4 로그 확인)."),
            now=now or clock.now(), cooldown_min=SUPPLY_ALERT_COOLDOWN_MIN, log=log)
    except Exception as e:
        log(f"  [계측] 보유 이력 공급 실패 알림 자체가 실패 {type(e).__name__}: {e!r}")


def _record_supply(fetched, failed_codes):
    """이 심의 공급 결과를 프로세스 집계에 더한다. 판정은 finalize가 한다."""
    global _supply_fetched
    _supply_fetched += fetched
    for code in failed_codes:
        if code not in _supply_failed:
            _supply_failed.append(code)


def finalize_supply_alert(*, now=None, log=print, data_dir=None):
    """런당 한 번, 매매 루프가 끝난 뒤 공급 실패를 판정하고 알린다. 발송했으면 1.

    상태는 둘이 아니라 **셋**이고, 접으면 안 된다:

    | 상태      | 조건                  | 처리                        |
    |-----------|-----------------------|-----------------------------|
    | 장애      | 조회≥1 **그리고** 실패≥1 | streak +1                   |
    | 정상      | 조회≥1 **그리고** 실패 0 | streak 0으로 리셋           |
    | 측정 불가 | 조회 0                 | **카운터를 건드리지 않는다** |

    조회 0은 보유가 없거나 후보 이력이 전부 충분했다는 뜻이다. 이걸 '정상'으로 접으면
    카운터가 그런 런마다 리셋돼 문턱에 **영영 닿지 못한다** — 조회 실패를 0으로 채우는
    것과 같은 부류의 잘못이다.

    억제했다는 사실은 로그에 남긴다. 안 보낸 것과 안 돈 것이 같은 모양이면,
    다음 사람이 "알림이 없었으니 문제도 없었다"로 읽는다.

    카운터가 db-data 왕복에서 밀릴 수 있다(bump_outage_streak docstring). 밀리면
    **덜 울리는 쪽으로** 틀린다 — 지속 장애는 다음 런이 다시 세므로 늦어질 뿐이다.

    이 함수의 어떤 실패도 매매 경로로 올리지 않는다.
    """
    global _finalized
    if _finalized:
        return 0
    _finalized = True
    if not _supply_fetched:
        log("  [계측] 보유 이력 공급 판정 생략 — 이 런은 조회 0건이다(측정 불가, "
            "연속 카운터 미접촉)")
        return 0
    failed = list(_supply_failed)
    try:
        from src import alerts
        streak = alerts.bump_outage_streak('hist_supply', bool(failed),
                                           data_dir=data_dir, log=log)
        if not failed:
            return 0
        if streak < SUPPLY_ALERT_RUNS:
            log(f"  [계측] 보유 이력 공급 실패 {failed} — 연속 {streak}런째라 알림 "
                f"억제(문턱 {SUPPLY_ALERT_RUNS}런). 다음 런도 실패하면 보낸다.")
            return 0
        _alert_supply_failed(failed, log, streak=streak, now=now)
        return 1
    except Exception as e:
        log(f"  [계측] 보유 이력 공급 판정 자체가 실패 {type(e).__name__}: {e!r}")
        return 0


def supply_holding_history(codes, cand_by_code, provider, *, log=print, label=''):
    """후보에 이력이 없는 보유 종목만 KIS 일봉으로 받아 {code: [{date, close}]}로 돌려준다.

    조회에 실패한 종목은 결과에 키 자체가 없다. 빈 리스트로 채우면 '측정 불가'가
    '이력 없음'으로 읽혀 값이 위조되기 때문이다.
    """
    t0 = time.monotonic()
    out = {}
    failed_codes = []
    fetched = 0
    cand_by_code = cand_by_code or {}
    for code in list(codes or []):
        if len((cand_by_code.get(code) or {}).get('price_history') or []) >= MIN_CAND_HISTORY:
            continue  # 후보 이력이 충분하면 콜을 쓰지 않는다
        fetched += 1
        try:
            rows = provider.get_daily_history(code, days=HISTORY_DAYS)
            hist = [{'date': r['date'], 'close': r['close']}
                    for r in (rows or []) if r.get('date') and r.get('close')]
        except Exception:
            hist = []  # 한 종목의 실패(상폐·ETF 등)가 다른 종목을 막지 않는다
        if hist:
            out[code] = hist
        else:
            failed_codes.append(code)  # 루프 안에서는 모으기만 한다 — 발송은 루프 뒤
    # 발송하지 않고 집계만 한다 — 판정은 루프가 끝난 뒤 finalize_supply_alert가 한다.
    _record_supply(fetched, failed_codes)
    elapsed = time.monotonic() - t0
    # 이 줄은 사이클당 한 번이 아니라 심마다 한 번 나온다. 첫 심이 조회를 전부 떠안고
    # 나머지는 ≈0초라, 어느 심 줄인지 알아야 최댓값을 고를 수 있다.
    log(f"  [계측] 보유 이력 공급{f'({label})' if label else ''} {len(out)}종목 · "
        f"실패 {len(failed_codes)}{failed_codes if failed_codes else ''} · {elapsed:.1f}초 (조회 {fetched})")
    return out


def attach_holding_history(sim, sim_candidates, get_provider, *, log=print, log_error=print):
    """sim.price_history를 채운다. 페이퍼·실전 두 경로가 이 함수 하나를 쓴다.

    실패 정책도 한 곳에 둔다: 이력은 보조 입력이라 인프라 실패(import·공급자 생성)는
    삼키고 이력 없이 sim.run을 계속한다 — 심을 건너뛰면 손실 포지션이 방치된다.
    단 TypeError·AttributeError·KeyError는 프로그래밍 오류라 그대로 올려 상위
    핸들러가 기록하게 한다. 삼키면 모든 이력 기반 청산 판정이 조용히 꺼진다.
    **재던지기는 공급 호출에만 적용된다.** 공급자 조달은 KeyError를 포함해 모든 예외를
    삼킨다(토큰 응답에 키가 없어도 이력 없이 진행). 조달 구간은 재던지지 않는다.
    """
    sim.price_history = {}  # 이전 값 승계에 기대지 않고 매번 명시한다
    portfolio = sim.state.get('portfolio')
    if not portfolio:
        return  # 공급할 것도, 공급자를 만들 이유도 없다
    # 두 구간을 일부러 다르게 다룬다. 합치지 말 것.
    # 1) 공급자 조달은 인증·네트워크를 건드리는 인프라 작업이다. 토큰 응답에 키가
    #    없는 경우처럼 KeyError 등으로도 터질 수 있으므로 모든 예외를 삼키고 이력
    #    없이 진행한다 — 이력이 없어도 하드손절·타임스탑은 돌아야 한다.
    try:
        provider = get_provider()
    except Exception as e:
        sim.price_history = {}
        log_error(f"보유 이력 공급자 조달 실패(이력 없이 진행) {type(e).__name__}: {e!r}")
        return
    # 2) supply_holding_history 호출은 우리 코드다. 여기서 나는 TypeError 등은
    #    프로그래밍 오류이고, 삼키면 모든 이력 기반 청산 판정이 조용히 꺼지므로
    #    올려서 상위 핸들러가 기록하게 한다.
    try:
        sim.price_history = supply_holding_history(
            portfolio, {s['code']: s for s in sim_candidates if s.get('code')},
            provider, log=log, label=sim.__class__.__name__)
    except (TypeError, AttributeError, KeyError):
        raise
    except Exception as e:
        sim.price_history = {}
        log_error(f"보유 이력 공급 실패(이력 없이 진행) {type(e).__name__}: {e!r}")
