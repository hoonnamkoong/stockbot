"""CI의 `node --test` 글롭이 TS 테스트를 **전부** 덮는지 검사한다.

`node --test`는 글롭이 0개를 맞춰도 **exit 0**이다. 그래서 테스트 파일을 글롭
밖으로 옮기면 그 테스트들이 조용히 사라지고, 룰셋의 필수 상태검사는 초록으로
남는다. "실패"가 아니라 "안 돌았다"가 되는데 둘은 로그에서 같은 모양이다.

2026-12-03에 pytest 쪽에서 같은 부류를 고쳤다(`pytest.ini`의 `testpaths` —
맨 `pytest`가 레포 전체를 긁어 수집 단계에서 죽던 것). 이쪽은 짝이다.

고치는 방식도 같다: **코드에서 거꾸로 찾는다.** 워크플로가 실제로 넘기는 글롭을
파싱해, 추적되는 `*.test.ts`가 전부 그중 하나에 걸리는지 본다. 워크플로에
하한 숫자를 박지 않는 이유 — 숫자는 사람이 유지해야 하고, 유지되지 않으면
그 자체가 또 하나의 조용한 거짓이 된다.
"""

import fnmatch
import os
import re
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
WORKFLOW = os.path.join(ROOT, '.github', 'workflows', 'tests.yml')


def _ci_globs():
    """워크플로의 `node --test` **실행** 줄에서 글롭 인자만 뽑는다.

    `run:`을 요구하는 이유: 같은 워크플로에 `name: node --test`(잡 이름)가 먼저
    나와서, 그냥 `node --test`를 찾으면 인자가 0개인 그 줄을 집는다. 처음 쓸 때
    실제로 그렇게 걸렸다 — 가드가 자기 입력을 잘못 읽으면 가드가 아니다.
    """
    with open(WORKFLOW, encoding='utf-8') as f:
        src = f.read()
    m = re.search(r'run:\s*node --test([^\n]*)', src)
    assert m, f'{WORKFLOW}에서 `run: node --test` 줄을 찾지 못했다'
    return [tok.strip('"\'') for tok in m.group(1).split() if not tok.startswith('-')]


def _tracked_ts_tests():
    """git이 추적하는 `*.test.ts`. 추적 안 되는 건 CI에 존재하지 않는다."""
    out = subprocess.check_output(
        ['git', 'ls-files', '*.test.ts'], cwd=ROOT, text=True, encoding='utf-8',
    )
    return sorted(ln.strip() for ln in out.splitlines() if ln.strip())


def _matches(path: str, glob: str) -> bool:
    """`node --test`의 `**`는 디렉터리 경계를 넘는다 — fnmatch의 `*`도 `/`를 먹으므로
    `**`를 `*`로 접어 같은 판정을 만든다. 넓은 쪽으로 틀린다."""
    return fnmatch.fnmatch(path, glob.replace('**/', '*').replace('**', '*'))


def test_CI_글롭이_추적되는_TS_테스트를_전부_덮는다():
    globs = _ci_globs()
    assert globs, 'CI의 `node --test`에 글롭 인자가 없다 — 패턴 없이 돌면 범위가 불명확하다'
    tests = _tracked_ts_tests()
    assert tests, (
        '추적되는 `*.test.ts`가 0건이다 — 스캔이 깨졌거나 테스트가 전부 사라졌다. '
        '0건을 통과로 읽으면 이 가드가 없는 것과 같다.'
    )
    uncovered = [t for t in tests if not any(_matches(t, g) for g in globs)]
    assert not uncovered, (
        f'CI 글롭 {globs}이 덮지 않는 TS 테스트가 있다: ' + ' · '.join(uncovered)
        + '\n`node --test`는 글롭이 0개를 맞춰도 exit 0이다 — 이 파일들은 '
          '**안 돌면서 CI는 초록**이 된다. tests.yml의 글롭을 넓히거나 파일을 '
          '글롭 안으로 옮길 것.'
    )


def test_글롭이_한_파일도_안_덮으면_실패한다():
    """위 테스트의 반대 방향 — 글롭 자체가 아무것도 안 맞추는 상황을 잡는다.

    `node --test`가 그 경우에도 exit 0이므로, 글롭이 유효한지는 여기서만 드러난다.
    """
    globs = _ci_globs()
    tests = _tracked_ts_tests()
    for g in globs:
        hit = [t for t in tests if _matches(t, g)]
        assert hit, (
            f'CI 글롭 `{g}`이 추적되는 테스트를 하나도 안 맞춘다. '
            '죽은 글롭은 범위를 넓혀 주는 것처럼 보이면서 아무것도 하지 않는다 — '
            '쓰지 않으면 지우고, 쓸 생각이면 그 자리에 파일을 둘 것.'
        )
