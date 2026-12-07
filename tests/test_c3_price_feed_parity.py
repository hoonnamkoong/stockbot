# -*- coding: utf-8 -*-
"""C3(스크래퍼 경로)의 페이퍼와 실전이 **같은 가격 피드**를 쓰는지 고정한다.

2026-12-04까지 안 그랬다. 같은 사이클 안에서

    `:322` 페이퍼  → 블라인드 보유 현재가를 **네이버 일봉**(`_fetch_portfolio_prices`)
    `:329` 실전    → 같은 종목을 **잔고조회 `prpr`**(`fetch_prices` 미전달 폴백)

으로 봤다. `program_trader.py:1315` 주석이 그 피해를 실측으로 적어 뒀다 —
같은 종목 청산이 약 4시간 갈렸다. 다른 호출부(`trading_cycle.py:103`)는 그래서
`fetch_prices`를 전달하도록 고쳐졌는데(PR #172) C3만 빠져 있었다.

**왜 소스를 읽는 테스트인가.** 이 두 인자는 1,900줄 메서드 안쪽의 한 줄이고,
행동으로 재려면 파이프라인 전체(잔고·원장·유니버스·KIS)를 세워야 한다. 그러면
스텁이 정답을 정하게 되어 "스텁이 통과했다"만 남는다. 여기서 지키려는 것은
**호출 인자 그 자체**이므로 AST로 본다 — 정규식이 아니라 AST인 이유는 주석에
같은 문자열이 적혀 있어도 통과하지 않게 하려는 것이다(이 레포가 한 번 당했다:
`test_session_router.py`의 "이름만 주석에 남아 있다" 주석 참고).

위 두 테스트가 보장하는 것은 **같은 피드**이고 같은 숫자가 아니다. 2026-12-07에
그 간격을 실측하고(몇 초가 아니라 **41~80초 이상**) 호출 순서를 뒤집어 C1과 같은
`price_override` 배선으로 올렸다 — 아래 세 테스트가 그 순서와 배선, 그리고 그
순서가 요구하는 안전장치를 고정한다.
"""
import ast
import io
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
TARGET = os.path.join(ROOT, 'src', 'pipeline', 'workers', 'trade_engine.py')


def _calls(func_name: str) -> list[ast.Call]:
    tree = ast.parse(io.open(TARGET, encoding='utf-8').read())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', None)
        if name == func_name:
            out.append(node)
    return out


def _kwarg(call: ast.Call, key: str):
    for kw in call.keywords:
        if kw.arg == key:
            return kw.value
    return None


def test_실전_경로가_fetch_prices를_넘긴다():
    """안 넘기면 `program_trader.py:1335`가 잔고조회 `prpr`로 폴백한다."""
    calls = _calls('run_program_trading')
    assert calls, 'trade_engine.py에서 run_program_trading 호출을 못 찾았다 — ' \
                  '경로가 바뀌었으면 이 테스트를 따라 고칠 것'
    for call in calls:
        val = _kwarg(call, 'fetch_prices')
        assert val is not None, (
            'run_program_trading에 fetch_prices가 없다 — 실전이 잔고조회 prpr로 '
            '폴백하고 페이퍼와 다른 가격으로 트레일링을 판정한다')
        src = ast.unparse(val)
        assert '_fetch_kis_prices' in src, (
            f'fetch_prices가 KIS 단건 시세가 아니다: {src} — 페이퍼 쪽 블라인드 '
            '보강(`:637`)도 같은 함수를 쓰므로 여기가 갈리면 피드가 갈린다')


def test_페이퍼_경로가_네이버_폴백을_끈다():
    """켜 두면 블라인드 보유가 네이버 일봉으로 채워져 실전과 갈린다.

    네이버 일봉은 장중에 전일 종가에서 박제될 수 있다 — 2026-08-04에 그 값이
    KIS 라이브가를 덮어써 실전 계좌가 하루 종일 매수 0건이던 그 피드다.
    """
    calls = [c for c in _calls('_run_simulators')
             if _kwarg(c, 'exclude_sim_ids') is not None]
    assert len(calls) == 1, (
        f'C3 페이퍼 호출(_run_simulators + exclude_sim_ids)이 {len(calls)}개다 — '
        '1개를 기대한다. 호출부가 늘었으면 전부 같은 규칙인지 확인하고 이 '
        '테스트를 고칠 것')
    val = _kwarg(calls[0], 'allow_price_fallback')
    assert val is not None and val.value is False, (
        'C3 페이퍼가 allow_price_fallback을 끄지 않았다 — 블라인드 보유 현재가가 '
        '네이버 일봉으로 채워지고, 실전은 KIS로 보므로 같은 종목이 다른 가격에 '
        '트레일링된다')


# ── 2026-12-07: 순서를 뒤집어 '같은 숫자'까지 올렸다 ──
#
# 위 두 테스트는 **같은 피드**까지만 지킨다. 그 간격을 실측했더니 몇 초가 아니라
# 41~80초 이상이었다(런 47748587697: `시뮬레이터 동기화` 41초인데 심별 실행은
# 전부 0.0초 — 그 41초가 통째로 가격·유니버스 보강이다). 트레일링 고점은
# running max라 경로 의존적이어서 그만큼 고점이 영구히 갈린다.
#
# 그래서 6절(실전)을 7절(페이퍼) 위로 올리고 가격 맵을 넘긴다. 아래 셋이 그
# 순서와 배선, 그리고 **그 순서가 요구하는 안전장치**를 고정한다.

def _tree() -> ast.Module:
    return ast.parse(io.open(TARGET, encoding='utf-8').read())


def _one_paper_call(tree: ast.Module) -> ast.Call:
    """C3 페이퍼 호출 하나. `exclude_sim_ids`가 그 호출의 지문이다."""
    found = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and (n.func.attr if isinstance(n.func, ast.Attribute)
                  else getattr(n.func, 'id', None)) == '_run_simulators'
             and any(kw.arg == 'exclude_sim_ids' for kw in n.keywords)]
    assert len(found) == 1, f'C3 페이퍼 호출이 {len(found)}개다 — 1개를 기대한다'
    return found[0]


def _one_program_call(tree: ast.Module) -> ast.Call:
    found = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and (n.func.attr if isinstance(n.func, ast.Attribute)
                  else getattr(n.func, 'id', None)) == 'run_program_trading']
    assert len(found) == 1, f'실전 호출이 {len(found)}개다 — 1개를 기대한다'
    return found[0]


def test_실전이_페이퍼보다_먼저_돈다():
    """순서가 파리티의 전부다 — 뒤집히면 '같은 숫자'가 **원리적으로** 불가능하다.

    먼저 읽는 쪽이 새 값을 받는다. 페이퍼가 먼저면 실전에 넘길 맵이 아직 없고,
    반대로 가격을 캐시해서 순서를 안 바꾸면 **돈 경로가 낡은 값을 쓴다** —
    방향이 거꾸로다. C1(`trading_cycle.py:101`)이 프로그램을 먼저 돌리는
    이유가 정확히 이것이다.
    """
    tree = _tree()
    program = _one_program_call(tree)
    paper = _one_paper_call(tree)
    assert program.lineno < paper.lineno, (
        f'실전 호출(:{program.lineno})이 페이퍼 호출(:{paper.lineno}) 뒤에 있다 — '
        '순서가 되돌아갔다. 그러면 넘길 가격 맵이 없어 같은 숫자가 불가능하고, '
        '페이퍼 심의 예외가 실주문 블록을 막는 구조로도 돌아간다.')


def test_페이퍼가_실전이_본_가격을_받는다():
    """같은 공식이 아니라 **같은 숫자**를 봐야 한다(`:483` docstring)."""
    tree = _tree()
    val = _kwarg(_one_paper_call(tree), 'price_override')
    assert val is not None, (
        'C3 페이퍼에 price_override가 없다 — 실전과 KIS를 따로 두 번 부르고, '
        '실측 41~80초 간격만큼 트레일링 고점 표본 격자가 갈린다')
    src = ast.unparse(val)
    assert 'used_prices' in src, (
        f'price_override가 실전 경로의 반환 맵이 아니다: {src} — '
        'run_program_trading이 돌려준 그 맵이어야 한다')


def test_페이퍼_예외가_배포를_죽이지_않고_사람에게_간다():
    """이 순서의 **대가**를 고정한다.

    실전이 먼저 도니, 페이퍼 예외가 밖으로 나가면 실주문은 이미 나간 뒤인데
    `scraper.yml:140`의 `Deploy Data`가 `if: success()`라 건너뛰어진다 — 주문은
    나가고 심 상태만 안 올라가는 그 모양이다(2026-11-26, 166런 중 성공 1건).
    그래서 삼켜야 한다.

    그런데 삼키면 잡이 초록이 되어 `Notify on failure`가 안 울린다. `log_error`는
    print라 Actions 로그 줄로만 남고, 그걸로는 아무도 모른다 — 2026-08-13에
    하루치 매수가 사라진 걸 아무도 모른 이유가 그것이다. **둘 다** 필요하다:
    삼키고, 사람 경로로 올린다.
    """
    tree = _tree()
    paper = _one_paper_call(tree)

    enclosing = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        if any(n is paper for b in node.body for n in ast.walk(b)):
            enclosing = node
            break
    assert enclosing is not None, (
        '페이퍼 호출이 try로 감싸이지 않았다 — 예외가 나가면 배포가 '
        '`if: success()`에 걸려 건너뛰어지고, 실주문만 나간 사이클이 된다')

    handler_src = '\n'.join(ast.unparse(h) for h in enclosing.handlers)
    assert 'send_alert_once' in handler_src, (
        '페이퍼 동기화 실패가 사람 경로로 가지 않는다 — 삼키면 잡이 초록이 되어 '
        '`Notify on failure`가 안 울린다. log_error는 print다.\n'
        f'현재 핸들러:\n{handler_src}')
