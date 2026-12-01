# -*- coding: utf-8 -*-
"""EOD 런이 어떤 파일을 복원하는가 — 기제와 무관하게 묻는 공용 헬퍼.

2026-12-02에 `eod_data.yml`의 복원이 **손으로 적은 cp 목록**에서 sparse 범위로
바뀌었다. 그 전까지 여섯 개 테스트 모듈이 각자
`cp state_repo/data/<이름> data/`라는 **리터럴**을 단언했고, 기제를 바꾸자 13개가
전부 빨강이 됐다.

그게 오히려 다행이다. 리터럴을 단언하는 테스트의 위험은 빨강이 되는 쪽이 아니라
**조용히 공허해지는** 쪽이다 — 파일명이 바뀌거나 경로가 옮겨지면 `in` 검사가
영원히 거짓을 못 잡는다(이 레포에서 `money_*.csv`가 그 선례다).

그래서 질문을 기제에서 떼어낸다: "EOD 런이 끝난 뒤 러너의 `data/`에 이 파일이
있는가". 지금 답은 두 조건의 곱이다.

  1. 복원 스텝이 `scripts/db_data_sparse.py`로 범위를 만든다
  2. 그 범위가 이 파일을 포함한다(`db_data_sparse.keeps`)

복원 기제가 또 바뀌면 이 파일 **한 곳만** 고치면 된다.
"""
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from scripts import db_data_sparse
from src.core import clock

WF_PATH = os.path.join(os.path.dirname(__file__), '..',
                       '.github', 'workflows', 'eod_data.yml')


def eod_yml() -> str:
    with open(WF_PATH, encoding='utf-8') as f:
        return f.read()


def restore_step(wf: str | None = None) -> str:
    """심을 돌리는 스텝 본문(복원 + 실행). 못 찾으면 멈춘다 — 공허한 통과 금지."""
    wf = wf if wf is not None else eod_yml()
    m = re.search(r'Run EOD simulators.+?(?=\n      - name: )', wf, re.S)
    assert m, '[EOD] 심 실행 스텝을 못 찾았다 — 워크플로 구조가 바뀌었다'
    return m.group(0)


def uses_sparse_restore(wf: str | None = None) -> bool:
    """복원이 sparse 범위로 이뤄지는가(손으로 적은 목록이 아닌가)."""
    step = restore_step(wf)
    return ('scripts/db_data_sparse.py' in step
            and 'sparse-checkout set --no-cone --stdin' in step
            and 'cp -a _db_fetch/data/. data/' in step)


def restores(name: str, wf: str | None = None) -> bool:
    """`data/<name>`이 EOD 런에서 복원되는가.

    날짜는 운영과 같은 단일 시계로 만든다. 여기서 묻는 이름은 전부 날짜가 없는
    평범한 basename이라 결과가 날짜에 좌우되지 않지만, 날짜가 붙은 이름
    (`decisions_*` 등)을 물을 때 운영과 갈리지 않게 해 둔다.
    """
    if not uses_sparse_restore(wf):
        return False
    return db_data_sparse.keeps(name, clock.now().strftime('%Y%m%d'))


def assert_restores(name: str, why: str = '') -> None:
    """복원되지 않으면 **왜 문제인지**까지 담아 실패한다."""
    assert uses_sparse_restore(), (
        '[EOD] 복원이 sparse 범위를 쓰지 않는다 — 손으로 적은 목록으로 되돌아가면 '
        '새 상태 파일마다 "복원은 없고 배포만 하는" 자리가 다시 열린다 '
        '(심9-1 매매기록 2026-09-16, 심11 상태 09-21, DART 캐시 12-01)')
    assert restores(name), (
        f'[EOD] data/{name}이 복원 범위 밖이다'
        + (f' — {why}' if why else '')
        + '. scripts/db_data_sparse.py의 배제 목록을 확인할 것')
