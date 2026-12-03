"""돈 경로 게이트 목록은 **열거**다 — 그래서 빠진 것을 테스트가 찾아야 한다.

`scripts/money_paths.py`의 목록은 손으로 유지한다. 그 파일 자신이 그 한계를
적어 두었지만("거기 없는 새 돈 경로는 안 걸린다"), 적어 두는 것으로는 안 걸린다.
2026-12-04에 실제로 둘이 빠져 있었다:

  - `src/trade/shadow.py` — `is_shadow()`가 **실주문이냐 그림자냐의 유일한 판정**이다.
    뒤집히면 폰 런 전부가 실주문이 되는데, 그 변경이 확인 줄 없이 병합됐을 것이다.
  - `src/trade_executor.py` — 예약 주문을 `/api/trade/order`로 실제로 POST한다
    (`notifier.py`가 장중마다 `main()`을 부른다). 원장 락·pending·realized_pnl을
    하나도 거치지 않는다.

둘 다 "목록을 넓히는 기준"(그 파일이 틀리면 실제 돈이 잘못 움직이는가)에 명백히
들어가는데도 빠져 있었다. 사람이 목록을 읽어 알아차리길 기대하는 구조였다.

여기서는 **코드에서 거꾸로 찾는다**: 실주문 엔드포인트나 KIS 주문 TR ID를 아는
파이썬 파일은 전부 목록에 있어야 한다. 넓은 쪽으로 틀린다 — 돈 경로에서는 그 비대칭이
맞다(`money_paths.py` 모듈 docstring과 같은 판단). 엔드포인트를 docstring에서만
언급하는 파일도 걸리지만, 그런 파일은 돈 경로에 충분히 가까워서 PR에 한 줄 적게
하는 쪽이 옳다.
"""

import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

from money_paths import MONEY_PATHS, touched  # noqa: E402

# 실주문을 낼 수 있는 코드만 아는 문자열. 둘 다 "주문이 실제로 나가는 문"이다.
#   - `api/trade/order`  : 신규 주문의 유일한 TS 라우트
#   - TTTC08xxU          : KIS 주문 TR ID(매수·매도·취소). 파이썬이 직접 부르는 경로
ORDER_MARKERS = ('api/trade/order', 'TTTC0802U', 'TTTC0801U', 'TTTC0803U')

# 테스트는 주문을 내지 않는다 — 마커를 들고 있어도 돈 경로가 아니다.
# `_legacy_backups`·`.bak`은 죽은 사본이라 실행 경로에 없다.
SKIP_DIRS = ('tests', '_legacy_backups', '.next', 'node_modules', '__pycache__')


def _run_gate(pr_files: str, body: str):
    """게이트를 실제로 돌린다.

    `encoding='utf-8'`을 명시하는 이유: 게이트는 한글을 UTF-8로 찍는데, 윈도우에서
    `text=True`만 쓰면 로케일(cp949)로 디코드하다 UnicodeDecodeError가 난다.
    CI(ubuntu, UTF-8)에서는 통과하고 **로컬에서만 깨지는** 모양이 되고, 그 어긋남은
    2026-12-03에 pytest 수집 범위에서 이미 한 번 겪었다. 자식에게도
    `PYTHONIOENCODING`을 준다.
    """
    env = dict(os.environ, PR_BODY=body, PR_FILES=pr_files, PYTHONIOENCODING='utf-8')
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'scripts', 'check_pr_checklist.py')],
        env=env, capture_output=True, text=True, encoding='utf-8', errors='replace',
    )


# 게이트의 본문 검사를 통과하는 최소 본문 — 여기서 재는 것은 돈 경로 판정뿐이다.
_OK_BODY = ('## 배포 후 검증 지점\n\n| 언제 | 무엇을 | 기대 |\n'
            '|---|---|---|\n| 지금 | 이 테스트 | 통과 |\n')


def _python_files_with_order_markers():
    found = []
    for base in ('src', 'scripts'):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, base)):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if not name.endswith('.py'):
                    continue
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, ROOT).replace('\\', '/')
                try:
                    with open(full, encoding='utf-8') as f:
                        text = f.read()
                except (UnicodeDecodeError, OSError):
                    continue
                if any(m in text for m in ORDER_MARKERS):
                    found.append(rel)
    return sorted(found)


def test_주문_엔드포인트를_아는_파이썬은_전부_돈_경로_목록에_있다():
    files = _python_files_with_order_markers()
    assert files, (
        '주문 마커를 든 파이썬 파일이 0건이다 — 마커가 낡았거나 스캔이 깨졌다. '
        f'마커: {ORDER_MARKERS}. 0건을 통과로 읽으면 이 가드가 없는 것과 같다.'
    )
    missing = [f for f in files if not touched([f])]
    assert not missing, (
        '실주문 엔드포인트를 아는 파이썬 파일이 돈 경로 목록에 없다: '
        + ' · '.join(missing)
        + '\nscripts/money_paths.py의 MONEY_PATHS에 추가할 것. 거기 없으면 그 파일을 '
          '바꾸는 PR이 `돈 경로 변경:` 확인 줄 없이 병합된다.'
    )


def test_목록의_모든_항목이_실재한다():
    """실재하지 않는 항목은 **조용히 아무것도 지키지 않는다.**

    `portfolio_virtual.json` 삭제 때 겪었다 — 목록에 고아가 남으면 그 자리를
    지키고 있다고 착각한다.
    """
    import glob
    ghosts = []
    for pat in MONEY_PATHS:
        if not glob.glob(os.path.join(ROOT, pat)):
            ghosts.append(pat)
    assert not ghosts, (
        '돈 경로 목록에 실재하지 않는 항목이 있다: ' + ' · '.join(ghosts)
        + '\n파일을 지웠으면 목록에서도 빼고, 이름이 바뀌었으면 고칠 것. '
          '고아 항목은 아무것도 지키지 않으면서 지키는 것처럼 보인다.'
    )


def test_게이트_자신이_목록에_있다():
    """게이트를 무력화하는 변경이 게이트를 통과하면 안 된다."""
    for own in ('scripts/money_paths.py',
                'scripts/check_pr_checklist.py',
                '.github/workflows/pr_checklist.yml'):
        assert touched([own]), f'{own}이 자기 목록에 없다'


def test_변경목록이_비면_게이트가_막는다():
    """fail-open이었던 자리. 2026-12-04까지 `return 0`이었다.

    주석이 "검사를 안 한 것이지 통과한 것이 아니다"라고 적어 두고 코드가
    통과시켰다. 되돌아가면 여기서 걸린다.
    """
    rc = _run_gate('', _OK_BODY)
    assert rc.returncode == 1, (
        'PR_FILES가 비었는데 게이트가 통과시켰다(rc=%s). 검사를 못 한 것은 '
        '통과가 아니다.\nstdout: %s' % (rc.returncode, rc.stdout)
    )


def test_돈_경로가_걸리면_확인줄을_요구한다():
    """목록에 새로 넣은 두 파일로 실제 판정을 확인한다 — 추가가 효력이 있나."""
    for path in ('src/trade/shadow.py', 'src/trade_executor.py'):
        rc = _run_gate(path, _OK_BODY)
        assert rc.returncode == 1, (
            f'{path}를 바꿨는데 확인 줄 없이 통과했다(rc={rc.returncode}).'
            f'\nstdout: {rc.stdout}'
        )
        assert '돈 경로 변경:' in rc.stdout, (
            f'{path}에 대해 게이트가 요구한 것이 `돈 경로 변경:`이 아니다.'
            f'\nstdout: {rc.stdout}'
        )
