"""게시글 수가 **수집 상한에 닿으면** 비율을 지어내지 않는다.

2026-12-07 측정. 심1의 `buzz_ratio` 분포에서 `posts = 800`인 229행은
`avg_posts`도 **정확히 800**이라 비율이 **1.00에 고정**돼 있었다(그 군의
최댓값도 1.00). 비포화군은 p50 0.83인데 포화군만 1.00에 몰려 있는 것이
서명이다.

원인은 문턱이 아니라 **절단**이다. 800은 `DISCUSSION_MAX_PAGES = 8` ×
100글/페이지 = 수집 상한이고(`src/core/config.py`의 `SATURATION_POSTS`는
선언만 있고 **활성 코드에서 아무도 읽지 않는다** — 800의 출처가 아니다),
상한에 닿은 종목의 **진짜 글 수는 수집을 멈췄으니 어디에도 없다.**
그래서 분자도 분모도 800으로 깎이고 비율이 1이 된다.

"상한 없는 원시 건수로 비율을 계산한다"는 원안은 그래서 구현 불가다.
대신 **측정 불가로 격리한다** — 프로젝트 규칙("조회 실패를 0이나 지어낸
값으로 채우지 않는다. 금융 수치는 '측정 불가'를 명시한다")이 정하는 쪽이다.
지금은 1.00이라는 **지어낸 비율**로 판정하고 있었다.

두 지점을 함께 막아야 한다. 하나만 막으면 다른 쪽으로 샌다:
  record()  포화한 날을 '평상시'에 적으면 분모가 부풀어 **다른 날**의 비율이
            과소평가된다
  심1       오늘이 포화면 분자가 절단된 값이라 비율은 **하한**이다
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data import buzz_baseline as bb


# ── 상한의 소유권 ────────────────────────────────────────────────────

def test_상한이_수집_상한과_일치한다():
    """한쪽만 바뀌면 포화 판정이 조용히 틀린다.

    상한을 올리면(`DISCUSSION_MAX_PAGES`) 이 상수도 따라와야 한다. 안 따라오면
    실제로는 안 포화인 종목을 포화로 보거나, 포화인데 1.00을 그대로 믿는다.
    """
    from src.data import naver_api
    from src.pipeline.workers import data_fetcher
    assert bb.SATURATION_POSTS == data_fetcher.DISCUSSION_MAX_PAGES * naver_api._PAGE_SIZE


# ── record(): 포화한 날은 '평상시'가 아니다 ──────────────────────────

def test_포화한_날은_기준선에_안_들어간다(tmp_path):
    d = str(tmp_path)
    bb.record([{'code': '005930', 'recent_posts_count': bb.SATURATION_POSTS}],
              '2026-12-01', d)
    assert bb.load(d)['codes'].get('005930') in (None, {}), (
        '절단된 값이 평상시로 쌓인다 — 분모가 부풀어 다른 날의 비율이 '
        '과소평가된다')


def test_상한_미만은_정상적으로_쌓인다(tmp_path):
    d = str(tmp_path)
    bb.record([{'code': '005930', 'recent_posts_count': bb.SATURATION_POSTS - 1}],
              '2026-12-01', d)
    assert bb.load(d)['codes']['005930']['2026-12-01'] == bb.SATURATION_POSTS - 1


def test_포화가_기존_기록을_지우지는_않는다(tmp_path):
    """오늘 포화라고 **어제까지 쌓은 평상시**를 버리면 표본이 더 얇아진다."""
    d = str(tmp_path)
    bb.record([{'code': '005930', 'recent_posts_count': 120}], '2026-12-01', d)
    bb.record([{'code': '005930', 'recent_posts_count': bb.SATURATION_POSTS}],
              '2026-12-02', d)
    kept = bb.load(d)['codes']['005930']
    assert kept == {'2026-12-01': 120.0}, kept


# ── 심1: 오늘이 포화면 비율은 하한이다 ───────────────────────────────

def _skip(posts, buzz_ratio):
    """심1 게이트 체인에서 버즈 자리까지만 통과시킨 뒤의 판정."""
    from src.strategy.simulators import sim1_psych as s1
    return s1._skip_reason(
        stock={'code': '005930', 'tick_power': 999.0},
        view={'cooldown_codes': {}}, code='005930',
        price=70000, amount=10 ** 12, change_rate=0.5, adx=99.0,
        buzz_ratio=buzz_ratio,
        f={'posts': posts, 'posters': posts, 'posts_per_poster': 1.0},
        portfolio={}, sold=set(), held=0)


def test_포화인데_문턱_미달이면_모른다고_말한다():
    """이게 변경의 핵심이다 — `buzz`(조건 미달)와 섞으면 둘을 못 가린다."""
    from src.strategy.simulators.sim1_psych import BUZZ_RATIO_MIN
    assert _skip(bb.SATURATION_POSTS, 1.00) == 'buzz_saturated', (
        '절단된 비율 1.00을 "관심 없음"으로 판정한다 — 측정 불가를 '
        f'지어낸 값으로 읽는 것이다(문턱 {BUZZ_RATIO_MIN})')


def test_포화여도_하한이_문턱을_넘으면_통과한다():
    """하한이 넘었으면 **진짜 값도** 넘는다 — 이건 측정 불가가 아니다.

    여기서 막으면 포화 종목이 영원히 진입 불가가 되고, 그건 '모른다'가
    아니라 '아니다'로 단정하는 것이다(반대 방향의 같은 잘못).
    """
    # 버즈 게이트를 **통과했다**만 본다. `None`(전 게이트 통과)을 기대하면
    # 뒤쪽 게이트(점화·추세)를 다 만족시켜야 해서, 그쪽 조건이 바뀔 때마다
    # 이 테스트가 무관한 이유로 깨진다 — 지키려는 불변식은 버즈 자리다.
    assert not str(_skip(bb.SATURATION_POSTS, 2.5)).startswith('buzz')


def test_포화가_아니면_사유가_그대로다():
    """비포화 구간의 판정은 건드리지 않는다 — 회귀 방지."""
    assert _skip(500, 1.00) == 'buzz'
    assert not str(_skip(500, 2.5)).startswith('buzz')


def test_글_수_미달은_포화로_가려지지_않는다():
    """`posts < BUZZ_COUNT_MIN`은 절단과 무관한 **진짜 미달**이다."""
    assert _skip(5, 9.9) == 'buzz'


# ── 읽는 쪽도 막는다 (전환 기간) ─────────────────────────────────────

def test_저장된_포화값은_분모에서_빠진다():
    """`record()`만 고치면 **이미 적힌** 절단값이 30일간 분모로 쓰인다.

    `RETENTION_DAYS = 30`이라 그동안 비율이 1에 눌린 상태가 유지된다 —
    "고쳤는데 효과가 한 달 뒤에 나타난다". 읽는 쪽에서 막으면 즉시 반영되고,
    쓰는 쪽 필터가 언젠가 빠져도 방어가 남는다.
    """
    by_date = {'2026-12-01': 100.0, '2026-12-02': 200.0,
               '2026-12-03': float(bb.SATURATION_POSTS), '2026-12-04': 300.0}
    assert bb.baseline_for(by_date, '2026-12-07') == 200.0, (
        '절단값 800이 분모 평균에 섞인다')


def test_포화를_빼서_표본이_모자라면_측정_불가다():
    """표본을 채우려고 절단값을 끌어오지 않는다 — 그게 값을 지어내는 것이다."""
    by_date = {'2026-12-01': 100.0,
               '2026-12-02': float(bb.SATURATION_POSTS),
               '2026-12-03': float(bb.SATURATION_POSTS)}
    assert bb.baseline_for(by_date, '2026-12-07') is None


def test_실데이터_모양에서_삼성전자는_측정_불가가_된다():
    """2026-12-07 db-data 실측 모양: 005930은 기록 전부가 800이다."""
    by_date = {f'2026-12-0{i}': float(bb.SATURATION_POSTS) for i in range(1, 5)}
    assert bb.baseline_for(by_date, '2026-12-07') is None, (
        '전부 절단값인데 기준선이 성립한다 — 800/800=1.00이라는 '
        '지어낸 비율이 다시 생긴다')
