# -*- coding: utf-8 -*-
"""개장 전 야간 버즈 집계 — **마지막 장 마감 이후** 종목토론 글 수.

`data_fetcher._get_discussion_stats`와 **일부러 분리했다.** 그쪽은 `today_iso`로
끊어 당일 00:00 이후만 세고, 그 계약을 장중 루프와 `buzz_baseline`이 공유한다.
거기를 고치면 기준선의 의미가 조용히 바뀐다(그 분모로 `BUZZ_RATIO_MIN=2.2`가
정해져 있다).

**왜 야간 창이 필요한가** (2026-12-07 실측, `sim1_diag` 59거래일):
심1이 종목을 처음 보는 시각이 중앙 **09:52**다. 루프는 09:03에 도는데 종목-날짜의
**85%가 장중에 새로 편입**된다(중앙 09:54). 도착할 때 그 종목은 이미 등락률 중앙
**+4.7%**이고 **도착 전 찍은 고점이 중앙 +8.0%** — 전고점 대비 약 −3%p에 도착한다.
원인은 선별하는 두 축이 **모두 당일 누적**이라는 것이다: 후보 원천
`naver_api.stock_list('quantTop')`은 당일 누적 거래량이고, 1차 필터의 `posts`도
당일 누적이다. 09:03에는 둘 다 분모가 비어 있다.

그런데 **전일 15:30~자정 글은 지금 매일 버려진다.** 자정~09:00은 이미 세고 있지만
유니버스가 거래량에서 출발하므로 개장 전에는 쓸 자리가 없다. 이 모듈이 그 창을 센다.

**수집만 한다.** 산출물을 `adopted_registry`에 쓰지 않으므로 유니버스도 실전 후보
집합도 바뀌지 않는다 — 돈 경로가 아니다.
"""
from datetime import date, timedelta

from src.data import naver_api

# 종목토론 커서 페이지 상한. 한 종목이 야간에 이 이상 쌓이면 그 값은 **하한**이다.
# 상한에 닿으면 `saturated`로 표시하고 값을 지어내지 않는다.
#
# 포화되면 그 종목의 값이 하한이 되어 **횡단면 순위가 깨진다** — 이 산출물의 목적이
# 순위이므로 치명적이다. 그래서 상한은 **가장 긴 창**을 담아야 한다.
#
# 가장 긴 창은 월요일이다: 금 15:30 → 월 08:50 = **65.3시간**(평일 야간 18.5시간의
# 3.5배). 2026-12-08에 처음 25로 뒀을 때는 평일 야간만 보고 정했다 — 월요일을
# 계산에 넣지 않았다.
#
# 25 → 80의 근거는 **추정이 아니라 직접 측정**이다. 지난 월요일 창(금 2026-12-04
# 15:30 → 월 2026-12-07 08:50)의 글이 게시판에 남아 있어 그 구간을 그대로 셌다:
#
#     SK하이닉스   4,458글 →  45페이지   ← 관측된 최대
#     삼성전자     3,920글 →  40페이지
#     코오롱티슈진    203글 →   2페이지   (그 주말엔 안 뜨거웠다)
#     펩트론          29글 →   1페이지
#
# 즉 25로는 대형주가 **확실히** 포화한다. 80은 관측 최대의 약 1.8배이고, 이 여유는
# 측정에서 나온 값이 아니라 판단이다 — 주말에 큰 뉴스가 터지면 더 높을 수 있다.
#
# 올려도 비용이 거의 늘지 않는다. 상한은 **실제 글 양**을 바꾸지 않고, 전수 1,553종목
# 실측에서 **1,528종목이 딱 1페이지**였다(총 1,640페이지·59초·페이지당 실효 0.29s).
# 깊게 파는 건 대형주 2~3개뿐이라 +45페이지 × 0.29s는 무시할 수준이다.
#
# (주의: 위 측정의 '총페이지'는 80~84였지만 그중 40쯤은 **창에 닿기까지** 쓴 것이다.
#  프로덕션은 08:50에 돌아 창이 게시판 맨 위에 있으므로 그 비용을 내지 않는다.)
MAX_PAGES = 80

# 정규장 마감. 시간외단일가(~18:00)는 창 **안**이다 — 그 시간 글도 야간 관심이다.
CLOSE_HHMM = '15:30:00'

# 창이 과거로 무한히 가는 것을 막는다(달력이 전부 휴장이라고 답하는 사고).
MAX_LOOKBACK_DAYS = 10


def window_start(today: date, calendar: dict | None) -> str:
    """창 시작 = **마지막 개장일의 15:30**. ISO 'YYYY-MM-DDTHH:MM:SS'.

    주말을 끼면 금요일 15:30부터이고 그게 의도다 — 장이 닫힌 내내 쌓인 관심이
    전부 들어와야 한다.

    달력이 `None`/누락(판정 불가)인 날은 **평일이면 개장으로 본다.** 판정 불가를
    휴장으로 읽으면 창이 과거로 늘어진다. 틀려도 창이 **길어지는** 쪽이고, 순위는
    같은 날 횡단면이라 모든 종목에 같은 창이 적용돼 편향이 상쇄된다.
    (`market_calendar`는 BASS_DT=오늘로 조회해 오늘 이후를 담으므로 과거 날짜는
    비어 있는 것이 정상이다 — 그래서 과거 판정을 달력에 의존하지 않는다.)
    """
    cal = calendar or {}
    for back in range(1, MAX_LOOKBACK_DAYS + 1):
        d = today - timedelta(days=back)
        if d.weekday() >= 5:            # 토·일
            continue
        if cal.get(d.strftime('%Y%m%d')) is False:
            continue
        return f'{d.isoformat()}T{CLOSE_HHMM}'
    # 전부 휴장으로 답한 경우에도 창을 비우지 않는다 — 가장 먼 평일을 쓴다.
    d = today - timedelta(days=MAX_LOOKBACK_DAYS)
    return f'{d.isoformat()}T{CLOSE_HHMM}'


def night_posts(code: str, since: str, *, fetch=None, session=None,
                max_pages: int = MAX_PAGES) -> dict:
    """`since` 이후 작성된 글을 센다. 최신순 커서를 따라가다 더 오래된 글에 닿으면 멈춘다.

    커서라서 다음 페이지를 알려면 앞 페이지 응답이 있어야 한다 — **한 종목 안에서는
    병렬이 불가능**하다. 종목 **사이**에는 독립이므로 호출부가 병렬화한다.

    반환 키:
      posts · unique_posters · posts_per_poster(글 0이면 None) ·
      first_post_ts · last_post_ts · saturated · failed · pages ·
      failed_pages · failure_reasons

    실패를 '글 0건'으로 접지 않는다. 그렇게 하면 장애가 '관심 없음'으로 기록되고,
    하류가 그 0을 실값으로 읽는다.
    """
    page_fn = fetch or naver_api.discussion_page
    seen: set[str] = set()
    writers: set[str] = set()
    stamps: list[str] = []
    pages = failed_pages = 0
    reasons: dict[str, int] = {}
    offset = None
    reached_older = False

    while pages < max_pages:
        got = page_fn(code, offset, session=session, reasons=reasons)
        pages += 1
        if got is None:
            failed_pages += 1
            break                      # 다음 커서를 모르므로 여기서 끝이다
        posts, offset = got
        for p in posts or []:
            written = str(p.get('written_at') or '')
            if not written:
                continue
            if written < since:
                reached_older = True
                break
            nid = str(p.get('nid') or '')
            if not nid or nid in seen:
                continue
            seen.add(nid)
            stamps.append(written)
            w = str(p.get('writer') or '')
            if w:
                writers.add(w)
        if reached_older or not posts or not offset:
            break

    n = len(seen)
    return {
        'posts': n,
        'unique_posters': len(writers),
        'posts_per_poster': (n / len(writers)) if writers else None,
        'first_post_ts': min(stamps) if stamps else None,
        'last_post_ts': max(stamps) if stamps else None,
        # 상한까지 긁고도 창 밖 글에 못 닿았으면 `posts`는 하한이다.
        'saturated': pages >= max_pages and not reached_older and failed_pages == 0,
        'failed': failed_pages > 0,
        'pages': pages,
        'failed_pages': failed_pages,
        'failure_reasons': reasons,
    }
