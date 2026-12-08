"""EOD 종가 수집이 네이버 한 곳에 목숨을 걸면 안 된다.

2026-08-03 EOD 런은 finance.naver.com ConnectTimeout 3연속으로 통째로 죽었고,
그 바람에 심9-1(돈치안)이 실행되지 않았으며 종가·OHLCV CSV도 07-31에서 멈췄다.
종목 구성은 하루 사이 거의 바뀌지 않으므로, 네이버가 막히면 직전 실행이 남긴
CSV 헤더에서 유니버스를 복원하고 OHLCV는 KIS로 정상 수집한다.
(복원되는 것은 '어떤 종목을 볼지'뿐이다. 시세는 전부 그날의 KIS 실측이다.)

[2026-09-11] 네이버 조회는 src/data/naver_api.py를 탄다. 못 얻으면 None이다.
"""
import csv
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data import naver_api  # noqa: E402

SCRIPT = ROOT / 'scratch' / 'fetch_kospi_top100.py'


def load_module():
    os.environ.setdefault('KIS_APP_KEY', 'test-key')
    os.environ.setdefault('KIS_APP_SECRET', 'test-secret')
    spec = importlib.util.spec_from_file_location('fetch_kospi_top100_under_test', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_previous_csv(root: Path, n: int = 100):
    out = root / 'output'
    out.mkdir(parents=True, exist_ok=True)
    header = ['date'] + [f'{i:06d}_종목{i}' for i in range(1, n + 1)]
    with (out / 'kospi_top100_close.csv').open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerow(['20260731'] + ['1000'] * n)


def test_falls_back_to_previous_universe_when_naver_unreachable(monkeypatch, tmp_path):
    """네이버가 막히면 직전 CSV의 종목 구성으로 계속 간다."""
    mod = load_module()
    monkeypatch.chdir(tmp_path)
    write_previous_csv(tmp_path)
    monkeypatch.setattr(naver_api, 'stock_list', lambda *a, **kw: None)

    stocks = mod.fetch_top100_by_trade_amount('token')

    assert len(stocks) == 100
    assert stocks[0]['code'] == '000001'
    assert stocks[0]['name'] == '종목1'


def test_raises_when_naver_down_and_no_previous_csv(monkeypatch, tmp_path):
    """복원할 것이 없으면 조용히 빈 목록을 반환하지 않고 그대로 실패한다."""
    mod = load_module()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(naver_api, 'stock_list', lambda *a, **kw: None)

    with pytest.raises(RuntimeError):
        mod.fetch_top100_by_trade_amount('token')


def test_naver_success_path_is_unchanged(monkeypatch, tmp_path):
    """네이버가 살아 있으면 폴백은 개입하지 않는다."""
    mod = load_module()
    monkeypatch.chdir(tmp_path)
    write_previous_csv(tmp_path)
    monkeypatch.setattr(naver_api, 'stock_list', lambda *a, **kw: [
        {'code': '005930', 'name': '삼성전자', 'price': 239500.0}])

    stocks = mod.fetch_top100_by_trade_amount('token')

    assert stocks == [{'code': '005930', 'name': '삼성전자', 'price': '239500',
                       'trade_amt': '0'}]

# ── 개장 전 당일 봉 가드 (2026-12-08) ─────────────────────────────────
# 05:40 런이 받은 20261208 봉이 전일 종가 복사본이었고, merge_ohlcv_bars가
# 오늘 행 가격을 선착순으로 확정하므로 16:01 런이 참값을 가져와도 못 덮었다.


def _at(hh, mm):
    from zoneinfo import ZoneInfo
    from datetime import datetime
    return datetime(2026, 12, 8, hh, mm, tzinfo=ZoneInfo('Asia/Seoul'))


DATES = ['20261204', '20261207', '20261208']


def test_확정_전에는_당일_봉을_버린다():
    """12-08 05:40 실측 런의 시각이다. 이 가드가 없으면 그 행이 박제된다."""
    mod = load_module()
    out, dropped = mod.settled_dates(DATES, _at(5, 40))
    assert dropped == '20261208'
    assert out == ['20261204', '20261207']


def test_확정_뒤에는_당일_봉을_남긴다():
    """마감 후 정상 런(실측 16:01:30~16:01:40)은 당일 행을 써야 한다."""
    mod = load_module()
    out, dropped = mod.settled_dates(DATES, _at(16, 1))
    assert dropped is None and out == DATES


def test_당일_봉이_없으면_목록을_바꾸지_않는다():
    mod = load_module()
    out, dropped = mod.settled_dates(['20261204', '20261207'], _at(5, 40))
    assert dropped is None and out == ['20261204', '20261207']


def test_확정_시각은_정규장_마감과_마감후_런_사이다():
    """실측 근거: 종가 CSV를 쓴 런 83건은 개장 전 00:25~05:40과
    마감 후 16:01:30~16:01:40 두 군으로 갈린다. 1530 이하로 내리면 장중
    부분봉을 받고, 1601 이상으로 올리면 정상 런의 당일 행이 영구 결손된다
    (16:10이면 63건 중 42건이 막힌다).
    """
    mod = load_module()
    assert 1530 < mod.SETTLE_HHMM < 1601


def test_일봉_패널_수집기와_확정_시각이_같다():
    """같은 뜻의 상수가 두 파일에 있다. 어긋나면 한쪽만 고쳐진다."""
    import importlib
    mod = load_module()
    other = importlib.import_module('scripts.collect_daily_bars')
    assert mod.SETTLE_HHMM == other.SETTLE_HHMM
