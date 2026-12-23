# -*- coding: utf-8 -*-
"""scraper.yml의 배포 재시도도 trading.yml과 같은 모양이어야 한다.

trading.yml은 이 문제를 2026-09-04에 이미 풀었다(tests/test_trading_deploy_retry.py).
push가 충돌했을 때 `git fetch --unshallow` + `git pull --rebase`로 남의 커밋 위에
얹으려 하면 두 가지가 같이 터진다:

  1. **비싸다.** db-data는 커밋이 수천 개라 unshallow가 100초대다. 2026-12-23
     09:04:59 실측 — push 거부부터 rebase 실패까지 **102초**(09:04:59 → 09:06:41).

  2. **병합 전략을 물려받지 못한다.** 이 스텝은 `alert_dedup.json`을 cp가 아니라
     `merge_alert_dedup.py`로 **병합**해서 올린다(writer가 셋이라 덮어쓰면 남의
     억제 기록이 사라진다). 그런데 그 병합은 **첫 시도 전에 한 번만** 돈다.
     재시도 경로의 rebase는 병합기를 모르므로, 경합이 생기면 바로 그 파일에서
     content conflict가 나고 `|| exit 1`로 죽는다.

2026-12-23 09:00 런이 정확히 그렇게 죽었다:

    09:04:59  ! [rejected] db-data -> db-data (fetch first)
    09:04:59  [Deploy] push 충돌 — rebase 후 재시도 (1/3)
    09:06:41  CONFLICT (content): Merge conflict in data/alert_dedup.json
    09:06:41  [Deploy] rebase 실패   ← exit 1

알림 쿨다운 파일이 알림 워크플로를 죽였다. 그날 매매는 정상이었다.

**rebase가 필요 없는 작업이다.** 이 스텝이 하는 일은 "남의 최신 상태 위에 내
파일을 얹는다"이고, 그건 다시 clone하면 그만이다 — 그러면 병합기도 재시도마다
다시 돌아 충돌이 구조적으로 사라진다.

같은 계열의 재발이다: 재시도 경로가 본 경로의 준비 단계를 안 물려받는 고장을
이 레포는 프리마켓에서 이미 2주 겪었다.
"""
import os
import re

import yaml

WF = os.path.join(os.path.dirname(__file__), '..', '.github', 'workflows',
                  'scraper.yml')


def _deploy_step_run() -> str:
    with open(WF, encoding='utf-8') as f:
        wf = yaml.safe_load(f)
    for step in wf['jobs']['scrape-and-report']['steps']:
        if (step.get('name') or '').startswith('Deploy Data to db-data'):
            return step['run']
    raise AssertionError('scraper.yml에서 Deploy Data 스텝을 못 찾았다')


def _commands(run: str) -> str:
    """주석은 뺀다 — 왜 안 쓰는지 적어 둔 문장까지 잡으면 안 된다."""
    return '\n'.join(ln for ln in run.splitlines()
                     if not ln.lstrip().startswith('#'))


def test_배포_재시도가_이력_전체를_내려받지_않는다():
    run = _commands(_deploy_step_run())
    assert '--unshallow' not in run, (
        'db-data는 커밋이 수천 개고 unshallow는 2026-12-23 실측 102초다 — '
        '충돌 시 다시 clone(depth 1)하는 쪽이 싸고 결과가 같다')
    assert '--deepen' not in run, (
        'deepen도 이력 길이에 비례한다 — 재시도는 depth 1 clone으로 한다')


def test_충돌_재시도가_rebase하지_않는다():
    """rebase는 alert_dedup.json 병합기를 모른다 — 그 파일에서 충돌사한다."""
    run = _commands(_deploy_step_run())
    assert 'rebase' not in run, (
        '재시도가 rebase를 쓰면 alert_dedup.json content conflict로 죽는다'
        '(2026-12-23 09:06:41). 다시 clone하면 병합기가 재시도마다 같이 돈다')


def test_충돌_재시도가_새로_clone한다():
    """남의 커밋 위에 얹는 방법이 rebase가 아니라 '최신을 다시 받아서 얹기'다."""
    run = _deploy_step_run()
    clones = re.findall(r'git clone .*--depth 1', run)
    assert clones, 'depth 1 clone이 없다'
    loop = run[run.index('for i in 1 2 3'):] if 'for i in 1 2 3' in run else ''
    assert loop, '재시도 루프가 없다'
    assert 'attempt' in loop or 'clone' in loop, (
        '재시도가 clone을 다시 하지 않는다 — 낡은 워킹카피 위에서 rebase하게 된다')


def test_재시도가_쿨다운_병합을_다시_거친다():
    """재시도 경로가 병합기를 물려받는지 — 이 고장의 근본 원인 자리다.

    `attempt`가 clone과 병합을 **같이** 감싸고 있어야 재시도마다 둘 다 돈다.
    병합이 함수 밖에 있으면 첫 시도에만 적용돼 2026-12-23이 그대로 재현된다.
    """
    run = _commands(_deploy_step_run())
    assert 'attempt()' in run, '배포 한 번을 통째로 감싸는 attempt()가 없다'
    body = run[run.index('attempt()'):]
    body = body[:body.index('\nfor i in 1 2 3')] if '\nfor i in 1 2 3' in body else body
    assert 'git clone' in body, 'attempt()가 clone을 품지 않는다'
    assert 'merge_alert_dedup.py' in body, (
        'attempt()가 쿨다운 병합을 품지 않는다 — 재시도 때 병합이 안 돌아 '
        'alert_dedup.json에서 충돌사한다')
