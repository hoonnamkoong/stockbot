# -*- coding: utf-8 -*-
"""미국 장중 루프 미발화 감지기.

2026-08-27~28에 us_trading.yml cron이 발화를 멈춰 목·금 세션 거래가 0건이었는데
이틀을 아무도 몰랐다. 실패가 아니라 미발화라 Actions에 빨간 X가 없었다.

**왜 us_eod_watchlist.yml에 붙는가.** 08-27에 붙였던 EOD 미발화 감지기는 장중
루프 **안에** 있었다 — 미발화가 그 루프 자신에게 일어나면 감지기도 같이 안 돈다.
감지기는 감시 대상과 다른 발화 경로에 있어야 한다. 이 배치는 하루 1회 cron이고
태스커·trading.yml과 무관하다.
"""
import datetime as dt

from scripts import check_us_loop_fired as c


def _utc(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc)


def test_세션창은_서머타임을_따라간다():
    # EDT(2026-08-28): 09:30~16:00 ET = 13:30~20:00 UTC
    start, end = c.session_window_utc(_utc(2026, 8, 28, 22, 0))
    assert (start.hour, start.minute) == (13, 30)
    assert (end.hour, end.minute) == (20, 0)
    # EST(2026-01-15): 14:30~21:00 UTC
    start, end = c.session_window_utc(_utc(2026, 1, 15, 22, 0))
    assert (start.hour, start.minute) == (14, 30)
    assert (end.hour, end.minute) == (21, 0)


def test_세션_밖_런은_세지_않는다():
    """08-28 실제 상황: 유일한 런이 22:44 UTC(폐장 뒤)였다."""
    runs = ['2026-08-28T22:44:47Z']
    assert c.count_in_window(runs, *c.session_window_utc(_utc(2026, 8, 28, 22, 0))) == 0


def test_세션_안_런은_센다():
    runs = ['2026-08-28T13:35:00Z', '2026-08-28T19:59:59Z', '2026-08-28T22:44:47Z']
    assert c.count_in_window(runs, *c.session_window_utc(_utc(2026, 8, 28, 22, 0))) == 2


def test_0건이면_알림이_나간다():
    sent = []
    n = c.check(now_utc=_utc(2026, 8, 28, 22, 0),
                list_runs=lambda: ['2026-08-28T22:44:47Z'],
                send=lambda text: sent.append(text), log=lambda *_: None)
    assert n == 0
    assert len(sent) == 1
    assert 'us_trading' in sent[0]


def test_런이_있으면_조용하다():
    sent = []
    n = c.check(now_utc=_utc(2026, 8, 28, 22, 0),
                list_runs=lambda: ['2026-08-28T15:00:00Z'],
                send=lambda text: sent.append(text), log=lambda *_: None)
    assert n == 1
    assert sent == []


def test_조회_실패는_알림으로_때우지_않는다():
    """조회가 죽었는데 '0건'이라고 부르면 감지기가 늑대소년이 된다."""
    sent = []

    def boom():
        raise OSError('api down')

    n = c.check(now_utc=_utc(2026, 8, 28, 22, 0), list_runs=boom,
                send=lambda text: sent.append(text), log=lambda *_: None)
    assert n == -1
    assert sent == []


# ── 2026-12-07: '오늘 ET 세션' → '직전에 끝난 세션' ──
#
# 늦게 배달된 백업 cron이 세션이 열리기도 전에 돌아 거짓 알림을 보냈다. 런 142건
# 중 4건(11-24 · 12-01 · 12-04 · 08-28) — 아래는 그 실제 시각을 그대로 쓴다.

def test_세션이_열리기도_전인_런은_직전_세션을_본다():
    """2026-12-04T10:57Z 실측 런. 그 시각 12-04 세션은 3.5시간 뒤에 시작한다.

    고치기 전에는 미래 창(14:30~21:00 UTC)을 재서 0건을 보고 알림을 보냈다.
    그날 실제 발화는 190건이었다.
    """
    start, end = c.session_window_utc(_utc(2026, 12, 4, 10, 57))
    assert start.strftime('%Y-%m-%d') == '2026-12-03', (
        f'판정 세션이 {start:%Y-%m-%d}다 — 아직 안 끝난 세션을 재면 발화가 '
        '당연히 0건이고, 그걸 미발화로 읽어 거짓 알림이 나간다')
    assert end <= _utc(2026, 12, 4, 10, 57), '판정 창이 미래에 걸쳐 있다'


def test_장중에_떨어진_런도_끝난_세션만_센다():
    """2026-12-02T17:17Z 실측 런 — 그 시각은 세션 한복판이다.

    부분 집계는 '아직 덜 돈 것'과 '안 돈 것'을 구분하지 못한다.
    """
    start, end = c.session_window_utc(_utc(2026, 12, 2, 17, 17))
    assert start.strftime('%Y-%m-%d') == '2026-12-01'
    assert end <= _utc(2026, 12, 2, 17, 17)


def test_월요일_개장_전이면_직전_금요일을_본다():
    """주말을 건너뛴다 — 안 그러면 토·일 세션(존재하지 않음)을 0건으로 읽는다."""
    start, _ = c.session_window_utc(_utc(2026, 12, 7, 6, 48))
    assert start.strftime('%Y-%m-%d %a') == '2026-12-04 Fri'


def test_정시_22시_런의_판정은_안_바뀐다():
    """회귀 가드. 정시 경로(태스커 dispatch)가 주 발화이고 그 동작은 그대로다."""
    start, _ = c.session_window_utc(_utc(2026, 12, 4, 22, 0))
    assert start.strftime('%Y-%m-%d') == '2026-12-04'


def test_늦은_런이_진짜_미발화를_여전히_잡는다():
    """침묵시키는 대신 대상을 옮긴 이유가 이것이다.

    태스커가 죽으면 정시 dispatch가 같이 죽고, us_trading도 같은 dispatch로
    도니 **루프와 감지기가 동시에** 멈춘다. 늦은 cron 런이 진짜 장애를 알릴
    유일한 경로다 — 그 런을 건너뛰게 만들면 가장 필요할 때 감지기가 없다.

    2026-11-16~19 실제 장애: 세션당 발화 0~1건이었다.
    """
    sent = []
    n = c.check(now_utc=_utc(2026, 11, 17, 5, 46),
                list_runs=lambda: ['2026-11-13T18:00:00Z'],  # 11-16 세션엔 0건
                send=lambda text: sent.append(text), log=lambda *_: None)
    assert n == 0
    assert len(sent) == 1, '늦은 런이 진짜 미발화를 못 잡으면 고치면서 감지기를 죽인 것이다'
