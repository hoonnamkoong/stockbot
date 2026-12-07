# -*- coding: utf-8 -*-
"""직전 미국 세션 동안 장중 루프가 한 번이라도 발화했는지 확인한다.

    python scripts/check_us_loop_fired.py

2026-08-27~28: us_trading.yml의 `*/5 13-21` cron이 발화를 멈췄다(하루 18회 →
1회 → 0회). 남은 런마저 폐장 뒤라 `[US-Loop] 미국장 시간이 아님 — 종료`로 끝났고,
목·금 세션 거래가 0건이었다. 워크플로는 내내 초록이었다 — **실패가 아니라
미발화**라 Actions에 남는 흔적이 없다.

**감시 대상과 다른 발화 경로에 있어야 한다.** 2026-08-27에 붙인 EOD 미발화
감지기는 장중 루프 안에 있었는데, 미발화가 그 루프 자신에게 일어나자 감지기도
같이 안 돌았다. 그래서 이건 하루 1회짜리 EOD 배치(us_eod_watchlist.yml)에
얹는다 — 태스커와도, trading.yml과도 무관한 경로다.
"""
import datetime as dt
import json
import os
import sys
from urllib import error, request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src import alerts  # noqa: E402
from src.session_gate import US_CLOSE_HHMM, US_OPEN_HHMM  # noqa: E402

_NY = ZoneInfo('America/New_York')
_WORKFLOW = 'us_trading.yml'


def _at(et_day: dt.datetime, hhmm: tuple[int, int]) -> dt.datetime:
    """그 ET 날짜의 hhmm을 UTC로. ET로 먼저 찍어야 서머타임이 따라온다."""
    return et_day.replace(hour=hhmm[0], minute=hhmm[1], second=0,
                          microsecond=0).astimezone(dt.timezone.utc)


def session_window_utc(now_utc: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """**직전에 끝난** 미국 정규장 구간을 UTC로 돌려준다.

    2026-12-07까지 이 함수는 'now_utc가 속한 ET 날짜'를 그대로 썼다. 근거는
    「이 배치는 22:00 UTC에 돈다」는 전제였는데 **그 전제가 깨져 있었다.**
    정시 발화는 태스커 체인(`dispatch_us_eod_watchlist.py`)이고, 백업
    네이티브 cron(`0 22 * * 1-5`)은 실측 **+4.1~23.4시간**(최근 18건 중앙값
    +6.0h) 늦게 배달된다. 늦은 런이 05~11시 UTC에 떨어지면 그 ET 날짜의 세션이
    **아직 열리지도 않았고**, 창이 통째로 미래라 발화가 당연히 0건이다 — 그걸
    미발화로 읽고 알림을 보냈다. 런 142건 중 4건이 그렇게 거짓이었다:

        2026-12-04T10:57Z (schedule) → '12-04 세션 0건'. 그날 실제 190건
        2026-12-01T10:28Z (schedule) → '12-01 세션 0건'. 그날 실제 190건
        2026-11-24T05:46Z · 2026-08-28T06:00Z

    **늦은 런을 그냥 건너뛰면 안 된다.** 태스커가 죽으면 정시 dispatch가 같이
    죽고 — us_trading도 같은 dispatch로 도니까 **루프와 감지기가 동시에
    멈춘다** — 늦은 cron 런만 남는다. 즉 그 런이 진짜 장애를 알릴 **유일한
    경로**다. 그래서 침묵시키는 대신 **판정 대상을 옮긴다**: 창이 아직 안
    끝났으면 끝난 세션이 나올 때까지 한 칸씩 물러선다.

    배치 본체는 이미 이렇게 돈다(`us_calendar.watchlist_target_date`가 '아직
    안 끝난 가장 가까운 세션'을 찍는다). 늦게 도는 것에 안 맞춰져 있던 것은
    나중에 얹은 이 감지기뿐이었다.

    주말은 건너뛴다. 미국 공휴일은 안 본다 — 세는 것이 **거래**가 아니라
    **런**이고, dispatch는 휴장일에도 들어와 루프가 '미국장 시간이 아님'으로
    끝나므로 런 수가 0이 아니다(2026-11-26 추수감사절 97건).
    """
    day = now_utc.astimezone(_NY)
    # 최대 3칸(월요일 개장 전 → 직전 금요일)이면 멈춘다.
    while day.weekday() >= 5 or _at(day, US_CLOSE_HHMM) > now_utc:
        day -= dt.timedelta(days=1)
    return _at(day, US_OPEN_HHMM), _at(day, US_CLOSE_HHMM)


def count_in_window(created_ats: list[str], start: dt.datetime, end: dt.datetime) -> int:
    n = 0
    for raw in created_ats:
        ts = dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if start <= ts < end:
            n += 1
    return n


def list_runs() -> list[str]:
    """최근 런 100건의 생성 시각. '0건인가'만 보면 되므로 한 페이지면 충분하다."""
    token = os.environ.get('GH_PAT') or os.environ.get('GITHUB_TOKEN')
    repo = os.environ.get('GITHUB_REPOSITORY') or 'hoonnamkoong/stockbot'
    url = (f'https://api.github.com/repos/{repo}/actions/workflows/'
           f'{_WORKFLOW}/runs?per_page=100')
    req = request.Request(url, headers={
        'Authorization': f'token {token}',
        'Accept': 'application/vnd.github.v3+json'})
    with request.urlopen(req, timeout=20) as res:
        data = json.loads(res.read().decode())
    return [r['created_at'] for r in data.get('workflow_runs', [])]


def check(now_utc: dt.datetime | None = None, list_runs=list_runs,
          send=None, log=print) -> int:
    """직전 세션의 발화 수. 조회 실패는 -1(알림 없음)."""
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)
    send = send or (lambda text: alerts.send_alert(text, log=log))
    start, end = session_window_utc(now_utc)
    try:
        created = list_runs()
    except (error.URLError, OSError, ValueError, KeyError) as e:
        # 조회 실패를 0건으로 뭉뚱그리면 감지기가 늑대소년이 되고, 진짜 미발화
        # 알림까지 무시된다.
        log(f'[US-Fired] 런 목록 조회 실패 — 판정 생략: {e}')
        return -1

    n = count_in_window(created, start, end)
    window = f"{start.strftime('%H:%M')}~{end.strftime('%H:%M')} UTC"
    log(f'[US-Fired] {start:%Y-%m-%d} 세션({window}) 발화 {n}건')
    if n == 0:
        send(
            '<b>US 장중 루프가 한 번도 안 돌았습니다</b>\n\n'
            f"{start:%Y-%m-%d} 미국 세션({window}) 동안 <code>{_WORKFLOW}</code> "
            '런이 0건입니다.\n'
            '미국 심은 그 세션에 매매도 손절도 하지 않았습니다.\n\n'
            '확인 순서: ① 태스커가 09:00~06:00 KST 트리거를 보내고 있나 '
            '② trading.yml 라우팅 스텝의 us 판정 ③ us_trading.yml 백업 cron.')
    return n


if __name__ == '__main__':
    check()
