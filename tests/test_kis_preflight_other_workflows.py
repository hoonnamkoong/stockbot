# -*- coding: utf-8 -*-
"""토큰 갱신·장중 수집도 KIS에 못 닿는 러너면 새 런에 넘긴다.

2026-12-28 두 잡이 같은 날 AWS 러너에서 connect timeout으로 죽었다. 재배정은
trading.yml에만 있었다.
"""
import datetime as dt
from pathlib import Path

import pytest
import yaml

from scripts import dispatch_premarket_data as pm, gh_dispatch, kis_preflight as pf

WF_DIR = Path(__file__).resolve().parent.parent / '.github/workflows'
_HANDED = '장중 수집 재배정'
HANDOFF = "steps.preflight.outputs.handoff != 'true'"


def _wf(name):
    wf = yaml.safe_load((WF_DIR / name).read_text(encoding='utf-8'))
    return wf, wf[True]['workflow_dispatch']['inputs']   # YAML 1.1은 on을 True로 읽는다


def _steps(job):
    return {s.get('name') or s['uses'].split('@')[0]: s for s in job['steps']}


@pytest.mark.parametrize('wf,expected', [
    ('token_refresh.yml', {'kis_retry': '1'}),
    ('premarket_data.yml', {'kis_retry': '1', 'intraday_only': 'true'}),
])
def test_자기_워크플로를_받는_입력만으로_깨운다(wf, expected):
    calls = []
    assert pf.decide('0', '', workflow=wf, probe=lambda: False, log=lambda *_: None,
                     dispatch=lambda w, log=print, inputs=None: calls.append((w, inputs)) or True)
    assert calls == [(wf, expected)]
    # 선언되지 않은 입력을 보내면 GitHub이 422로 거부한다.
    assert set(expected) <= set(_wf(wf)[1])


@pytest.mark.parametrize('wf,job', [('token_refresh.yml', 'refresh'),
                                    ('premarket_data.yml', 'intraday')])
def test_배선(wf, job):
    j = _wf(wf)[0]['jobs'][job]
    assert j['permissions']['actions'] == 'write'
    steps = _steps(j)
    names = list(steps)
    pre = steps['KIS preflight']
    assert pre['id'] == 'preflight' and pre['continue-on-error'] is True
    assert pre['env']['WORKFLOW_FILE'] == wf
    assert 'inputs.kis_retry' in pre['env']['KIS_RETRY']
    assert 'GITHUB_TOKEN' in pre['env'] and 'GITHUB_OUTPUT' in pre['run']
    assert names.index('actions/checkout' if job == 'intraday' else 'Checkout Code') \
        < names.index('KIS preflight') < names.index('Install dependencies')


def test_토큰_갱신은_넘기면_알림_말고_아무것도_안_한다():
    steps = _steps(_wf('token_refresh.yml')[0]['jobs']['refresh'])
    names = list(steps)
    after = names[names.index('KIS preflight') + 1:]
    assert len(after) == 7
    for n in after:
        if n != 'Notify on failure':
            assert HANDOFF in steps[n].get('if', ''), n


def test_장중_수집은_넘겨도_이미_받은_NXT는_올린다():
    """NXT artifact는 넘기는 런에만 있다. 새 런은 collect를 안 돌아 받을 수 없다."""
    steps = _steps(_wf('premarket_data.yml')[0]['jobs']['intraday'])
    for n in ('actions/setup-python', 'Install dependencies', 'Restore universe (db-data)'):
        assert HANDOFF in steps[n].get('if', ''), n
    # 이 둘은 유니버스 복원 결과(univ)에 걸려 있어, 복원을 건너뛰면 같이 멈춘다.
    for n in ('Manage KIS Token', '장중 체결+호가 적재 (09:00~11:30)'):
        assert steps[n]['if'] == "steps.univ.outputs.ok == 'true'"
    for n in ('NXT 산출물 받기 (collect 잡에서)', '커밋 (intraday-data)'):
        assert "steps.preflight.outputs.handoff == 'true'" in steps[n]['if'], n
        assert 'always()' in steps[n]['if']


def test_넘겨받은_런은_장중_수집만_돈다():
    wf, _ = _wf('premarket_data.yml')
    assert "github.event.inputs.intraday_only != 'true'" in wf['jobs']['collect']['if']
    cond = wf['jobs']['intraday']['if']
    # 건너뛴 collect 뒤에서도 돌려면 상태 함수가 있어야 한다.
    assert '!cancelled()' in cond and "inputs.intraday_only == 'true'" in cond
    # 평소 런은 예전처럼 collect 성공 + 개장일이어야 한다.
    assert "needs.collect.result == 'success' && needs.collect.outputs.open == 'true'" in cond
    assert pm.HANDOFF_TITLE == _HANDED and _HANDED in wf['run-name'] and 'intraday_only' in wf['run-name']


def _run(hhmm, conclusion, title='Premarket Data Collection', status='completed'):
    h, m = hhmm
    at = dt.datetime(2026, 12, 28, h, m, tzinfo=pm._KST).astimezone(dt.timezone.utc)
    return {'created_at': at.strftime('%Y-%m-%dT%H:%M:%SZ'), 'status': status,
            'conclusion': conclusion, 'title': title}


@pytest.mark.parametrize('runs,expected', [
    # 넘긴 런(초록) + 넘겨받은 런 실패 → 다시 깨워야 한다
    ([_run((7, 20), 'success'), _run((8, 52), 'failure', _HANDED + ' 1')], 'dispatched'),
    # 넘겨받은 런 성공·진행 중 → 생략
    ([_run((7, 20), 'success'), _run((8, 52), 'success', _HANDED + ' 1')], 'skipped'),
    ([_run((7, 20), 'success'), _run((8, 52), None, _HANDED + ' 1', 'in_progress')], 'skipped'),
    # 두 번 넘긴 뒤 마지막이 실패
    ([_run((7, 20), 'success'), _run((8, 52), 'success', _HANDED + ' 1'),
      _run((8, 55), 'failure', _HANDED + ' 2')], 'dispatched'),
    # 넘긴 적 없으면 예전 그대로
    ([_run((7, 20), 'success')], 'skipped'),
    ([_run((7, 20), 'failure')], 'dispatched'),
])
def test_넘긴_런의_초록을_완료로_읽지_않는다(monkeypatch, runs, expected):
    monkeypatch.setattr(gh_dispatch, 'list_runs', lambda *a, **k: runs)
    monkeypatch.setattr(gh_dispatch, 'dispatch', lambda *a, **k: True)
    now = dt.datetime(2026, 12, 28, 9, 30, tzinfo=pm._KST)
    assert pm.dispatch_premarket_data(now, log=lambda *_: None) == expected


def test_런_목록이_제목을_준다(monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'x')
    monkeypatch.setattr(gh_dispatch, '_get_json', lambda *a: {'workflow_runs': [
        {'created_at': '2026-12-28T00:00:00Z', 'status': 'completed',
         'conclusion': 'success', 'display_title': 'T'}]})
    assert gh_dispatch.list_runs('x.yml')[0]['title'] == 'T'
