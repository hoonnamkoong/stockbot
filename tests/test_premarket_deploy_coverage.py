"""premarket 잡이 만드는 `data/*` 산출물은 전부 배포 목록에 있어야 한다.

**왜 규칙으로 검사하나**: 이 레포는 "배포 목록에 빠진 파일"로 반복해 데였다
(배포 목록 vs 복원 목록, 누적 파일이 매 런 잘림, 돈 경로 손목록이 네 번 누락).
`premarket_data.yml`의 배포는 **명시적 `for f in ...` 목록**이라 새 산출물을 넣는 것을
잊으면 **런은 초록인데 파일이 db-data에 안 올라간다** — 조용히 틀린다.

그래서 손목록을 넓히지 않고 규칙을 넓힌다: 워크플로 본문에서 `-o`/`--out`/
리다이렉트로 만들어지는 `data/...` 경로와 스크립트 기본 출력 경로를 뽑아,
배포 목록이 그것을 글롭으로 덮는지 본다.

`data/premarket_buzz_*.csv`가 2026-12-08에 이 검사 없이 추가됐다면, 다음 산출물
추가 때 같은 누락이 또 생긴다.
"""
import fnmatch
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

WORKFLOW = '.github/workflows/premarket_data.yml'

# **배포하지 않는 것이 의도**인 것. 이유를 적지 않은 채 여기 넣으면 검사가 무력해진다.
INTENTIONAL_LOCAL_ONLY = {
    # 유니버스 원본(400종목). 파생물인 premarket_universe.csv가 배포된다.
    'data/premarket_universe_raw.csv',
    # KIS 액세스 토큰 캐시. **public 레포다** — 배포하면 토큰이 공개된다.
    # 아래 `test_토큰_캐시는_배포되지_않는다`가 이걸 단언으로 못박는다.
    'data/kis_token_cache.json',
}


def _body() -> str:
    assert os.path.exists(WORKFLOW), f'{WORKFLOW}가 없다'
    with open(WORKFLOW, encoding='utf-8') as f:
        return f.read()


def _deploy_globs(body: str) -> list:
    """파일 안의 **모든** 배포 목록(`for f in <경로들>; do`)을 합친다.

    이 워크플로는 잡이 둘이고 배포 대상 브랜치도 둘이다 — collect 잡은 db-data로,
    intraday 잡은 intraday-data로(원시 CSV가 100MB 한도를 넘어 gzip으로) 올린다.
    한쪽만 보면 다른 잡이 배포하는 파일을 '누락'으로 오판한다.
    """
    lists = re.findall(r'for f in ((?:data/\S+\s*)+);\s*do', body)
    assert len(lists) >= 2, (
        f'배포 목록을 {len(lists)}개만 찾았다 — 배포 방식이 바뀌었다. '
        '한쪽만 보고 판정하면 안 된다')
    return [g for one in lists for g in one.split()]


def _norm(text: str) -> str:
    """셸·파이썬 보간을 글롭 `*`로 바꾼다.

    `-o data/rt_intraday_$(date +%Y%m%d).csv`처럼 경로 중간에 `$(...)`가 끼면
    정규식이 거기서 끊겨 `data/rt_intraday_`라는 없는 경로가 나온다 — 그러면
    배포 목록에 있는데도 '누락'으로 오판한다.
    """
    text = re.sub(r'\$\([^)]*\)', '*', text)
    text = re.sub(r'\$\{\{[^}]*\}\}', '*', text)
    return re.sub(r'\$\{[^}]*\}', '*', text)


def _declared_outputs(body: str) -> set:
    """워크플로가 만든다고 선언한 `data/` 산출물 경로."""
    body = _norm(body)
    out = set()
    # -o data/x.csv  /  --out data/x.csv  /  -o=data/x.csv
    out |= set(re.findall(r'(?:-o|--out)[ =]+(data/[\w./*-]+)', body))
    # open('data/x.csv', 'w') — 인라인 파이썬이 쓰는 것
    out |= set(re.findall(r"open\(\s*'(data/[\w./*-]+)'\s*,\s*'w'", body))
    # > data/x.csv
    out |= set(re.findall(r'>\s*(data/[\w./*-]+)', body))
    return out


def _script_default_outputs(body: str) -> set:
    """`python scripts/X.py`로 불리는 스크립트가 **기본값으로** 쓰는 `data/` 경로.

    `-o`를 주지 않고 부르면 워크플로 본문만 보면 산출물이 안 보인다 — 바로
    `premarket_buzz.py`가 그 모양이다. 스크립트 소스에서 기본 경로를 찾는다.
    """
    out = set()
    for script in set(re.findall(r'python\s+(scripts/[\w./-]+\.py)', body)):
        if not os.path.exists(script):
            continue
        with open(script, encoding='utf-8') as f:
            src = f.read()
        out |= set(re.findall(r"f?'(data/[\w./{}*-]*)'", src))
    # f-string 보간(`data/premarket_buzz_{today}.csv`)을 글롭으로 바꾼다
    return {re.sub(r'\{[^}]+\}', '*', p) for p in out}


def _covered(path: str, globs: list) -> bool:
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.replace('*', '**'))
               for g in globs)


def test_배포_목록을_찾을_수_있다():
    globs = _deploy_globs(_body())
    assert len(globs) >= 4, f'배포 목록이 너무 짧다: {globs}'


def test_토큰_캐시는_배포되지_않는다():
    """public 레포다(2026-09-10 `.env.production` 6개월 노출 사고).
    `token_manager.py`가 내려놓는 액세스 토큰이 배포 목록에 들어가면 공개된다."""
    globs = _deploy_globs(_body())
    assert not _covered('data/kis_token_cache.json', globs), (
        f'KIS 토큰 캐시가 배포 목록에 걸린다 — public 레포에 토큰이 올라간다: {globs}')


@pytest.mark.parametrize('kind', ['workflow', 'script-default'])
def test_만드는_산출물은_전부_배포_목록에_있다(kind):
    body = _body()
    globs = _deploy_globs(body)
    produced = (_declared_outputs(body) if kind == 'workflow'
                else _script_default_outputs(body))
    produced = {p for p in produced if p not in INTENTIONAL_LOCAL_ONLY}
    assert produced, f'{kind} 산출물을 하나도 못 찾았다 — 추출 정규식이 죽었다'
    missing = sorted(p for p in produced if not _covered(p, globs))
    assert not missing, (
        f'{kind} 산출물이 배포 목록에 없다 — 런은 초록인데 db-data에 안 올라간다:\n'
        f'  빠진 것: {missing}\n  배포 목록: {globs}')


def test_야간_버즈_산출물이_배포된다():
    """1단계의 산출물. 이 한 줄이 빠지면 20거래일 판정을 할 수 없다."""
    globs = _deploy_globs(_body())
    assert _covered('data/premarket_buzz_20261208.csv', globs), (
        f'premarket_buzz 산출물이 배포 목록에 없다: {globs}')


# 아래 둘은 **호출부**(`python scripts/premarket_buzz.py`)에 고정한다. 파일명만 찾으면
# 주석에서 그 스크립트를 언급하는 순간 거기가 먼저 걸린다 — 2026-12-08에 실제로
# 그랬다(거래대금 축을 뺀 이유를 주석에 적었더니 `find`가 주석을 가리켜
# `continue-on-error` 검사가 엉뚱한 구간을 봤다). 문자열 검사가 설명을 금지하면
# 설명을 지우게 되므로, 검사 쪽을 좁힌다(`test_1단계는_유니버스를_바꾸지_않는다`의
# AST 전환과 같은 판단).
_INVOKE = 'python scripts/premarket_buzz.py'


def test_버즈_스텝은_NXT_수집_뒤에_있다():
    """앞에 두면 07:30에 돌아 07:30~08:50 글을 놓친다(잡은 07:20에 깬다)."""
    body = _body()
    nxt = body.find('--tr H0NXCNT0')
    buzz = body.find(_INVOKE)
    assert nxt > 0 and buzz > 0, '두 스텝 중 하나를 못 찾았다'
    assert buzz > nxt, '버즈 선별이 NXT 수집보다 앞에 있다 — 야간 창이 잘린다'


def test_버즈_스텝은_배포를_막지_않는다():
    """네이버 장애로 버즈를 못 받은 날에 이미 받아 둔 NXT 체결까지 잃으면 안 된다."""
    body = _body()
    i = body.find(_INVOKE)
    assert i > 0, '버즈 스텝 호출부를 못 찾았다'
    head = body.rfind('- name:', 0, i)
    assert 'continue-on-error: true' in body[head:i], (
        '버즈 스텝에 continue-on-error가 없다 — 실패가 배포 스텝까지 막는다')


def test_1단계는_유니버스를_바꾸지_않는다():
    """`adopted_registry`에 쓰면 실전 후보 집합이 바뀐다 — 돈 경로가 되고,
    그때는 `money_paths.py` 추가와 사람 확인이 필요하다(2단계).

    문자열이 아니라 **AST로** 본다. 주석·docstring에 그 이름을 적는 것은 설명이고
    위반이 아니다 — 문자열 검사는 설명을 금지해서 오히려 설명을 지우게 만든다.
    """
    import ast
    with open('scripts/premarket_buzz.py', encoding='utf-8') as f:
        tree = ast.parse(f.read())
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            names = {a.name for a in n.names}
            assert 'adopted_registry' not in names, (
                f'adopted_registry를 import한다({n.lineno}행) — 섀도가 아니다')
        elif isinstance(n, ast.Import):
            for a in n.names:
                assert 'adopted_registry' not in a.name, (
                    f'adopted_registry를 import한다({n.lineno}행) — 섀도가 아니다')
        elif isinstance(n, ast.Attribute) and n.attr in ('save', 'load'):
            v = n.value
            if isinstance(v, ast.Name):
                assert v.id != 'adopted_registry', (
                    f'adopted_registry.{n.attr}를 호출한다({n.lineno}행)')
