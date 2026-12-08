"""모집단이 조용히 줄어드는 것을 막는다.

2026-12-08 첫 실런: 로그가 `모집단 30종목 (급증배수 30 · 거래대금 0 · 교집합 0)`
이었다. 설계는 **∪ 70 ≈ 90~100종목**이었는데 거래대금 축이 전멸했고, **경고가
0줄**이었다. 가드가 `if not pop`(전체가 비었을 때)만 봐서 **한 축의 전멸**을 못 본
것이다 — `0 맥락/new-endpoint-verify-real-response.md`의 "fail-open은 100% 결손과
만나면 게이트를 없앤다"가 그대로 재현됐다.

원인은 `stock_list('quantTop')`이 **당일 누적** 거래량 기준이라 08:50에 빈 목록을
준다는 것이다. 나는 그 원천을 **장 마감 후에** 검증하고 개장 전에 쓴다고 썼다.

축은 뺐다(대안 측정은 `scripts/premarket_buzz.py` 머리말). 그래서 여기서 지키는
것은 둘이다: ① 모집단이 설계치보다 작으면 **쓰지 않고 실패한다** ② 채울 수 없는
열을 산출물에 남기지 않는다.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'scripts')))

import premarket_buzz as pb


def _universe(tmp_path, n):
    p = tmp_path / 'universe.csv'
    with open(p, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['code', 'name'])
        for i in range(n):
            w.writerow([f'{i:06d}', f'종목{i}'])
    return str(p)


def test_모집단이_설계치보다_작으면_실패한다(tmp_path, monkeypatch):
    """핵심 회귀 테스트. 줄어든 산출물은 다른 날과 횡단면 비교가 안 되므로,
    **쓰고 넘어가는 것이 안 쓰는 것보다 나쁘다.**"""
    uni = _universe(tmp_path, pb.MIN_POPULATION - 1)
    out = str(tmp_path / 'out.csv')
    called = []
    monkeypatch.setattr(pb, 'collect', lambda *a, **k: called.append(1) or [])

    rc = pb.main(['--universe', uni, '-o', out, '--since', '2026-12-07T15:30:00'])

    assert rc == 1, '모집단이 최소치 미달인데 0을 돌려줬다'
    assert not called, '실패할 모집단으로 수집까지 했다 — 네이버를 괜히 때린다'
    assert not os.path.exists(out), '줄어든 모집단으로 산출물을 썼다'


def test_모집단이_비면_실패한다(tmp_path, monkeypatch):
    uni = _universe(tmp_path, 0)
    out = str(tmp_path / 'out.csv')
    monkeypatch.setattr(pb, 'collect', lambda *a, **k: [])
    assert pb.main(['--universe', uni, '-o', out,
                    '--since', '2026-12-07T15:30:00']) == 1
    assert not os.path.exists(out)


def test_원천_파일이_없으면_실패한다(tmp_path, monkeypatch):
    """`premarket_universe.csv`를 만드는 앞 스텝이 죽은 날 조용히 지나가면 안 된다."""
    out = str(tmp_path / 'out.csv')
    monkeypatch.setattr(pb, 'collect', lambda *a, **k: [])
    assert pb.main(['--universe', str(tmp_path / '없다.csv'), '-o', out,
                    '--since', '2026-12-07T15:30:00']) == 1


def test_충분한_모집단은_통과한다(tmp_path, monkeypatch):
    """가드가 정상 경로를 막지 않는 것까지 봐야 '가드'다."""
    n = pb.MIN_POPULATION + 5
    uni = _universe(tmp_path, n)
    out = str(tmp_path / 'out.csv')

    def fake_collect(pop, since, workers):
        return [{'code': c, **info, 'posts': 3, 'unique_posters': 2,
                 'posts_per_poster': 1.5, 'first_post_ts': 'x', 'last_post_ts': 'y',
                 'saturated': False, 'failed': False, 'pages': 1}
                for c, info in pop.items()]

    monkeypatch.setattr(pb, 'collect', fake_collect)
    assert pb.main(['--universe', uni, '-o', out,
                    '--since', '2026-12-07T15:30:00']) == 0
    with open(out, encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == n


def test_채울_수_없는_열은_산출물에_없다():
    """거래대금 축에서만 채워졌던 열들. 남기면 '측정 불가'와 '빈 값'이 섞인다."""
    for col in ('prev_close', 'prev_amount', 'market'):
        assert col not in pb.COLUMNS, (
            f'{col} 열이 남아 있다 — 급증배수 CSV는 컬럼이 code,name 둘뿐이라 '
            f'영원히 빈 칸이 된다')


def test_거래대금_축이_사라졌다():
    """축을 되살리려면 **개장 전에 값이 오는지** 먼저 확인해야 한다.

    `quantTop`은 당일 누적 기준이라 08:50에 빈 목록을 준다(2026-12-08 실측).
    전일 거래대금(`ohlcv_top100.csv`)은 KOSPI top100이라 그날 야간 상위
    30종목 중 7개만 담고, 대형주가 순위 1·2위를 차지해 **실제 누락 종목을 가린다**
    (삼성전자 1,785글 · SK하이닉스 1,702 > 그날 1위 코오롱티슈진 1,226).
    """
    assert not hasattr(pb, 'load_amount_universe')
    import inspect
    src = inspect.getsource(pb.build_population)
    assert 'quantTop' not in src


def test_source_열은_남아_있다():
    """축이 하나라 지금은 상수지만, 전수 수집이 들어오면 두 축을 가를 자리다."""
    assert 'source' in pb.COLUMNS
