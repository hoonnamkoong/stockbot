import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from src.pipeline.workers.trade_engine import breadth_from_csv_text


HEADER = "date,A,B,C,D"
# 전일 대비: A↑ B↓ C↑ D↑ → 3/4 상승 = 75.0%
PREV = "20260721,100,200,300,400"
CURR = "20260722,110,190,330,440"


def test_fresh_csv_returns_breadth():
    text = "\n".join([HEADER, PREV, CURR])
    assert breadth_from_csv_text(text, "20260722") == 75.0


def test_stale_csv_returns_none():
    """마지막 행 날짜가 기대일과 다르면 stale → None (가짜 정답 금지)."""
    text = "\n".join([HEADER, PREV, CURR])
    assert breadth_from_csv_text(text, "20260723") is None


def test_insufficient_rows_returns_none():
    text = "\n".join([HEADER, CURR])
    assert breadth_from_csv_text(text, "20260722") is None


def test_zero_prev_columns_skipped():
    """전일가 0/결측 컬럼은 분모에서 제외."""
    prev = "20260721,0,200,300"
    curr = "20260722,110,190,330"  # B↓ C↑ → 유효 2개 중 1 상승 = 50%
    text = "\n".join(["date,A,B,C", prev, curr])
    assert breadth_from_csv_text(text, "20260722") == 50.0

NL = chr(10)


def _wide(date, closes):
    return date + ',' + ','.join(str(c) for c in closes)


def _hdr(n):
    return 'date,' + ','.join('C%d' % i for i in range(n))


def test_라벨이_오늘이어도_내용이_전일_복사본이면_측정불가다():
    """2026-12-08 실측 — 개장 전 런이 만든 당일 행이 전일과 97% 동일한데
    날짜 라벨이 오늘이라 신선도 검사를 통과했다. 두 행이 같으니 c > p가 영원히
    거짓이고 breadth가 **0.0%**로 기록됐다. 0.0은 측정값이 아니라 결손이다.
    """
    base = [1000 + i for i in range(100)]
    dup = list(base)
    for i in (1, 2, 3):
        dup[i] += 10            # 97/100 동일 — 실측과 같은 비율
    text = NL.join([_hdr(100), _wide('20261207', base), _wide('20261208', dup)])
    assert breadth_from_csv_text(text, '20261208') is None


def test_정상적인_하루는_막지_않는다():
    """가드가 정상 경로를 막으면 "항상 측정 불가"인 구현도 초록이 된다."""
    base = [1000 + i for i in range(100)]
    curr = [v + (5 if i % 2 == 0 else -5) for i, v in enumerate(base)]
    text = NL.join([_hdr(100), _wide('20261207', base), _wide('20261208', curr)])
    assert breadth_from_csv_text(text, '20261208') == 50.0


def test_표본이_작으면_중복_판정을_하지_않는다():
    """"정상 최대 7%"는 100종목 기준이다. 4종목에서 1종목만 보합이면 25%라
    같은 문턱이 우연히 걸린다 — 표본 하한 아래서는 판정하지 않는다. 이 성질이
    없으면 이 파일의 기존 4열 픽스처들이 조용히 측정불가가 된다.
    """
    base = [100, 200, 300, 400]
    curr = [100, 200, 300, 399]        # 3/4 = 75% 동일이지만 표본 4
    text = NL.join([_hdr(4), _wide('20261207', base), _wide('20261208', curr)])
    assert breadth_from_csv_text(text, '20261208') == 0.0
