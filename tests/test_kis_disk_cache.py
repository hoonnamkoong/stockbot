"""E7 (2026-08-04 스크래퍼 지연 재설계): 재무비율·투자의견 디스크 캐시.

TTL_FINANCIAL(7일)·TTL_DAILY(1일) 캐시가 인메모리(인스턴스 단위)라 파이프라인
런(프로세스, ~6분)이 끝나면 같이 죽었다. 10분마다 새 프로세스가 같은 17종목의
재무비율을 다시 조회했다(하루 2,000+ 콜). data/kis_financial_cache.json에
써서 다음 프로세스도 읽게 한다.

get_price_quote(드리프트 가드용, "새 인스턴스 = 캐시 무시"에 기대는 경로)는
여전히 인스턴스 캐시라 건드리지 않는다 — 여기서 회귀를 같이 확인한다.
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.trade import kis_data_provider
from src.trade.kis_data_provider import KISDataProvider


def setup_function(_):
    KISDataProvider._disk_cache.clear()
    KISDataProvider._disk_cache_loaded = False


def _redirect_cache_file(tmp_path):
    path = str(tmp_path / "kis_financial_cache.json")
    return mock.patch.object(kis_data_provider, '_DISK_CACHE_PATH', path)


def _fake_profit_ratio_get(url, tr_id, params, timeout=5):
    return {"output": [{"self_cptl_ntin_inrt": "12.3", "sale_ntin_rate": "8.1"}]}


def test_second_process_reuses_disk_cache(tmp_path):
    """같은 프로세스든 아니든(=새 인스턴스 + 인메모리 캐시 리셋) 디스크에 있으면
    API를 다시 안 부른다 — 오늘의 실제 상황(매 10분 새 프로세스)을 흉내낸다."""
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get) as get_mock:
        p1 = KISDataProvider()
        r1 = p1.get_finance_profit_ratio('005930')
        assert get_mock.call_count == 1

        # "다음 프로세스" 흉내: 인메모리 상태를 전부 지운다(디스크 파일만 남긴다).
        KISDataProvider._disk_cache.clear()
        KISDataProvider._disk_cache_loaded = False

        p2 = KISDataProvider()
        r2 = p2.get_finance_profit_ratio('005930')
        assert get_mock.call_count == 1  # 늘지 않아야 한다 — 디스크에서 왔다
        assert r1 == r2


def test_cache_file_is_written_to_disk(tmp_path):
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get):
        KISDataProvider().get_finance_profit_ratio('005930')

    cache_file = tmp_path / "kis_financial_cache.json"
    assert cache_file.exists()
    content = cache_file.read_text(encoding='utf-8')
    assert 'profit_ratio_005930' in content


def test_missing_or_corrupt_cache_file_falls_back_to_empty(tmp_path):
    """캐시 파일이 없거나 깨져 있어도 죽지 않고 그냥 API로 간다(fail-open — 성능
    최적화지 정합성 근거가 아니다)."""
    bad_path = str(tmp_path / "does_not_exist.json")
    with mock.patch.object(kis_data_provider, '_DISK_CACHE_PATH', bad_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get) as get_mock:
        result = KISDataProvider().get_finance_profit_ratio('005930')
        assert result['roe'] == 12.3
        assert get_mock.call_count == 1


def test_expired_disk_entry_is_refetched(tmp_path):
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get) as get_mock:
        p = KISDataProvider()
        p.get_finance_profit_ratio('005930')
        # 저장된 타임스탬프를 과거로 돌려 TTL을 강제로 만료시킨다.
        key = 'profit_ratio_005930'
        ts, data = KISDataProvider._disk_cache[key]
        KISDataProvider._disk_cache[key] = (ts - KISDataProvider.TTL_FINANCIAL - 1, data)
        p.get_finance_profit_ratio('005930')
        assert get_mock.call_count == 2


def test_disk_cache_rows_are_independent_copies(tmp_path):
    """finance_ratio_rank도 이제 디스크 캐시를 쓴다 — 사본 오염 방지는 여전히 유효해야 한다."""
    def fake_rank_get(url, tr_id, params, timeout=5):
        return {"output": [{"mksc_shrn_iscd": "005930", "hts_kor_isnm": "삼성전자",
                            "stck_prpr": "70000", "acml_vol": "100", "prdy_ctrt": "1.0"}]}

    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=fake_rank_get) as get_mock:
        p1 = KISDataProvider()
        r1 = p1.get_finance_ratio_rank(market='0001', limit=30)
        r1[0]['price'] = 999999

        p2 = KISDataProvider()
        r2 = p2.get_finance_ratio_rank(market='0001', limit=30)
        assert r2[0]['price'] != 999999
        assert get_mock.call_count == 1  # 두 번째는 디스크 캐시에서 왔다


def test_price_quote_unaffected_still_instance_scoped(tmp_path):
    """회귀 확인 — get_price_quote는 이번 변경과 무관하게 인스턴스 캐시 그대로."""
    def fake_quote_get(url, tr_id, params, timeout=5):
        return {"output": {"stck_prpr": "10000", "prdy_ctrt": "1.0"}}

    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=fake_quote_get) as get_mock:
        KISDataProvider().get_price_quote('005930')
        KISDataProvider().get_price_quote('005930')
        assert get_mock.call_count == 2


# ── 파일 저장을 끄는 옵션 (2026-09-21, 심11 EOD) ─────────────────────
# _set_disk_cache는 쓸 때마다 캐시 **전체**를 JSON으로 다시 쓴다. 심11 EOD가 315종목
# × (일봉 230봉 + 실적)을 넣으면 파일이 9MB까지 크고 누적 저장이 ~169초(종목 수의
# 제곱)였다. EOD는 이 파일을 복원도 배포도 안 해 아무도 다시 안 읽는다 — 순수 낭비고,
# 병렬 조회에서는 스레드들이 같은 파일을 동시에 쓰는 경합 지점이다.

def test_저장을_끄면_파일을_안_쓰지만_메모리_캐시는_산다(tmp_path):
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get) as get_mock:
        p = KISDataProvider(persist_disk_cache=False)
        p.get_finance_profit_ratio('005930')
        p.get_finance_profit_ratio('005930')
        assert get_mock.call_count == 1               # 메모리에서 왔다
        assert not (tmp_path / "kis_financial_cache.json").exists()


def test_기본값은_예전처럼_파일에_쓴다(tmp_path):
    """실전 경로 호출부 10곳은 인자 없이 만든다 — 그 동작이 바뀌면 안 된다."""
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', side_effect=_fake_profit_ratio_get):
        KISDataProvider().get_finance_profit_ratio('005930')
        assert (tmp_path / "kis_financial_cache.json").exists()


# ── 조회 실패를 캐시하지 않는다 ───────────────────────────────────────
#
# 2026-12-17 09:10, KIS egress가 60초 끊겼다. `_get`은 연결 실패에 `{}`를
# 주는데, 그 `{}`가 `rows=[]`가 되고 그대로 **7일짜리 캐시에 박혔다**.
# 심3 유니버스는 0종목, 재무비율은 `roe: 0.0`으로 — 조회 실패가 "값이 그렇다"로
# 번역되는 바로 그 모양이다. 이 레포가 금지하는 0 폴백이다.
#
# 가르는 기준은 **응답이 왔는가**다. `_get`은 성공에만 body를 주고, 연결 실패도
# rt_cd 오류도 차단기도 전부 `{}`다. 응답이 왔는데 rows가 비는 것(신규상장 등)은
# 진짜 '데이터 없음'이라 캐시해도 된다.

def test_failed_fetch_is_not_cached(tmp_path):
    """실패를 캐시하면 다음 런이 재조회조차 하지 않는다 — 최대 7일."""
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', return_value={}) as get_mock:
        KISDataProvider().get_finance_profit_ratio('005930')
        assert get_mock.call_count == 1

        KISDataProvider._disk_cache.clear()
        KISDataProvider._disk_cache_loaded = False
        KISDataProvider().get_finance_profit_ratio('005930')
        # 다시 물어봐야 한다
        assert get_mock.call_count == 2


def test_empty_rows_with_a_real_response_is_still_cached(tmp_path):
    """응답이 온 '데이터 없음'은 사실이다 — 이건 캐시해서 콜을 아낀다."""
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get',
                           return_value={"rt_cd": "0", "output": []}) as get_mock:
        KISDataProvider().get_finance_profit_ratio('005930')
        KISDataProvider._disk_cache.clear()
        KISDataProvider._disk_cache_loaded = False
        KISDataProvider().get_finance_profit_ratio('005930')
        assert get_mock.call_count == 1


def test_failed_universe_fetch_is_not_cached(tmp_path):
    """2026-12-17에 실제로 터진 자리 — 심3 유니버스가 빈 목록으로 박혔다."""
    with _redirect_cache_file(tmp_path), \
         mock.patch.object(KISDataProvider, '_get', return_value={}) as get_mock:
        assert KISDataProvider().get_finance_ratio_rank() == []
        KISDataProvider._disk_cache.clear()
        KISDataProvider._disk_cache_loaded = False
        KISDataProvider().get_finance_ratio_rank()
        assert get_mock.call_count == 2


def test_failed_stability_opinion_and_consensus_are_not_cached(tmp_path):
    """같은 부류를 한 번에 본다 — 하나만 고치고 나머지를 두면 다음에 또 터진다."""
    calls = {}
    for name, getter in (
        ('stability', lambda p: p.get_finance_stability_ratio('005930')),
        ('opinion', lambda p: p.get_invest_opinion('005930')),
        ('opbysec', lambda p: p.get_invest_opbysec('005930')),
        ('ttm', lambda p: p.get_ttm_valuation('005930', 70000)),
        ('earnings', lambda p: p.get_earnings_growth('005930')),
    ):
        KISDataProvider._disk_cache.clear()
        KISDataProvider._disk_cache_loaded = False
        with _redirect_cache_file(tmp_path / name), \
             mock.patch.object(KISDataProvider, '_get', return_value={}) as get_mock:
            getter(KISDataProvider())
            KISDataProvider._disk_cache.clear()
            KISDataProvider._disk_cache_loaded = False
            getter(KISDataProvider())
            calls[name] = get_mock.call_count
    assert calls == {'stability': 2, 'opinion': 2, 'opbysec': 2,
                     'ttm': 2, 'earnings': 2}, calls
