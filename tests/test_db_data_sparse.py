# -*- coding: utf-8 -*-
"""돈 루프가 db-data에서 받는 범위(sparse 패턴)의 불변식.

2026-11-26: db-data `data/`가 713MB·2,471파일로 커져 trading.yml의 복원(38초)과
배포 clone(38초)이 3분 예산을 9초 초과했다 — 장중 80런 중 **성공 1건**이었고 매 런이
`Deploy state`에서 잘렸다. 주문은 나가고 심 상태만 db-data에 도달하지 못하는 모양이다.

타임아웃은 늘릴 수 없다(원장 락 리스 4분보다 짧아야 중복 주문이 안 난다). 그래서
받는 양을 줄이는데, **범위를 화이트리스트로 짜면 빠뜨린 파일이 조용히 백지가 된다** —
그게 2026-08-05 심9-1(배포 목록과 복원 목록이 갈림)과 같은 고장이다. 그래서 무거운
계열만 배제하고, 이 테스트가 "매니페스트가 낼 수 있는 모든 파일이 범위 안"을 지킨다.

매니페스트를 다시 열거하지 않고 **실제 생성 함수를 호출해서** 검사하는 이유: 심이
늘거나 파일명 규칙이 바뀌면 열거본은 조용히 낡는다. 호출본은 같이 따라온다.
"""
import datetime as dt
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from scripts import db_data_sparse as sparse  # noqa: E402
import scripts.trade_loop as trade_loop  # noqa: E402

TODAY = '20261126'


def _all_manifest_names(tmp_path, monkeypatch) -> list[str]:
    """이 런이 낼 수 있는 배포 대상 전체(심 전원 + 국면 + 브리핑 + 순위 + 알림)."""
    monkeypatch.chdir(tmp_path)
    from src.strategy.registry import get_sim_registry
    now = dt.datetime(2026, 11, 26, 10, 30)
    every_sim = {s['id'] for s in get_sim_registry(include_analyzers=True)}
    trade_loop._write_deploy_manifest(
        None, log=lambda *a: None, now=now,
        include_regime=True, include_us_brief=True,
        include_money=now, include_alerts=True,
        extra_sim_ids=every_sim)
    text = (tmp_path / 'data' / '.lite_deploy_manifest').read_text(
        encoding='utf-8')
    names = [n for n in text.split('\n') if n.strip()]
    assert names, '매니페스트가 비어 있으면 이 테스트는 아무것도 지키지 않는다'
    return names


def test_every_deployed_file_survives_the_sparse_range(tmp_path, monkeypatch):
    """배포 대상이 범위 밖이면 그 파일은 **조용히** 안 올라간다.

    skip-worktree가 걸린 경로는 `git add`가 말없이 무시한다 — 런은 초록이고
    심 상태만 사라진다. 배포 목록 ⊆ 복원 범위가 이 설계의 핵심 불변식이다.
    """
    missed = [n for n in _all_manifest_names(tmp_path, monkeypatch)
              if not sparse.keeps(n, TODAY)]
    assert not missed, f'배포하는데 범위 밖인 파일: {missed}'


@pytest.mark.parametrize('name', [
    # 루프가 읽는 입력. 빠지면 국면이 조용히 폴백값으로 고정된다(2026-08-10).
    'kospi_top100_close.csv',
    'sim11_watchlist.json',
    'sim_reset_epoch.json',   # reset_epoch_guard.py가 배포 직전에 읽는다
    'alert_dedup.json',
    'rank_state.json',
    'dart_fundamentals.json',  # 심3 TTM·심11 EPS의 유일한 원천(KIS 404 이후)
])
def test_loop_inputs_stay_in_range(name):
    assert sparse.keeps(name, TODAY), f'{name}이 범위 밖이면 백지에서 시작한다'


@pytest.mark.parametrize('name', [
    'minute_2026-11.csv',       # 43MB — KIS API로 직접 받는다, 파일은 안 읽는다
    'post_titles_2026-11.csv',  # 18MB — 스크래퍼 산출물, 루프는 안 읽는다
    'decisions_20261125_10_actions-trading.csv',  # 어제 것
    'money_2026-08.csv',        # 월별 누적
    'money_2026-11-25.csv',     # 어제 일별
    # 심12·심13은 PR #158에서 코드에서 제거됐다. 남은 진단 파일 75.9MB가
    # 복원분의 51%였다 — 없는 심의 기록을 2분마다 받고 있었다.
    'sim12_diag_2026-09.csv',
    'sim13_diag_2026-09.csv',
])
def test_heavy_families_are_excluded(name):
    """배제가 실제로 걸려야 절감이 생긴다 — 안 걸리면 예산이 그대로다."""
    assert not sparse.keeps(name, TODAY), f'{name}이 범위 안이면 절감이 없다'


@pytest.mark.parametrize('name', ['sim6_diag_2026-11-26.csv',
                                  'sim9_diag_2026-11-26.csv'])
def test_live_sims_diag_stays_in_range(name):
    """살아 있는 심의 진단 파일은 매니페스트에 실린다 — 배제하면 안 된다.

    심12·심13 배제 패턴이 `sim*_diag_*`로 넓어지면 이 테스트가 막는다.
    """
    assert sparse.keeps(name, TODAY), f'{name}은 배포 대상이다'


# ── 워크플로와 스크립트를 묶는 불변식 ──────────────────────────────
# 이 설계의 핵심은 "복원과 배포가 같은 범위를 쓴다"인데, 위 테스트는 스크립트
# **안쪽**만 본다. 한 스텝만 다른 범위로 바꿔도 CI는 초록이고, 런타임 가드는
# 원격에 이미 있는 파일에 대해서만 발화한다(그 경우에도 멈추기는 하지만,
# 어긋난 걸 병합 전에 아는 게 낫다).

def _trading_yml() -> str:
    path = os.path.join(os.path.dirname(__file__), '..',
                        '.github', 'workflows', 'trading.yml')
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_restore_failure_stops_the_run():
    """복원 실패가 빈 data/로 흘러가면 전 심이 백지로 리셋돼 db-data를 덮는다.

    eod_data.yml은 이 가드를 갖고 있었고("백지 상태 매매 방지") 돈 경로에만
    없었다. `base_simulator`가 `if os.path.exists(self.state_file)`이라 파일이
    없으면 초기 자본 템플릿으로 시작한다 — 그 상태가 매니페스트에 실린다.
    """
    body = _trading_yml()
    assert 'db-data clone 실패 — 백지 상태로 매매하지 않는다' in body
    assert "find data -maxdepth 1 -name 'sim_*_state.json'" in body, (
        '복원 결과에 하한 검사가 없으면 clone·cp가 성공한 채 비어 있을 수 있다')


@pytest.mark.parametrize('name', [
    'decisions_20261126_10_actions-trading.csv',
    'decisions_20261126_09_phone.csv',
    'money_2026-11-26.csv',
])
def test_todays_append_files_are_restored(name):
    """오늘 파일은 **그 안에서 append**된다 — 복원 안 하면 매 런이 앞부분을 자른다.

    2026-08-05 심9-1 매매기록 8건이 2행만 남아 있던 고장이 정확히 이것이다.
    """
    assert sparse.keeps(name, TODAY), f'{name}을 복원하지 않으면 잘린다'


def test_patterns_are_rooted_so_they_cannot_match_outside_data():
    """`data/` 밖을 건드리면 루프가 쓰지도 않는 트리를 받거나 지운다."""
    for pat in sparse.patterns(TODAY):
        body = pat[1:] if pat.startswith('!') else pat
        assert body.startswith('/data/'), f'범위를 벗어난 패턴: {pat}'


def test_first_pattern_opens_the_range():
    """git 비-cone 규칙은 마지막 일치가 이긴다 — 여는 패턴이 맨 앞이어야 한다.

    이게 뒤로 밀리면 모든 배제가 무효가 되고 절감이 조용히 0이 된다.
    """
    assert sparse.patterns(TODAY)[0] == '/data/*'


# ── 배포 범위는 매니페스트에서 파생한다 ──────────────────────────────────
# 복원과 배포는 하는 일이 다르다. 복원은 **읽으려고** 받아서 무엇이 필요한지
# 미리 다 알 수 없다(그래서 배제 목록이다). 배포는 받은 트리를 로컬 사본으로
# **덮으려고** 받고, 덮을 목록이 매니페스트에 이미 적혀 있다 — 읽는 건
# `alert_dedup.json`·`sim_reset_epoch.json` 둘뿐이다.
#
# 그래서 배포 범위는 열거할 수 있고, 열거하면 "배포 목록 ⊄ 배포 범위"가
# **구성적으로 불가능**해진다. 그게 2026-08-05 심9-1 고장의 유형이다.

def test_배포_범위는_매니페스트_전체를_담는다(tmp_path, monkeypatch):
    names = _all_manifest_names(tmp_path, monkeypatch)
    pats = set(sparse.deploy_patterns(names))
    missed = [n for n in names if f'/data/{n}' not in pats]
    assert not missed, f'배포하는데 범위 밖인 파일: {missed}'


@pytest.mark.parametrize('name', ['alert_dedup.json', 'sim_reset_epoch.json'])
def test_배포_clone이_읽는_파일은_매니페스트와_무관하게_들어온다(name):
    """둘은 **원격본을 읽어야** 한다 — 매니페스트에 없는 사이클도 있다.

    `sim_reset_epoch.json`이 범위 밖이면 clone에 그 파일이 없고,
    `reset_epoch_guard.guard()`는 원격 None·로컬 값에서 `remote.get('files')`로
    터진다 → 매 런 `return 4`다. `alert_dedup.json`이 없으면 병합이 원격의
    억제 기록을 통째로 지운다(알림 도배).
    """
    assert f'/data/{name}' in sparse.deploy_patterns([])


def test_배포_범위에_여는_패턴이_없다(tmp_path, monkeypatch):
    """와일드카드 하나라도 섞이면 '열거했다'는 전제가 깨진다."""
    for pat in sparse.deploy_patterns(_all_manifest_names(tmp_path, monkeypatch)):
        assert not any(c in pat for c in '*?['), f'열거가 아닌 패턴: {pat}'
        assert pat.startswith('/data/'), f'범위를 벗어난 패턴: {pat}'


def test_배포_범위가_복원_범위보다_훨씬_좁다(tmp_path, monkeypatch):
    """절감은 부수효과고 목적은 파생이지만, 좁아지지 않으면 파생이 틀린 것이다.

    2026-11-26 실측: 공유 범위 1,635파일/72MB·sparse set 6.36초 →
    매니페스트 파생 58파일/731KB·0.63초.
    """
    pats = sparse.deploy_patterns(_all_manifest_names(tmp_path, monkeypatch))
    assert len(pats) < 100, f'파생 범위가 {len(pats)}줄 — 매니페스트 크기가 아니다'


def test_각_스텝이_자기_범위를_한_번씩_만든다():
    """복원은 날짜 기반(배제 목록), 배포는 매니페스트 파생이다.

    예전에는 복원이 만든 파일을 배포가 **재사용**했다 — 각자 만들면 둘 다
    `clock.now()`를 불러 자정을 넘는 수동 런에서 날짜가 갈렸기 때문이다.
    배포 범위에는 날짜가 아예 없으니(매니페스트에 적힌 이름이 이미 확정값이다)
    그 드리프트는 구조적으로 사라졌다.
    """
    body = _trading_yml()
    total = body.count('python3 scripts/db_data_sparse.py')
    deploy = body.count('python3 scripts/db_data_sparse.py --deploy')
    assert deploy == 1, f'배포 범위 생성이 {deploy}회'
    assert total - deploy == 1, f'복원 범위 생성이 {total - deploy}회'


def test_배포_범위_생성_실패가_런을_멈춘다():
    """빈 패턴이 들어가면 매니페스트 전부가 범위 밖이 되고, 원격에 이미 있는
    파일은 `git add`가 **말없이** 무시한다 — 런은 초록이고 심 상태만 사라진다.
    """
    body = _trading_yml()
    assert '[Deploy] 배포 범위 생성 실패' in body


def test_일봉_패널은_돈_루프_복원_범위에서_빠진다():
    """비선택 일봉 패널(2026-12-08 신설)은 연구용이고 심이 읽지 않는다.

    이 목록이 생긴 이유가 "루프가 읽지도 않는 계열이 2분마다 따라오는 것"이었다
    (713MB → 146MB). 월 약 1.6MB씩 **계속 늘어나는** 계열이라 처음부터 빼 둔다 —
    나중에 무거워진 뒤 빼면 그 사이의 잘린 런은 이미 지나간 일이다.
    """
    assert sparse.keeps('daily_bars_2026-12.csv', '20261208') is False
    assert sparse.keeps('daily_bars_2027-01.csv', '20270115') is False
    # 가드가 과하게 먹지 않는 것까지 본다 — 심 상태와 top100 종가는 남아야 한다.
    assert sparse.keeps('sim_psych_state.json', '20261208') is True
    assert sparse.keeps('ohlcv_top100.csv', '20261208') is True
