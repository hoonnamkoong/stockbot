"""eod_data.yml이 심 실행 전에 KIS 휴장일 달력을 러너로 내려받는지.

kr_calendar.watchlist_target_date()가 다음 개장일을 고를 때 이 파일을 읽는다.
없으면 주말만 거르는 근사로 떨어져, 연휴 직전 배치가 휴장일을 찍고 그 감시
목록은 아무도 못 읽는다(연휴 직후 첫 거래일 하루가 통째로 빈다).

달력은 db-data가 원본이고, 이 워크플로는 심 상태를 받으려고 이미 clone한다 —
같은 스텝에서 한 줄 더 받아오면 된다.
"""
import os

import yaml

from src import market_calendar

WF = os.path.join(os.path.dirname(__file__), '..', '.github', 'workflows',
                  'eod_data.yml')


def _eod_sim_step_script():
    with open(WF, encoding='utf-8') as f:
        wf = yaml.safe_load(f)
    for step in wf['jobs']['collect']['steps']:
        if 'run_eod_sims.py' in (step.get('run') or ''):
            return step['run']
    raise AssertionError('run_eod_sims.py를 도는 스텝이 eod_data.yml에 없다')


def test_calendar_is_restored_before_eod_sims_run():
    """달력을 안 받으면 다음 개장일 판정이 주말 근사로 떨어진다.

    2026-12-02에 복원이 sparse 범위로 바뀌어 리터럴 파일명이 스텝에서 사라졌다 —
    범위에 드는지로 묻는다(tests/eod_restore_scope.py).
    """
    from tests.eod_restore_scope import assert_restores
    script = _eod_sim_step_script()
    calendar_file = os.path.basename(market_calendar.CALENDAR_PATH)
    assert_restores(calendar_file,
                    '다음 개장일 판정이 주말 근사로 떨어진다')
    # 복원은 심 실행보다 **앞**이어야 한다. 같은 스텝 안의 순서를 본다.
    assert script.index('cp -a _db_fetch/data/. data/') < script.index('run_eod_sims.py'), (
        '복원이 심 실행보다 뒤에 있다')
