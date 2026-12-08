"""개장 전 야간 버즈 집계.

**이 모듈이 존재하는 이유**: `_get_discussion_stats`는 `today_iso`로 끊어
**당일 00:00 이후** 글만 센다. 그 계약은 장중 루프와 `buzz_baseline`이 공유하므로
고치지 않는다. 대신 개장 전에는 **마지막 장 마감(전 거래일 15:30) 이후** 창이
필요하다 — 지금 전일 15:30~자정 글은 매일 버려지고 있다.

왜 이 창이 중요한가(2026-12-07 실측): 심1이 종목을 처음 보는 시각이 중앙 09:52이고
그때 이미 등락률 중앙 +4.7%, 도착 전 찍은 고점이 중앙 +8.0%다. 루프는 09:03에
도는데 종목-날짜의 85%가 장중에 새로 편입된다 — 선별 두 축(`quantTop` 누적 거래량,
`posts` 당일 누적)이 **둘 다 당일 누적**이라 장 초반엔 분모가 비어 있기 때문이다.
"""
import os
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data import night_buzz


def _post(nid, written, writer='w1', likes=0):
    """프로덕션 `naver_api.discussion_page`가 실제로 주는 모양.

    픽스처가 모듈이 읽지도 않는 키를 넣거나 읽는 키를 손으로 채우면, 죽은
    게이트가 초록으로 남는다 — 이 심(sim1)에서 이미 그렇게 당했다.
    """
    return {'nid': str(nid), 'title': f't{nid}', 'likes': likes,
            'writer': writer, 'written_at': written}


class _Pages:
    """커서 페이지를 흉내낸다. `discussion_page`와 같은 반환 계약."""

    def __init__(self, pages):
        self.pages = pages          # [(posts, next_offset) | None, ...]
        self.calls = []

    def __call__(self, code, offset=None, *, session=None, reasons=None):
        self.calls.append(offset)
        i = len(self.calls) - 1
        if i >= len(self.pages):
            return [], None
        page = self.pages[i]
        if page is None:
            if reasons is not None:
                reasons['timeout'] = reasons.get('timeout', 0) + 1
            return None
        return page


SINCE = '2026-12-05T15:30:00'


def test_창_이후_글만_센다():
    pages = [([_post(1, '2026-12-08T08:10:00'),
               _post(2, '2026-12-05T16:00:00'),
               _post(3, '2026-12-05T15:29:59')], 'c1')]
    r = night_buzz.night_posts('005930', SINCE, fetch=_Pages(pages))
    assert r['posts'] == 2, f"창 경계가 틀렸다: {r}"
    assert r['saturated'] is False
    assert r['failed'] is False


def test_창보다_오래된_글에_닿으면_즉시_멈춘다():
    """최신순이므로 오래된 글이 나오면 그 뒤는 전부 더 오래됐다."""
    src = _Pages([([_post(1, '2026-12-08T08:10:00'),
                    _post(2, '2026-12-04T10:00:00')], 'c1'),
                  ([_post(3, '2026-12-08T08:11:00')], 'c2')])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['posts'] == 1
    assert len(src.calls) == 1, f'멈추지 않고 {len(src.calls)}페이지를 더 긁었다'


def test_커서를_따라_여러_페이지를_간다():
    src = _Pages([([_post(1, '2026-12-08T08:10:00')], 'c1'),
                  ([_post(2, '2026-12-08T08:09:00')], 'c2'),
                  ([_post(3, '2026-12-05T15:00:00')], 'c3')])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['posts'] == 2
    assert src.calls == [None, 'c1', 'c2'], f'커서 전달이 틀렸다: {src.calls}'


def test_조회_실패는_글_0건으로_접지_않는다():
    """실패를 '글 없음'으로 읽으면 장애가 '관심 없음'으로 기록된다."""
    src = _Pages([([_post(1, '2026-12-08T08:10:00')], 'c1'), None])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['failed'] is True, '실패가 표시되지 않았다'
    assert r['failed_pages'] == 1
    assert r['posts'] == 1, '실패 전에 센 글은 버리지 않는다'
    assert r['failure_reasons'] == {'timeout': 1}


def test_첫_페이지_실패는_측정_불가다():
    src = _Pages([None])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['failed'] is True
    assert r['posts'] == 0
    assert r['unique_posters'] == 0


def test_페이지_상한에_닿으면_포화를_표시한다():
    """상한에 닿은 값은 **하한**이다. 그걸 실값처럼 쓰면 비율이 1.00에 고정됐던
    `buzz_ratio` 사고를 반복한다."""
    pages = [([_post(i, '2026-12-08T08:10:00')], f'c{i}') for i in range(20)]
    r = night_buzz.night_posts('005930', SINCE, fetch=_Pages(pages), max_pages=3)
    assert r['saturated'] is True, '상한 도달이 표시되지 않았다'
    assert r['pages'] == 3


def test_오래된_글에_닿아_끝나면_포화가_아니다():
    src = _Pages([([_post(1, '2026-12-08T08:10:00'),
                    _post(2, '2026-12-01T10:00:00')], 'c1')])
    r = night_buzz.night_posts('005930', SINCE, fetch=src, max_pages=3)
    assert r['saturated'] is False


def test_다음_커서가_없으면_멈춘다():
    src = _Pages([([_post(1, '2026-12-08T08:10:00')], None),
                  ([_post(2, '2026-12-08T08:09:00')], 'c2')])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['posts'] == 1
    assert len(src.calls) == 1


def test_중복_nid를_두_번_세지_않는다():
    src = _Pages([([_post(1, '2026-12-08T08:10:00')], 'c1'),
                  ([_post(1, '2026-12-08T08:10:00'),
                    _post(2, '2026-12-08T08:09:00')], None)])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['posts'] == 2


def test_고유_작성자와_인당_글수():
    """한 사람의 도배와 다수의 관심을 가른다(심1의 `spam` 게이트와 같은 축)."""
    src = _Pages([([_post(1, '2026-12-08T08:10:00', writer='a'),
                    _post(2, '2026-12-08T08:09:00', writer='a'),
                    _post(3, '2026-12-08T08:08:00', writer='b')], None)])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert (r['posts'], r['unique_posters']) == (3, 2)
    assert r['posts_per_poster'] == pytest.approx(1.5)


def test_글이_없으면_인당_글수는_None이다():
    """0으로 채우면 '글이 없다'와 '한 사람이 0글'이 같은 값이 된다."""
    src = _Pages([([], None)])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['posts'] == 0
    assert r['posts_per_poster'] is None


def test_첫글_마지막글_시각을_남긴다():
    src = _Pages([([_post(1, '2026-12-08T08:10:00'),
                    _post(2, '2026-12-05T20:00:00')], None)])
    r = night_buzz.night_posts('005930', SINCE, fetch=src)
    assert r['last_post_ts'] == '2026-12-08T08:10:00'
    assert r['first_post_ts'] == '2026-12-05T20:00:00'


# ── 창 시작 시각 ──
#
# 창은 **마지막 장 마감**부터다. 주말을 끼면 금요일 15:30부터이고 그게 의도다 —
# 장이 닫힌 내내 쌓인 관심이 전부 들어와야 한다.

def test_평일은_전일_1530부터():
    cal = {'20261207': True, '20261208': True}
    assert night_buzz.window_start(date(2026, 12, 8), cal) == '2026-12-07T15:30:00'


def test_월요일은_금요일_1530부터():
    cal = {'20261204': True, '20261207': True}   # 12-05 토, 12-06 일
    assert night_buzz.window_start(date(2026, 12, 7), cal) == '2026-12-04T15:30:00'


def test_달력이_휴장이라고_한_날은_건너뛴다():
    cal = {'20261207': False, '20261204': True}
    assert night_buzz.window_start(date(2026, 12, 8), cal) == '2026-12-04T15:30:00'


def test_달력이_없으면_주말만_건너뛴다():
    """판정 불가를 휴장으로 읽으면 창이 과거로 무한히 늘어난다. 평일은 개장으로
    본다 — 틀려도 창이 **길어지는** 쪽이고, 순위는 같은 날 횡단면이라 모든 종목에
    같은 창이 적용돼 편향이 상쇄된다."""
    assert night_buzz.window_start(date(2026, 12, 8), {}) == '2026-12-07T15:30:00'
    assert night_buzz.window_start(date(2026, 12, 7), None) == '2026-12-04T15:30:00'


def test_창이_과거로_무한히_가지_않는다():
    cal = {f'2026120{d}': False for d in range(1, 9)}
    s = night_buzz.window_start(date(2026, 12, 8), cal)
    assert s is not None and s >= '2026-11-2', f'창이 너무 멀리 갔다: {s}'


def test_상한은_장중_수집_상한보다_크다():
    """야간 창만으로 장중 상한 800을 넘는다(2026-12-08 실측: 삼성전자 1,055글).

    포화된 종목은 값이 하한이 되어 **횡단면 순위가 깨진다**. 이 산출물의 목적이
    순위이므로, 상한은 장중(8페이지=800글)보다 넉넉해야 한다.
    """
    from src.pipeline.workers import data_fetcher
    from src.data import naver_api as na
    daytime_cap = data_fetcher.DISCUSSION_MAX_PAGES * na._PAGE_SIZE
    assert night_buzz.MAX_PAGES * na._PAGE_SIZE > daytime_cap * 2, (
        f'야간 상한 {night_buzz.MAX_PAGES}페이지가 장중 상한 {daytime_cap}글의 '
        '2배를 넘지 않는다 — 08:50 기준 대형주가 포화된다')


# 지난 월요일 창(금 2026-12-04 15:30 → 월 2026-12-07 08:50, 65.3시간)을 **직접 센**
# 값이다. 추정이 아니다 — 그 구간 글이 게시판에 남아 있어 그대로 셌다.
# 처음 상한을 25로 뒀을 때 나는 **평일 야간(18.5시간)만 보고 정했다.** 월요일 창은
# 그 3.5배인데 계산에 넣지 않았다.
MONDAY_WINDOW_MAX_POSTS = 4458      # SK하이닉스. 삼성전자 3,920


def test_상한이_월요일_창을_담는다():
    """가장 긴 창은 **월요일**이다 — 금 15:30 → 월 08:50.

    `test_상한은_장중_수집_상한보다_크다`는 `MAX_PAGES > 16`만 요구해서 월요일을
    막지 못한다. 실측으로는 **45페이지**가 필요하므로 그 테스트만 믿으면 25에서도
    초록이 되고 월요일에 대형주가 조용히 포화한다. 포화는 로그에 뜨지만 그때는
    이미 그날의 순위가 깨져 있다.
    """
    from src.data import naver_api as na
    need = MONDAY_WINDOW_MAX_POSTS / na._PAGE_SIZE
    assert night_buzz.MAX_PAGES >= need, (
        f'야간 상한 {night_buzz.MAX_PAGES}페이지 < 월요일 창 실측 {need:.0f}페이지'
        f'({MONDAY_WINDOW_MAX_POSTS}글) — 대형주가 포화해 횡단면 순위가 깨진다')


def test_상한을_올려도_비용은_글_양이_정한다():
    """상한을 올리는 것이 안전한 이유를 수치로 고정한다.

    전수 1,553종목 실측(2026-12-08): 총 1,640페이지 · 59초 · **1,528종목이 1페이지**.
    상한은 깊게 파는 소수 종목에만 걸리므로, 올려도 전체 비용이 거의 안 변한다.
    이 단언이 깨지는 상황(상한이 터무니없이 큼)은 비용 가정이 바뀐 것이므로
    다시 재야 한다.
    """
    from src.data import naver_api as na
    # 모집단 전부가 상한까지 파는 최악은 현실이 아니지만, 상한 자체가 비현실적으로
    # 크면 그 최악의 추정이 의미를 잃는다. 관측 최대의 3배 안에 둔다.
    assert night_buzz.MAX_PAGES * na._PAGE_SIZE <= MONDAY_WINDOW_MAX_POSTS * 3, (
        f'상한 {night_buzz.MAX_PAGES}페이지가 월요일 창 실측의 3배를 넘는다 — '
        '근거 없이 크면 비용 추정을 못 한다')
