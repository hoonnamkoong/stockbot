# -*- coding: utf-8 -*-
"""PR '배포 후 검증 지점' 게이트.

"고쳤다"의 근거가 *코드를 바꿨다*이지 *다음 런에서 실제로 통과했다*가 아니었던
사례가 2026-08-30 하루에 둘 나왔다(PR #60의 프리마켓 격리 누락, 같은 PR의
감지기 배치 오류). 초록 런은 의도한 경로를 탔다는 증거가 아니다.
"""
from scripts.check_pr_checklist import check

FILLED = """## 무엇을 왜
설명

## 배포 후 검증 지점

| 언제 | 어디서 | 무엇이 보이면 고쳐진 것인가 |
|---|---|---|
| 오늘 07:20 KST | premarket_data 런 로그 | `[Deploy] push 성공` |

## 검증
테스트 통과
"""

EMPTY = FILLED.replace(
    '| 오늘 07:20 KST | premarket_data 런 로그 | `[Deploy] push 성공` |', '|  |  |  |')


def test_채워져_있으면_통과():
    assert check(FILLED) is None


def test_빈_표는_막는다():
    assert '비어 있다' in check(EMPTY)


def test_절이_아예_없으면_막는다():
    assert '없다' in check('## 무엇을 왜\n설명')


def test_본문이_비면_막는다():
    assert check('') is not None


def test_템플릿_안내문만으로는_통과_못한다():
    """<!-- --> 주석은 템플릿 문구지 사람이 쓴 내용이 아니다."""
    body = ('## 배포 후 검증 지점\n\n<!-- | 언제 | 어디서 | 무엇 |\n'
            '|---|---|---| -->\n\n|  |  |  |\n')
    assert check(body) is not None


def test_이유를_적으면_빠져나갈_수_있다():
    """못 적을 이유가 있는 변경도 있다. 모른다고 적는 게 모르는 채 두는 것보다 낫다."""
    assert check('## 무엇을 왜\n오타 수정\n\n검증 지점 없음: 주석만 고쳤다') is None


def test_이유_없는_빠져나가기는_막는다():
    assert check('검증 지점 없음:\n') is not None


# ── 돈 경로를 보는 게이트 ─────────────────────────────────────────────
# 프로젝트 규칙의 절대 금지 항목 — "돈 경로 변경을 사용자 확인 없이 병합하지
# 않는다" — 을 **강제하는 장치가 2026-12-02까지 하나도 없었다.** main에 브랜치
# 보호가 없고 rulesets가 [], CODEOWNERS도 없었다. 그리고 이 게이트는 PR 본문만
# 보고 **변경 경로를 보지 않았다**: 돈 경로를 고치는 PR과 오타 PR이 같은 모양이었다.
import os

from scripts.check_pr_checklist import check_money_paths, MONEY_ACK
from scripts.money_paths import MONEY_PATHS, touched

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def test_목록이_비면_게이트가_아무것도_안_지킨다():
    assert len(MONEY_PATHS) >= 10, '목록이 줄어들었다 — 게이트가 비어 간다'


def test_목록의_모든_항목이_실재한다():
    """이름이 바뀌면 그 항목은 **조용히** 아무것도 안 잡는다. 글롭이 아닌 항목은
    파일로 확인할 수 있고, 확인할 수 있으면 확인한다."""
    missing = [p for p in MONEY_PATHS
               if '*' not in p and not os.path.exists(os.path.join(ROOT, p))]
    assert not missing, f'목록에 있는데 실재하지 않는다(이름이 바뀌었나): {missing}'


def test_게이트_자신이_목록에_있다():
    """게이트를 무력화하는 변경이 게이트를 통과하면 안 된다."""
    for p in ('scripts/money_paths.py', 'scripts/check_pr_checklist.py',
              '.github/workflows/pr_checklist.yml'):
        assert p in MONEY_PATHS, f'{p}가 자기 자신을 지키지 않는다'


def test_돈_경로를_건드리면_확인_줄을_요구한다():
    changed = ['src/pipeline/workers/program_trader.py', 'README.md']
    assert touched(changed) == ['src/pipeline/workers/program_trader.py']
    problem = check_money_paths(changed, '## 무엇을 왜\n설명')
    assert problem and 'program_trader' in problem, (
        '돈 경로가 바뀌었는데 통과시켰다 — 무엇이 걸렸는지도 알려줘야 한다')


def test_확인_줄에_이유가_있으면_통과():
    body = f'## 무엇을 왜\n설명\n\n{MONEY_ACK} 사이징 분모를 실잔고로 바꿨다. 사장님 판정 받음'
    assert check_money_paths(['src/trade/balance.py'], body) is None


def test_확인_줄만_있고_이유가_없으면_막는다():
    assert check_money_paths(['src/trade/balance.py'], f'{MONEY_ACK}\n') is not None


def test_돈_경로가_아니면_확인_줄이_필요없다():
    assert check_money_paths(['README.md', 'docs/x.md'], '## 무엇을 왜\n오타') is None


def test_역슬래시_경로도_잡는다():
    """윈도우에서 목록을 만들면 `git diff`가 아니라 셸이 경로를 줄 수 있다."""
    assert touched([r'src\trade\pending.py']) == ['src/trade/pending.py']


def test_워크플로가_변경_목록을_실제로_넘긴다():
    """스크립트가 목록을 받을 준비만 되고 워크플로가 안 넘기면, 게이트는 **항상
    빈 목록**을 보고 전부 통과시킨다 — 있는데 없는 것과 같다."""
    import yaml
    with open(os.path.join(ROOT, '.github', 'workflows', 'pr_checklist.yml'),
              encoding='utf-8') as f:
        doc = yaml.safe_load(f)
    steps = [s for j in doc['jobs'].values() for s in j['steps']]
    src = '\n'.join(s.get('run', '') for s in steps)
    env = {k: str(v) for s in steps for k, v in (s.get('env') or {}).items()}
    assert 'PR_FILES' in env or 'PR_FILES' in src, \
        '변경 파일 목록을 스크립트에 넘기지 않는다'
    assert 'git diff' in src, '변경 목록을 구하는 줄이 없다'


def test_diff_전에_base_커밋을_확보한다():
    """`git diff "$BASE"`는 그 커밋이 로컬에 있어야 된다. 얕은 클론에는 없다.

    확보하는 길이 둘이다 — `fetch-depth: 0`(전체 이력)이나 그 두 SHA만 받는
    `git fetch --depth=1`. **전자는 이 잡을 6~8초에서 1분 8초로 만들었다**
    (2026-12-02 실측). 그래서 어느 쪽인지는 묻지 않고 **둘 중 하나는 있는지**만
    묻는다. 없으면 diff가 실패하고, 목록이 비면 돈 경로 검사가 조용히 전부 통과한다.
    """
    import yaml
    with open(os.path.join(ROOT, '.github', 'workflows', 'pr_checklist.yml'),
              encoding='utf-8') as f:
        doc = yaml.safe_load(f)
    steps = [s for j in doc['jobs'].values() for s in j['steps']]
    src = '\n'.join(s.get('run', '') for s in steps)

    co = [s for s in steps if 'checkout' in str(s.get('uses', ''))]
    full_history = bool(co) and str((co[0].get('with') or {}).get('fetch-depth')) == '0'

    # fetch가 diff보다 앞이어야 한다. 뒤에 있으면 받기 전에 비교한다.
    # 주석을 먼저 걷어낸다 — 설명 줄에도 `git diff`가 적혀 있어서 그대로 세면
    # 순서 판정이 틀린다(이 테스트를 쓰면서 실제로 걸렸다).
    lines = [ln for ln in src.split('\n') if not ln.lstrip().startswith('#')]
    fetch_at = next((i for i, ln in enumerate(lines)
                     if 'git fetch' in ln and '$BASE' in ln), None)
    diff_at = next((i for i, ln in enumerate(lines) if 'git diff' in ln), None)
    narrow = fetch_at is not None and diff_at is not None and fetch_at < diff_at

    assert full_history or narrow, (
        'base 커밋을 확보하는 줄이 없다 — `fetch-depth: 0`이거나 '
        '`git diff` **앞에** `$BASE`를 받는 `git fetch`여야 한다')

    if narrow:
        # 좁게 받았으면 실패를 삼키면 안 된다. 받지 못한 채 diff로 가면 목록이
        # 비고 게이트가 전부 통과한다.
        #
        # 단언을 **그 fetch 자신의 `||` 블록**에 묶는다. 처음엔 "뒤 한두 줄에
        # `exit 1`이 있는가"로 썼는데, `|| true`로 바꿔도 **뒤따르는 `git diff`
        # 블록의 `exit 1`을 보고 통과**했다(음성 검사에서 잡혔다). 거짓 초록이다.
        assert '|| {' in lines[fetch_at], (
            'fetch가 자기 실패를 처리하는 블록을 열지 않는다 — `|| true` 같은 '
            'fail-open이면 받지 못해도 그냥 진행한다')
        assert 'exit 1' in lines[fetch_at + 1], (
            'fetch 실패 블록이 멈추지 않는다 — 받지 못하면 게이트가 조용히 열린다')
