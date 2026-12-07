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

여기서는 **코드에서 거꾸로 찾는다**. 규칙이 넷이다:

  1. 실주문 엔드포인트나 KIS 주문 TR ID를 아는 파이썬 파일
  2. `run_program_trading`을 AST로 **호출**하는 파이썬 파일 (2026-12-07 추가)
  3. 심 `get_universe` 본문에서 import하는 `src.*` 모듈 (2026-12-07 추가)
  4. `TradeEngineWorker.run()`에 후보 목록을 건네는 Worker (2026-12-08 추가)

3·4는 "주문을 내는 코드"가 아니라 **"주문 대상을 정하는 코드"**를 잡는다. 그 둘이
빠져 있던 동안, 후보 목록이 틀리면 실주문이 다른 종목에 나가는데도 게이트가
오타 PR과 같은 모양으로 지나갔다.

2번이 없어서 호출부 두 곳이 둘 다 목록 밖이었다 — 주문은 그 함수 안쪽에서
나가므로 1번에 안 걸린다. C1(`trading_cycle.py`)은 매일 주문을 내는 경로이고
파리티 배선이 거기 있는데도 무방비였다. 넓은 쪽으로 틀린다 — 돈 경로에서는 그 비대칭이
맞다(`money_paths.py` 모듈 docstring과 같은 판단). 엔드포인트를 docstring에서만
언급하는 파일도 걸리지만, 그런 파일은 돈 경로에 충분히 가까워서 PR에 한 줄 적게
하는 쪽이 옳다.
"""

import ast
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
    for path in ('src/trade/shadow.py', 'src/trade_executor.py',
                 # 2026-12-07 추가분. 등재했다고 게이트가 막는 것은 아니다 —
                 # fnmatch 패턴이 실제로 그 경로를 잡는지 여기서 확인한다.
                 'src/pipeline/trading_cycle.py',
                 'src/pipeline/workers/trade_engine.py'):
        rc = _run_gate(path, _OK_BODY)
        assert rc.returncode == 1, (
            f'{path}를 바꿨는데 확인 줄 없이 통과했다(rc={rc.returncode}).'
            f'\nstdout: {rc.stdout}'
        )
        assert '돈 경로 변경:' in rc.stdout, (
            f'{path}에 대해 게이트가 요구한 것이 `돈 경로 변경:`이 아니다.'
            f'\nstdout: {rc.stdout}'
        )


# ── 두 번째 되유도 규칙: 프로그램 매매를 *호출*하는 파일 ──
#
# 첫 규칙(위 ORDER_MARKERS)은 "실주문 엔드포인트를 아는 파일"만 잡는다. 그래서
# 2026-12-07에 **호출부 두 곳이 둘 다 목록 밖**인 것이 드러났다. 둘 다
# `run_program_trading`을 부르는데 주문 엔드포인트 문자열은 모르기 때문이다 —
# 주문은 그 함수 안쪽(program_trader.py)에서 나간다.
#
#   - src/pipeline/trading_cycle.py  : C1 호출부. 파리티 배선이 여기 있다
#                                      (universe_override · price_override)
#   - src/pipeline/workers/trade_engine.py : C3 호출부. fetch_prices · _enrich_universe
#
# C1은 **실제로 매일 주문을 내는 경로**다. 그 배선을 지우는 PR이 확인 줄 없이
# 통과했다(PR #193이 실제로 그렇게 통과했고, 제가 자발적으로 적었을 뿐이다).
#
# 규칙을 넓히는 쪽을 골랐다. 두 파일을 손으로 넣으면 **세 번째 호출부가 생길 때
# 또 놓친다** — 목록을 손으로 유지하는 것이 이미 두 번 실패했다(2026-12-04에
# shadow.py·trade_executor.py, 12-07에 이 둘).
PROGRAM_ENTRY = 'run_program_trading'


def _python_files_calling(func_name: str) -> list:
    """`func_name`을 **호출**하는 파이썬 파일(AST 기준).

    문자열 검색이 아니라 AST인 이유: `program_trader.py`는 그 함수를 *정의*하고
    독스트링에서 `run_program_trading()`으로 여러 번 언급하며,
    `src/data/buzz_baseline.py`는 주석에서 백틱으로 언급한다. 문자열로 잡으면
    둘이 다 걸리고, 그러면 "언급하면 돈 경로"가 되어 규칙이 의미를 잃는다.
    AST는 `ast.Call`만 보므로 주석·독스트링·`def`는 애초에 안 들어온다.
    """
    hits = []
    for base in ('src', 'scripts'):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, base)):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if not name.endswith('.py'):
                    continue
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, ROOT).replace(os.sep, '/')
                try:
                    with open(full, encoding='utf-8') as f:
                        tree = ast.parse(f.read())
                except (SyntaxError, UnicodeDecodeError, OSError):
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    fn = node.func
                    called = getattr(fn, 'id', None) or getattr(fn, 'attr', None)
                    if called == func_name:
                        hits.append(rel)
                        break
    return sorted(set(hits))


def test_프로그램_매매를_부르는_파이썬은_전부_돈_경로_목록에_있다():
    files = _python_files_calling(PROGRAM_ENTRY)
    assert files, (
        f'{PROGRAM_ENTRY}를 호출하는 파일이 0건이다 — 함수 이름이 바뀌었거나 AST '
        '스캔이 깨졌다. 0건을 통과로 읽으면 이 가드가 없는 것과 같다.'
    )
    missing = [f for f in files if not touched([f])]
    assert not missing, (
        f'{PROGRAM_ENTRY}(실주문)을 호출하는데 돈 경로 목록에 없다: '
        + ' · '.join(missing)
        + '\nscripts/money_paths.py의 MONEY_PATHS에 추가할 것. 주문은 그 함수 '
          '안쪽에서 나가므로 엔드포인트 문자열 규칙에는 안 걸린다.'
    )


# ── 되유도 규칙 3: 심 `get_universe`가 쓰는 유니버스 원천 (2026-12-07 추가) ──
#
# 실전 경로(`program_trader._resolve_candidates`)는 심의 `get_universe()`가
# 돌려준 목록을 **그대로 후보로 쓴다.** 그 목록이 틀리면 실주문이 다른 종목에
# 나간다. 그런데 그 원천 파일들은 주문 엔드포인트도 TR ID도 모르고
# `run_program_trading`도 안 불러서 **규칙 1·2에 둘 다 안 걸렸다.**
#
# 이 규칙을 넣으면서 `market_cap_universe` 하나를 찾으러 갔다가
# `kis_data_provider`까지 둘을 찾았다 — 손으로는 전자만 보고 있었다. 그게
# 목록을 손으로 넓히는 대신 규칙을 넓히는 이유다.

def _modules_imported_in_sim_get_universe() -> list:
    """심의 `get_universe` 본문에서 import하는 `src.*` 모듈의 파일 경로.

    심들은 이 import를 **메서드 안에** 둔다(지연 import). 그래서 모듈 최상단만
    보면 안 걸리고, 거꾸로 파일 전체의 import를 보면 `get_universe`와 무관한
    모듈까지 걸려 규칙이 의미를 잃는다. `get_universe` 본문으로 한정한다.
    """
    sim_dir = os.path.join(ROOT, 'src', 'strategy', 'simulators')
    out = set()
    for name in sorted(os.listdir(sim_dir)):
        if not name.endswith('.py'):
            continue
        try:
            with open(os.path.join(sim_dir, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.FunctionDef) and node.name == 'get_universe'):
                continue
            for n in ast.walk(node):
                mod = None
                if isinstance(n, ast.ImportFrom) and n.module:
                    mod = n.module
                elif isinstance(n, ast.Import):
                    mod = n.names[0].name
                if mod and mod.startswith('src.'):
                    out.add(mod.replace('.', '/') + '.py')
    return sorted(out)


def test_심_유니버스_원천은_전부_돈_경로_목록에_있다():
    files = _modules_imported_in_sim_get_universe()
    assert files, (
        '심 get_universe 안에서 import하는 src 모듈이 0건이다 — 심들이 지연 '
        'import를 안 쓰게 바뀌었거나 AST 스캔이 깨졌다. 0건을 통과로 읽으면 '
        '이 가드가 없는 것과 같다.'
    )
    missing = [f for f in files if not touched([f])]
    assert not missing, (
        '심 get_universe가 쓰는 유니버스 원천인데 돈 경로 목록에 없다: '
        + ' · '.join(missing)
        + '\n실전 경로가 이 목록을 그대로 후보로 쓰므로, 틀리면 실주문이 다른 '
          '종목에 나간다. 주문 엔드포인트도 run_program_trading도 안 거치므로 '
          '다른 두 규칙에는 걸리지 않는다.'
    )


# ── 되유도 규칙 4: 실전 후보 목록을 생산·변형하는 Worker (2026-12-08 추가) ──
#
# `trade_engine.run()`은 넘겨받은 `stocks`를 `candidates`로 만들어
# `run_program_trading`에 그대로 준다. 그래서 **그 목록을 만들어 건네는 Worker가
# 틀리면 실주문이 다른 종목에 나간다** — 규칙 3이 심 `get_universe`에 대해 잡은 것과
# 같은 성질인데, 이쪽은 심을 거치지 않고 파이프라인이 직접 건네는 경로다.
#
# 규칙 1·2·3에 다 안 걸렸다: 이 Worker들은 주문 엔드포인트도 TR ID도 모르고,
# `run_program_trading`도 안 부르고, 심 모듈도 아니다.
#
# 2026-12-08에 사용자가 `data_fetcher` **하나**를 넣으라고 했는데, 규칙으로 쓰자
# `llm_analyzer`까지 **둘**이 나왔다 — 그쪽도 `stocks`를 재할당한다
# (`stocks, candidates = analyzer_worker.run(stocks)`). 손목록이 네 번 실패한
# 이유가 이것이고, 같은 지시에 규칙을 먼저 쓰는 이유도 이것이다.
#
# 비용을 재고 받아들였다(최근 90일 268커밋 중): data_fetcher 5건(1.9%) ·
# llm_analyzer 0건. 이미 등재된 trade_engine 15건(5.6%)·program_trader 11건보다
# 낮으므로 "게이트가 너무 자주 걸린다"는 반론이 성립하지 않는다.
#
# **범위는 좁다.** `orchestrator`에서 `TradeEngineWorker.run()`의 첫 인자로
# 흘러드는 변수를 대입하는 Worker만 본다 — 파이프라인의 다른 Worker
# (`NotifierWorker` 등)는 그 변수를 만들지 않으므로 안 걸린다.

ORCHESTRATOR = os.path.join(ROOT, 'src', 'pipeline', 'orchestrator.py')


def _names_in(node) -> set:
    """표현식 안의 Name을 모은다 — `active_only(stocks)` 같은 래퍼를 벗기기 위함."""
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _receiver_class(call: ast.Call, inst2cls: dict) -> str | None:
    """`X(...).run()`이면 X, `var.run()`이면 var가 가리키는 클래스."""
    if not isinstance(call.func, ast.Attribute) or call.func.attr != 'run':
        return None
    recv = call.func.value
    if isinstance(recv, ast.Call) and isinstance(recv.func, ast.Name):
        return recv.func.id                      # DataFetcherWorker(ctx, storage).run()
    if isinstance(recv, ast.Name):
        return inst2cls.get(recv.id)              # analyzer_worker.run(...)
    return None


def _workers_feeding_trade_engine() -> list:
    """실전 후보 목록을 생산·변형하는 Worker의 모듈 파일 경로."""
    with open(ORCHESTRATOR, encoding='utf-8') as f:
        tree = ast.parse(f.read())

    # 1) 인스턴스 변수 → 클래스. `trade_worker = TradeEngineWorker(ctx, storage)`
    inst2cls: dict = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id.endswith('Worker')):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    inst2cls[t.id] = node.value.func.id

    # 2) TradeEngineWorker.run()의 **첫 인자**에 들어가는 변수명
    fed: set = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _receiver_class(node, inst2cls) != 'TradeEngineWorker':
            continue
        if node.args:
            fed |= _names_in(node.args[0])

    # 3) 그 변수를 대입하는 Worker.run() 호출의 클래스
    classes: set = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        targets: set = set()
        for t in node.targets:
            targets |= _names_in(t)               # Name과 Tuple 둘 다 덮는다
        if not (targets & fed):
            continue
        cls = _receiver_class(node.value, inst2cls)
        if cls and cls != 'TradeEngineWorker':
            classes.add(cls)

    # 4) 클래스 → 모듈 파일
    out = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ImportFrom) and node.module
                and node.module.startswith('src.')):
            continue
        for alias in node.names:
            if alias.name in classes:
                out.add(node.module.replace('.', '/') + '.py')
    return sorted(out)


def test_실전_후보_목록을_만드는_워커는_전부_돈_경로_목록에_있다():
    files = _workers_feeding_trade_engine()
    assert files, (
        'TradeEngineWorker.run()에 후보 목록을 건네는 Worker가 0건이다 — '
        'orchestrator의 배선이 바뀌었거나 AST 스캔이 깨졌다. 0건을 통과로 읽으면 '
        '이 가드가 없는 것과 같다.'
    )
    missing = [f for f in files if not touched([f])]
    assert not missing, (
        '실전 후보 목록을 생산·변형하는 Worker인데 돈 경로 목록에 없다: '
        + ' · '.join(missing)
        + '\ntrade_engine이 이 목록을 candidates로 만들어 run_program_trading에 '
          '그대로 주므로, 틀리면 실주문이 다른 종목에 나간다. 주문 엔드포인트도 '
          'run_program_trading도 심 모듈도 아니어서 다른 규칙에는 걸리지 않는다.'
    )
