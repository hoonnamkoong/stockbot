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

⚠ 이것이 보장하는 것은 **같은 피드**이고 **같은 숫자가 아니다.** C1
(`trading_cycle.py:158`)은 프로그램이 먼저 돌아 그 맵을 `price_override`로
넘기므로 숫자까지 같다. C3는 호출 순서가 거꾸로(페이퍼가 먼저)라 KIS를 두 번
부르고, 그 둘이 몇 초 차이로 갈릴 수 있다. 과장하지 않는다.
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
