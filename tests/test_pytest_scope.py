"""맨 `pytest`와 CI의 `pytest tests/`가 같은 것을 돌아야 한다.

2026-12-03까지 둘이 갈라져 있었다. CI는 `tests/`를 명시해 초록이었고, 레포
루트에서 맨 `pytest`를 치면 `scratch/`·`scripts/`의 `test_*.py`(import 시점에
`sys.exit(1)`)에서 **수집이 INTERNALERROR로 죽었다**. 테스트가 실패하는 것보다
나쁘다 — 실패는 보이지만 "한 개도 안 돌았다"는 초록처럼 보인다.

`pytest.ini`의 `testpaths`로 맞췄고, 이 파일은 그 둘이 다시 갈라지는 것을 막는다.
설정만 검사하는 것이 아니라 **CI 워크플로가 실제로 넘기는 인자**와 대조한다 —
한쪽만 바꾸면 여기서 걸린다.
"""

import configparser
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
INI = os.path.join(ROOT, 'pytest.ini')
WORKFLOW = os.path.join(ROOT, '.github', 'workflows', 'tests.yml')


def _configured_testpaths():
    cp = configparser.ConfigParser()
    cp.read(INI, encoding='utf-8')
    assert cp.has_section('pytest'), f'{INI}에 [pytest] 절이 없다'
    raw = cp.get('pytest', 'testpaths', fallback=None)
    assert raw, (
        'pytest.ini에 testpaths가 없다. 없으면 맨 `pytest`가 레포 전체를 긁어 '
        '수집 단계에서 죽는다 — 그 파일의 주석을 읽을 것.'
    )
    return raw.split()


def _ci_pytest_args():
    """CI가 pytest에 넘기는 **경로 인자**를 뽑는다(옵션 플래그는 뺀다)."""
    with open(WORKFLOW, encoding='utf-8') as f:
        src = f.read()
    m = re.search(r'python -m pytest([^\n]*)', src)
    assert m, f'{WORKFLOW}에서 pytest 호출 줄을 찾지 못했다'
    return [tok.rstrip('/') for tok in m.group(1).split() if not tok.startswith('-')]


def test_설정_수집범위가_CI_인자와_같다():
    configured = [p.rstrip('/') for p in _configured_testpaths()]
    ci = _ci_pytest_args()
    assert configured == ci, (
        f'pytest.ini testpaths={configured} vs CI 인자={ci} — 갈라졌다. '
        '한쪽만 바꾸면 "로컬에서는 되는데 CI에서는 안 돈다"(또는 그 반대)가 된다.'
    )


def test_수집범위가_실재하는_디렉터리다():
    for p in _configured_testpaths():
        path = os.path.join(ROOT, p)
        assert os.path.isdir(path), (
            f'testpaths의 {p}가 디렉터리가 아니다. 이름을 잘못 적으면 pytest가 '
            '0건을 수집하고 **exit 5**가 아니라 조용히 끝날 수 있다.'
        )


def test_수집범위_밖의_test_파일들이_아직_거기_있다():
    """이 가드가 왜 필요한지를 기록해 두는 테스트.

    `scratch/`·`scripts/`에 테스트가 아닌 `test_*.py`가 남아 있는 동안에는
    `testpaths`를 지우면 수집이 죽는다. 그 파일들이 전부 사라지거나 이름이
    바뀌면 이 테스트가 실패하고, 그때 비로소 `testpaths`를 뺄지 다시 판단하면
    된다 — "이제 안 위험하다"를 사람의 기억이 아니라 여기서 알게 한다.
    """
    strays = []
    for d in ('scratch', 'scripts'):
        dirpath = os.path.join(ROOT, d)
        if not os.path.isdir(dirpath):
            continue
        strays += [f'{d}/{f}' for f in os.listdir(dirpath)
                   if f.startswith('test_') and f.endswith('.py')]
    assert strays, (
        '수집 범위 밖의 test_*.py가 하나도 없다 — pytest.ini의 testpaths가 '
        '이제 불필요할 수 있다. 지울지 판단하고 이 테스트도 같이 정리할 것.'
    )
