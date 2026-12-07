"""기준선 표본은 **문턱 미달 종목까지** 포함해야 한다.

2026-12-08 발견: `buzz_baseline`은 자기를 "평상시 게시글 수 누적 저장소"라고
선언하지만, 실제로 쌓이는 것은 **그 종목이 이미 시끄러웠던 날들**뿐이었다.
`data_fetcher.process_one`이 글 수를 센 **뒤** `classify()`로 문턱을 판정하고
미달이면 `return`하는데, 그 return이 `s['recent_posts_count'] = count`보다
앞에 있어서 조용한 날의 값이 `candidates`에 실리지 않았다. `trade_engine`의
`record()`는 `candidates`만 보므로 도달할 방법이 없었다.

실측(db-data 사본): 기록 132건의 최솟값 **41**(당시 문턱 40) · 하루 10~21종목 ·
기준선 성립 11/65(17%). 귀결은 `BUZZ_RATIO_MIN = 2.2`가 "평상시의 2.2배"가
아니라 **"시끄러웠던 날의 2.2배"**를 요구한 것이다.

이 결함은 `buzz_baseline.py`를 읽어서는 **보이지 않는다** — `record()`는 자기
몫(`n is None` 건너뛰기)을 올바르게 하고 있었고, 값이 아예 안 왔을 뿐이다.
그래서 여기서 검사하는 것은 저장소의 동작이 아니라 **배선**이다.
"""
import ast
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.data import buzz_baseline
from src.pipeline.workers.data_fetcher import DataFetcherWorker


# ── 배선 가드 ──
#
# 소스를 보는 이유: `process_one`은 `run()` 안의 클로저라 직접 호출할 수 없다
# (`test_data_fetcher_threshold_order.py`가 같은 제약 아래 같은 방법을 쓴다).

def _run_src() -> str:
    return inspect.getsource(DataFetcherWorker.run)


def test_표본은_문턱_판정보다_먼저_조립된다():
    """`scan` 조립이 `classify()`보다 뒤면 미달 종목이 다시 빠진다."""
    src = _run_src()
    idx_scan = src.index("'recent_posts_count': count")
    idx_classify = src.index('classify(count,')
    assert idx_scan < idx_classify, (
        '기준선 표본을 classify() 뒤에서 조립하면 문턱 미달 종목이 또 누락된다 — '
        '2026-12-08에 고친 결함이 되돌아온 것이다')


def test_미달_조기반환도_표본을_돌려준다():
    """`status is None` 분기의 반환이 표본을 들고 나가야 한다."""
    src = _run_src()
    i = src.index('if status is None:')
    arm = src[i:i + 200]
    assert 'scan' in arm.split('\n')[1], (
        f'문턱 미달 조기 반환이 표본을 버린다: {arm.splitlines()[1]!r}')


def test_데이터페처가_record를_부른다():
    """AST로 확인한다 — 주석에 이름만 적혀 있어도 통과하면 안 된다."""
    path = os.path.join(os.path.dirname(__file__), '..',
                        'src', 'pipeline', 'workers', 'data_fetcher.py')
    tree = ast.parse(open(path, encoding='utf-8').read())
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == 'record'
             and isinstance(n.func.value, ast.Name)
             and n.func.value.id == 'buzz_baseline']
    assert calls, ('data_fetcher가 buzz_baseline.record()를 부르지 않는다 — '
                   '문턱 미달 종목의 글 수가 저장소에 닿는 경로가 여기뿐이다')


def test_트레이드엔진_record는_남아_있다():
    """한쪽 배선이 빠져도 다른 쪽이 남아야 한다(이중화는 의도된 것)."""
    path = os.path.join(os.path.dirname(__file__), '..',
                        'src', 'pipeline', 'workers', 'trade_engine.py')
    src = open(path, encoding='utf-8').read()
    assert 'buzz_baseline.record(' in src


def test_전략_파라미터는_건드리지_않았다():
    """이 변경의 주장은 '분모를 정직하게 만든다'까지다.

    분모가 내려가면 배수가 올라가므로 `BUZZ_RATIO_MIN`을 같이 내리고 싶어지는데,
    그건 심 전략 파라미터 = 사람 판정 범위다. 값을 고정해 둬서 같은 커밋에
        섞여 들어오는 것을 막는다.
    """
    from src.strategy.simulators import sim1_psych
    assert sim1_psych.BUZZ_RATIO_MIN == 2.2
    assert buzz_baseline.WINDOW_DAYS == 5
    assert buzz_baseline.MIN_DAYS == 3


# ── 저장소 동작 ──

def test_조용한_날이_분모를_내린다(tmp_path):
    """결함의 핵심 귀결을 수치로 고정한다.

    같은 종목이 사흘 중 하루만 시끄러웠다면 '평상시'는 조용한 쪽에 가깝다.
    고치기 전에는 시끄러운 하루만 쌓여 분모가 그 값이 됐다.
    """
    d = str(tmp_path)
    buzz_baseline.record([{'code': 'A', 'recent_posts_count': 10}], '2026-12-01', d)
    buzz_baseline.record([{'code': 'A', 'recent_posts_count': 12}], '2026-12-02', d)
    buzz_baseline.record([{'code': 'A', 'recent_posts_count': 200}], '2026-12-03', d)

    codes = buzz_baseline.load(d)['codes']
    avg = buzz_baseline.baseline_for(codes['A'], '2026-12-04')
    assert avg == (10 + 12 + 200) / 3

    # 고치기 전 모양: 문턱(예 40) 통과분만 쌓인다 → 표본 1일 → 측정 불가
    only_loud = {'2026-12-03': 200.0}
    assert buzz_baseline.baseline_for(only_loud, '2026-12-04') is None


def test_수집_실패한_런은_표본에_안_들어간다():
    """절단된 글 수를 적으면 분모가 작아져 배수가 **부풀어 오른다**.

    조회 실패를 지어낸 값으로 채우지 않는다는 프로젝트 규칙의 적용이다.
    분기 자체는 소스로 고정한다 — 절단값이 들어오면 거짓이 분모에 섞이고,
    그 거짓은 저장소를 들여다봐도 안 보인다(값이 그럴듯한 크기라서다).
    """
    src = _run_src()
    i = src.index("'recent_posts_count': count")
    arm = src[i:i + 160]
    assert "failed_pages" in arm, (
        f'표본 조립이 페이지 실패를 보지 않는다: {arm!r}')


def test_예외_경로는_0을_적지_않는다():
    """글 수를 모르는 것과 0건인 것은 다르다."""
    src = _run_src()
    i = src.index('return None, False, (0, 0, {})')
    assert 'None' in src[i:i + 60].split('\n')[0].rsplit(',', 1)[-1], (
        '예외 경로가 표본에 0이나 실제 값을 보낸다 — 모르는 값은 None이어야 한다')


def test_record는_표본_모양을_그대로_받는다(tmp_path):
    """`data_fetcher`가 만드는 dict는 `code`·`recent_posts_count` 둘뿐이다.

    `record()`가 다른 키를 요구하게 바뀌면 이 배선이 조용히 죽는다.
    """
    d = str(tmp_path)
    sample = [{'code': '005930', 'recent_posts_count': 7},
              {'code': '000660', 'recent_posts_count': 3}]
    buzz_baseline.record(sample, '2026-12-08', d)
    stored = json.load(open(os.path.join(d, buzz_baseline.FILENAME), encoding='utf-8'))
    assert stored['codes']['005930']['2026-12-08'] == 7.0
    assert stored['codes']['000660']['2026-12-08'] == 3.0


# ── 동작 검증 ──
#
# 위 가드는 소스 위치를 본다. 여기가 실제 계약이다: run()을 돌려서 문턱 미달
# 종목이 저장소에 **정말 쌓이는지** 본다. 하네스는
# `test_data_fetcher_run_skips_details.py`의 것을 그대로 쓴다.

def test_run을_돌리면_미달_종목도_저장소에_쌓인다(tmp_path, monkeypatch):
    from unittest import mock

    from src.data.schemas import SyncState
    from src.pipeline.workers import data_fetcher as df

    class _Ctx:
        threshold = 100
        now_kst = __import__('datetime').datetime(2026, 12, 8, 11, 0)
        today_str = '20261208'
        today_display = '2026.12.08'
        scrape_pages_total = 0
        scrape_pages_failed = 0

        def log(self, msg):
            pass

    ctx = _Ctx()
    storage = mock.MagicMock()
    storage.get_sync_files_list.return_value = []
    storage.load_sync_state.return_value = (SyncState(), {})
    storage.update_consecutive_counts.return_value = {}

    worker = DataFetcherWorker(ctx, storage)

    # LOUD는 문턱(100) 통과, QUIET는 미달, BROKEN은 페이지 수집 실패.
    counts = {'LOUD': 500, 'QUIET': 7, 'BROKEN': 9}
    candidates = [{'code': c, 'name': f'종목{c}', 'market': 'KOSPI'} for c in counts]

    def fake_stats(code, today_str):
        return {'recent_posts_count': counts[code], 'unique_posters': 1,
                'total_likes': 1, 'new_posts': [], 'total_pages': 1,
                'failed_pages': 1 if code == 'BROKEN' else 0,
                'failure_reasons': {}}

    monkeypatch.chdir(tmp_path)          # record()는 cwd의 data/에 쓴다

    with mock.patch.object(df, 'analyzer') as fake_analyzer, \
         mock.patch('src.data.adopted_registry.load', return_value={}), \
         mock.patch('src.data.sector_cache.SectorCache') as fake_sector, \
         mock.patch('src.trade.auth.get_access_token', return_value='tok'), \
         mock.patch('src.trade.auth.get_base_url', return_value='https://x'), \
         mock.patch.object(worker, '_get_discussion_stats', side_effect=fake_stats), \
         mock.patch.object(worker, '_get_stock_details',
                           side_effect=lambda code: {'price': 10000, 'current_price': 10000}), \
         mock.patch.object(df.post_archive, 'append', return_value=0), \
         mock.patch('src.trade.kis_data_provider.KISDataProvider') as fake_kis:
        fake_analyzer.get_top_trending_stocks.side_effect = \
            lambda market: candidates if market == 'KOSPI' else []
        fake_sector.return_value.ensure_fresh.return_value = None
        fake_kis.return_value.enrich_batch.side_effect = lambda rows: rows
        worker.run()

    stored = buzz_baseline.load(str(tmp_path / 'data'))['codes']

    assert 'QUIET' in stored, (
        '문턱 미달 종목이 저장소에 없다 — 이것이 2026-12-08에 고친 결함 자체다. '
        f'저장된 것: {sorted(stored)}')
    assert stored['QUIET']['2026-12-08'] == 7.0
    assert stored['LOUD']['2026-12-08'] == 500.0
    assert 'BROKEN' not in stored, (
        '페이지 수집이 실패한 종목의 절단된 글 수가 분모에 들어갔다 — '
        '분모가 작아져 배수가 부풀어 오른다')
