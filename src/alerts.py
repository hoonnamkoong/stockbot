"""장애 알림 — "봇이 뭔가 잘못했다"를 사람에게 보내는 유일한 경로.

리포트(notifier.py)와 다르다. 리포트는 발송 슬롯 게이트(src/report/gate.py —
11:00·14:00)의 제한을 받지만, 여기는 받지 않는다. 장애는 정해진 시각에 나지 않는다.

왜 필요했나: 2026-08-08 점검에서, 실거래에서 가장 위험한 두 신호가 전부
표준출력에만 남는다는 게 드러났다.
  - program_trader의 "락을 빼앗겼습니다 — 중복 체결 가능성"
  - trade_executor의 "이 체결이 집계에서 누락될 수 있습니다"
둘 다 BaseWorker.log_error()를 썼는데 그건 print 한 줄이다. 실제 돈이 두 번
나갔을 수 있는 신호가 GitHub Actions 로그에만 남아 아무도 보지 않았다.
(2026-07-08에 179만원어치 청산이 집계에서 통째로 빠진 것도 같은 계열이다.)
"""

import json
import os
from datetime import datetime, timedelta

DEFAULT_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
STATE_FILENAME = 'alert_dedup.json'


def _telegram_manager():
    """테스트가 갈아끼울 수 있도록 한 겹 둔다."""
    from src.telegram_manager import TelegramManager
    return TelegramManager()


ALERT_TITLE = '🚨 <b>StockBot 장애</b>'
# 장애가 아닌 통지(정산 완료 등)의 머리글. 전부 "장애"로 보내면 사람이 길들여진다.
NOTICE_TITLE = '📒 <b>StockBot 알림</b>'


def send_alert(text: str, log=print, title: str = ALERT_TITLE) -> bool:
    """장애 알림을 즉시 보낸다. 반복 억제 없음.

    발송 실패로 예외를 올리지 않는다 — 알림이 터져서 매매 경로가 죽으면
    원래 알리려던 문제보다 나빠진다. 대신 실패 자체를 로그에 남긴다: 알림이
    안 갔다는 사실까지 조용하면 "장애가 없었다"와 구분이 안 된다.

    title은 장애가 아닌 통지를 같은 경로로 보내기 위한 것이다(NOTICE_TITLE).
    """
    try:
        ok = bool(_telegram_manager().send_message(f"{title}\n\n{text}"))
        if not ok:
            log('[Alerts] 알림 발송에 실패했습니다: send_message가 False를 반환했습니다.')
        return ok
    except Exception as e:
        log(f'[Alerts] 알림 발송에 실패했습니다: {e}')
        return False


def send_alert_once(key: str, text: str, now: datetime, cooldown_min: int = 60,
                    data_dir: str | None = None, log=print,
                    title: str = ALERT_TITLE) -> bool:
    """같은 key의 알림을 cooldown_min 안에서는 한 번만 보낸다.

    태스커가 2분 주기가 되면서 필요해졌다. 휴장 판정 실패처럼 하루 종일
    이어지는 장애는 매 트리거마다 울리면 하루 195건이 되고, 그러면 텔레그램
    rate limit에 걸리거나 사람이 둔감해진다 — 어느 쪽이든 알림이 없는 것과 같다.

    발송에 실패하면 기록하지 않는다. 못 보낸 알림을 '보냈다'로 적으면 쿨다운
    동안 장애가 통째로 묻힌다.
    """
    path = os.path.join(data_dir or DEFAULT_DATA_DIR, STATE_FILENAME)
    state = _load_state(path)

    last = state.get(key)
    if last:
        try:
            if now - datetime.fromisoformat(last) < timedelta(minutes=cooldown_min):
                log(f'[Alerts] {key} 알림 억제(쿨다운 {cooldown_min}분 이내)')
                return False
        except Exception:
            pass  # 파싱 불가한 기록은 '보낸 적 없다'로 본다 — 침묵보다 중복이 낫다

    if not send_alert(text, log, title=title):
        return False

    state[key] = now.isoformat()
    _save_state(path, state, log)
    return True


# 휴장 판정 실패 알림의 반복 억제 간격(분). 트리거가 2분이라 억제가 없으면
# 하루 195건이 된다. 장중(6.5시간)에 6~7번 울리는 셈이라 무시하기는 어렵다.
HOLIDAY_ALERT_COOLDOWN_MIN = 60


def notify_holiday_check_failed(today_display: str, now: datetime, log=print) -> bool:
    """거래일 판정 불가 — 봇이 통째로 멈춘다는 신호.

    **매매 경로와 스크래핑 경로가 같은 함수를 쓴다.** 2026-08-08 구조 변경으로
    스크래퍼는 trade_loop가 깨우는 종속 워크플로가 됐는데, 이 알림이 스크래퍼
    쪽에만 있었다 — 판정에 실패하면 trade_loop가 dispatch보다 앞에서 return하므로
    **정확히 그 시나리오에서 알림이 도달할 수 없었다.** 양쪽에 복사본을 두면
    문구가 갈리므로 여기 하나만 둔다.

    should_notify()의 정각 제한을 받지 않는다(모듈 docstring 참고) — 이건
    리포트가 아니라 "봇이 멈췄다"이고, 15/30/45분 런에서 침묵하면 장애를 놓친다.
    """
    return send_alert_once(
        'holiday_check_failed',
        f"<b>휴장 판정 실패</b>\n\n"
        f"{today_display} — 거래일 여부를 확인하지 못해 봇을 정지했습니다.\n"
        f"KIS chk-holiday 조회에 실패했습니다.\n"
        f"매매·스크래핑이 모두 멈춥니다(매매가 스크래퍼를 깨우는 구조).\n\n"
        f"수동 실행: trading.yml(실전 매매) / scraper.yml(스크래핑) → Run workflow\n"
        f"→ force_run 체크\n"
        f"⚠️ <b>먼저 오늘이 휴장일이 아님을 직접 확인한 뒤에만 사용하세요.</b>\n"
        f"이 옵션은 휴장일 게이트를 완전히 우회하며, 켜면 실매수 주문이 나갑니다.",
        now=now,
        cooldown_min=HOLIDAY_ALERT_COOLDOWN_MIN,
        log=log,
    )


REGIME_ALERT_COOLDOWN_MIN = 60


def notify_regime_refresh_failed(now: datetime, log=print) -> bool:
    """국면 갱신 실패 — 매매가 동결된 국면으로 계속 돈다는 신호.

    국면은 매매의 입력이다(프로그램 매매 소유권 판정과 Sim10의 하위 전략 선택이
    이걸 읽는다). 갱신이 실패하면 루프는 멈추지 않고 **직전 값으로 계속 매매한다**
    — 설계된 동작이고(한 격자 실패로 매매를 멈출 이유는 없다) 그래서 조용하다.

    2026-10-07~11-20에 그 조용함의 값을 치렀다: Stage 0이 44일 내내 같은 예외로
    스킵됐는데 로그는 print뿐이라 한 통도 나가지 않았고, 실전 매매가 10-07 15:40의
    SIDEWAYS로 소유권을 정했다. 결손을 알려준 건 하루 1회 도는 data_audit이었다.
    """
    return send_alert_once(
        'regime_refresh_failed',
        f"<b>국면 갱신 실패</b>\n\n"
        f"{now.strftime('%Y-%m-%d %H:%M')} — 리베로가 국면을 내지 못했습니다.\n"
        f"매매는 <b>직전 국면 값으로 계속 돕니다</b> — 멈추지 않습니다.\n"
        f"반복되면 동결된 국면으로 실전 소유권이 정해집니다.\n\n"
        f"확인: trading.yml 최근 런의 '국면 갱신' 스텝 로그\n"
        f"대조: data/sim_libero_state.json의 last_run이 오늘인가",
        now=now,
        cooldown_min=REGIME_ALERT_COOLDOWN_MIN,
        log=log,
    )


PROGRAM_SETTLE_COOLDOWN_MIN = 60


def notify_program_settled(count: int, before, after, budget, now: datetime,
                           log=print) -> bool:
    """수동 청산분 정산 완료 — **다음 실주문 크기가 이 금액으로 바뀐다.**

    쿨다운을 쓰지 않는다. 정산된 항목은 원장에서 사라지므로 다음 사이클엔
    미정산이 0건이고 이 알림도 없다 — 반복될 수 없는 사건이다.

    로그와 대시보드 배너만으로는 장이 열리는 09:00에 사람에게 닿지 않는다.
    둘 다 사람이 찾아가서 봐야 하는 경로다.
    """
    def _won(x):
        try:
            return f'{float(x):+,.0f}원'
        except (TypeError, ValueError):
            return '측정 불가'

    try:
        moved = f' ({float(after) - float(before):+,.0f}원)'
    except (TypeError, ValueError):
        moved = ''
    try:
        eff = f'{float(budget) + float(after):,.0f}원'
    except (TypeError, ValueError):
        eff = '측정 불가'

    return send_alert(
        f"<b>수동 청산 {count}건 정산 완료</b>\n\n"
        f"누적 실현손익: {_won(before)} → {_won(after)}{moved}\n"
        f"다음 주문 기준: {eff}  (= budget + 누적 실현손익)\n\n"
        f"{now.strftime('%Y-%m-%d %H:%M')} — 대시보드의 '누적 수익률이 실제와 "
        f"어긋납니다' 배너가 사라졌는지 함께 확인하세요.",
        log, title=NOTICE_TITLE)


def notify_program_settle_failed(remaining: int, reasons, now: datetime,
                                 log=print) -> bool:
    """정산하지 못한 청산분이 남았다 — 누적 수익률과 주문 크기가 계속 어긋난다.

    **쿨다운이 필수다.** 프로그램 사이클은 2분마다 돌고 실패는 매번 재현되므로
    억제가 없으면 하루 195통이 된다(그러면 알림이 없는 것과 같다).

    사유를 본문에 싣는다. '조회 실패'와 '매도 기록 없음'은 조치가 다르다 —
    앞은 KIS·토큰 쪽이고, 뒤는 대체출고·합병 등 사람이 판단할 일이다.
    """
    lines = [f"· {str(r).replace('[Program] ', '')}" for r in (reasons or [])[:5]]
    body = '\n'.join(lines) if lines else '· 사유가 로그에 남지 않았습니다'
    return send_alert_once(
        'program_settle_failed',
        f"<b>미정산 청산 {remaining}건이 닫히지 않았습니다</b>\n\n"
        f"{body}\n\n"
        f"{now.strftime('%Y-%m-%d %H:%M')} — 원장은 건드리지 않았습니다"
        f"(틀린 정산은 미정산보다 나쁩니다).\n"
        f"그동안 누적 수익률과 주문 기준 금액이 그만큼 어긋난 채 돕니다.",
        now=now,
        cooldown_min=PROGRAM_SETTLE_COOLDOWN_MIN,
        log=log,
    )


# 전량 결손이 몇 런 연속인지 세는 자리. **쿨다운 기록과 같은 파일**에 둔다.
# 이 파일만 trading·scraper 양쪽 배포 경로에 이미 실려 있어서, 새 파일을 만들면
# 동기화 목록에 또 한 자리가 생긴다 — 2026-07-30 통합에서 빠진 일곱 번째 자리가
# 정확히 그렇게 만들어졌고, 그 결과 심9-1이 8월 5일까지 db-data에 안 올라갔다.
# 키를 '_'로 시작시켜 알림 키와 섞이지 않게 한다.
OUTAGE_STREAK_KEY = '_outage_streak'


def bump_outage_streak(key: str, outage: bool, data_dir: str | None = None,
                       log=print) -> int:
    """전량 결손이 연속 몇 런째인지 돌려준다. 정상 런이면 0으로 되돌린다.

    왜 세야 하나: 2026-08-13에 KIS 연결이 **한 런 동안만** 전부 connect timeout이
    나서 per·tick_power가 30/30 결손이 됐고 알림 두 건이 나갔다. 그런데 이
    알림이 원래 잡으려던 건 "tick_power가 7~8월 내내 0"이라는 지속성 문제다.
    한 런의 blip과 몇 주짜리 고장을 같은 신호로 다루면, 잦은 쪽이 드문 쪽을
    묻어버린다 — 사람이 둔감해지는 순간 알림은 없는 것과 같다.

    카운터가 db-data 왕복에서 밀릴 수 있다(state_was_written의 ⚠️ 참고). 밀리면
    **덜 울리는 쪽으로** 틀린다. 지속 장애는 다음 런이 다시 세므로 늦어질 뿐
    사라지지 않고, 반대 방향(없는 장애를 알림)으로는 틀리지 않는다.
    """
    path = os.path.join(data_dir or DEFAULT_DATA_DIR, STATE_FILENAME)
    state = _load_state(path)
    streaks = state.get(OUTAGE_STREAK_KEY)
    if not isinstance(streaks, dict):
        streaks = {}

    current = streaks.get(key) if isinstance(streaks.get(key), int) else 0
    updated = current + 1 if outage else 0
    if updated == current:
        # 정상 런이 이어지는 동안 파일을 매번 건드리면, 그 배포가 다른 워크플로의
        # 쿨다운 기록을 런 시작 사본으로 되돌린다(lost update). 바뀔 게 없으면 쓰지 않는다.
        return updated

    streaks[key] = updated
    state[OUTAGE_STREAK_KEY] = streaks
    _save_state(path, state, log)
    return updated


def _load_state(path: str) -> dict:
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


# 이 프로세스가 쿨다운 기록을 갱신했는가. 배포 목록이 이걸 보고 정한다.
_state_written = False


def state_was_written() -> bool:
    """이 런에서 쿨다운 기록이 바뀌었는가 — 즉 db-data에 올려야 하는가.

    쿨다운은 **다음 런에** 보여야 뜻이 있는데, 매 런이 새 컨테이너다. 안 올리면
    억제가 통째로 무력화되어 program_prep_over_budget(60분 쿨다운)이 2분마다
    나간다. 반대로 안 바뀐 파일을 매번 올리면, 그 사이 스크래퍼가 기록한 쿨다운을
    런 시작 시점 사본으로 되돌린다(lost update) — 두 워크플로는 concurrency
    그룹이 달라 실제로 동시에 돈다. 그래서 '바꾼 런만' 올린다.

    ⚠️ 이 파일은 **writer가 둘이다**(trading.yml·scraper.yml 양쪽이 알림을 낸다).
    scraper.yml은 `data/*.json`을 통째로 올리므로, 스크래퍼 배포(격자당 1회)가
    직전 trading 런의 기록을 런 시작 사본으로 되돌리는 창이 남아 있다. 정확히
    고치려면 배포가 cp가 아니라 키별 병합이어야 한다. 지금은 억제 간격이
    "2분마다"에서 "최대 10분마다"로 좁혀진 상태이고, 그보다 촘촘한 억제가
    필요해지면 그때 병합으로 간다.
    """
    return _state_written


def _save_state(path: str, state: dict, log=print) -> None:
    global _state_written
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
        _state_written = True
    except Exception as e:
        log(f'[Alerts] 쿨다운 기록 실패(다음 사이클에 중복 발송될 수 있음): {e}')


# ── KIS 엔드포인트 사망 감지 ────────────────────────────────────────────────
#
# 2026-11-11 16:00에 KIS가 국내주식 종목분석 API 7종을 막았다. financial-ratio가
# 404가 되자 심3(TTM PER/PBR)과 심11(EPS 성장률)이 모든 후보를 fail-closed로
# 탈락시켰고, 그 상태로 **13일**이 지났다.
#
# 계측은 있었다 — EOD 로그가 `KIS 거부: FHKST66430300 HTTP 404×295`를 매일 찍었다.
# 없던 것은 발화다. 기존 가드(sim11_fetch_problems)는 `failed`와 EGW00201만 봤고
# 404는 둘 다에 안 들어갔다. 산출물 신선도도 못 잡는다 — 감시 목록은 비어 있어도
# 매일 갱신되므로 초록이다.
#
# 그래서 깔때기(하류)가 아니라 조회 계층(상류)에서 잰다. 분모가 깨끗하다:
# 295번 시도해서 295번 거부당한 것과 종목 세 개가 결손인 것이 섞이지 않는다.
KIS_REFUSAL_MIN_ATTEMPTS = 20    # 이보다 적게 시도한 tr_id로는 사망을 말할 수 없다
KIS_REFUSAL_RATIO = 0.5          # 시도의 절반 이상이 거부당하면 엔드포인트 쪽 문제다
KIS_REFUSAL_COOLDOWN_MIN = 360   # 하루 EOD 1회 + 장중 다수 — 6시간이면 하루 2~3건


def notify_kis_refusals(attempt_counts, reject_counts, now, log=print) -> int:
    """tr_id별로 '시도 대비 거부'를 보고 임계를 넘은 것만 알린다. 발화 건수 반환.

    tr_id마다 따로 보는 이유: 하나가 죽었는데 다른 엔드포인트의 정상 호출로
    비율이 희석되면 발화가 영영 안 온다.

    시도 기록이 없는 tr_id는 건너뛴다 — 비율을 못 내는데 지어내지 않는다.
    """
    fired = 0
    for tr_id, attempts in sorted(attempt_counts.items()):
        if attempts < KIS_REFUSAL_MIN_ATTEMPTS:
            continue
        reasons = {code: n for (tr, code), n in reject_counts.items() if tr == tr_id}
        refused = sum(reasons.values())
        if not refused or refused / attempts < KIS_REFUSAL_RATIO:
            continue
        # 사유 코드를 싣는다 — HTTP 404(경로 사망)와 EGW00123(appkey 불일치)은
        # 고치는 곳이 완전히 다르다. 값(토큰·앱키·파라미터)은 절대 싣지 않는다.
        detail = ', '.join(f'{code}×{n}' for code, n in sorted(reasons.items()))
        pct = refused / attempts * 100
        send_alert_once(
            f'kis_refused_{tr_id}',
            f"<b>KIS 조회 거부 {pct:.0f}% — {tr_id}</b>\n\n"
            f"시도 {attempts}건 중 {refused}건 거부.\n"
            f"사유: {detail}\n\n"
            f"이 tr_id를 먹는 심은 후보를 전량 탈락시킨다(fail-closed라 "
            f"잘못 사지는 않지만 <b>거래가 멈춘다</b>).\n"
            f"HTTP 404면 경로가 폐지된 것이고, EGW00123이면 appkey 불일치다.\n"
            f"자격증명 의심 전에 가짜 키로 경로 생사를 먼저 가를 것 "
            f"(404=경로 없음, 500=경로 있고 인증 실패).",
            now=now,
            cooldown_min=KIS_REFUSAL_COOLDOWN_MIN,
            log=log,
        )
        fired += 1
    return fired


# --- 대체 경로 결손 -----------------------------------------------------------
#
# 죽은 엔드포인트를 안 부르면 그 tr_id의 거부율 알림도 같이 사라진다. 그 자리를
# 비워 두면 시끄럽지만 참인 신호를 **침묵**으로 바꾸는 것이다 — 심11의 성장률은
# 여전히 전량 결손인데 아무도 모르게 된다. 2026-11-11 종목분석 차단이 13일
# 조용했던 이유가 정확히 "계측은 있고 발화가 없었다"였다.
#
# 그래서 분모를 가진 같은 꼴의 기제를 대체 경로에도 둔다: 후보 N개에 붙이려
# 했는데 **한 건도** 못 붙였으면 캐시가 비었거나 채움 파이프라인이 죽은 것이다.
# 일부 결손은 정상이라 세지 않는다(적자 종목은 PER을 일부러 비운다) — 0건만 본다.
DART_APPLY_MIN_CANDIDATES = 20     # 이보다 적은 후보로는 0건을 사망이라 할 수 없다
DART_APPLY_COOLDOWN_MIN = 360      # EOD는 하루 1~2회


def notify_dart_apply_outage(applied: int, total: int, now, log=print,
                             data_dir: str | None = None) -> bool:
    """DART 재무가 후보에 **한 건도** 안 붙었으면 알린다. 발화했으면 True.

    0과 '일부 결손'을 구분한다. 적자 종목은 PER을 일부러 비우므로 부분 결손은
    정상 동작이다. 전량 0건은 다르다 — 캐시 파일이 없거나 비었다는 뜻이고,
    그 상태에서 심11은 추세 템플릿을 통과한 종목을 전부 no_eps로 버린다.

    후보가 적을 때는 침묵한다 — 분모가 작으면 0건이 사망인지 우연인지 모른다.
    '모르면 지어내지 않는다'를 알림에도 적용한다.
    """
    if total < DART_APPLY_MIN_CANDIDATES or applied > 0:
        return False
    return send_alert_once(
        'dart_apply_zero',
        f"<b>DART 재무 적용 0건 — 후보 {total}개 전부</b>\n\n"
        f"심11의 EPS·매출 성장률과 심3의 TTM 밸류가 이 캐시에서 온다.\n"
        f"0건이면 <code>data/dart_fundamentals.json</code>이 없거나 비었다는 "
        f"뜻이고, 그 상태로 심11은 추세 템플릿을 통과한 종목을 전부 "
        f"<code>no_eps</code>로 버린다(fail-closed라 잘못 사지는 않지만 "
        f"<b>거래가 멈춘다</b>).\n\n"
        f"확인 순서: ① 캐시 파일이 db-data에 배포됐는지 ② 분기 수집 런이 "
        f"성공했는지 ③ 보충 cron이 돌았는지.\n"
        f"KIS 종목분석(FHKST66430300)은 2026-11-11에 폐지됐으므로 그쪽으로 "
        f"되돌리는 것은 복구가 아니다.",
        now=now,
        cooldown_min=DART_APPLY_COOLDOWN_MIN,
        data_dir=data_dir,
        log=log,
    )


# 쿨다운을 쓰지 않는다. 이 알림은 daily_bars.yml(하루 1회 cron)에서만 나가고,
# 그 워크플로에는 alert_dedup.json 복원·배포 배선이 없다 — `send_alert_once`를
# 쓰면 상태가 매 런 초기화돼 "억제하는 척"만 하게 된다. 하루 1건은 그대로 둔다.
def notify_delisted_stale(generated: str | None, age: int | None, count: int,
                          now, log=print) -> bool:
    """폐지 목록이 1년을 넘겼다 — 일봉 패널의 생존편향이 그만큼 낡았다는 신호.

    갱신을 자동으로 하지 않는 이유는 `src/data/delisted.py` 문서에 있다: KIND
    응답 포맷이 바뀌면 조용히 빈 목록을 쓰게 되고, 그러면 "생존편향을 고쳤다"는
    기록만 남고 실제로는 안 고친 상태가 된다. 사람이 갱신 시점을 정한다.
    """
    when = generated or '없음(한 번도 수집하지 않았다)'
    aged = f'{age}일 전' if age is not None else '측정 불가'
    return send_alert(
        f"<b>폐지 종목 목록 갱신이 필요합니다</b>\n\n"
        f"마지막 수집: {when} ({aged})\n"
        f"현재 보유: {count}종목\n\n"
        f"이 목록은 일봉 패널의 <b>생존편향</b>을 고치는 모집단입니다 — "
        f"낡으면 최근 폐지 종목이 과거 횡단면에서 빠집니다.\n\n"
        f"갱신 방법: Actions → <b>Daily Bars Panel</b> → Run workflow →\n"
        f"<code>refresh_delisted</code>를 true로 두고 실행",
        log=log,
        title=NOTICE_TITLE,
    )
