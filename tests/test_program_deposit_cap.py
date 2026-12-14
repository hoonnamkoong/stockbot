"""스냅샷 가용 현금은 실제 예수금을 넘지 않는다 — 미수 차단.

예산 클램프(`effective_budget ≤ D+2 예수금 + 계좌 전체 보유원가`)만으로는
주문 금액이 예수금 안에 들어온다고 보장되지 않는다. 클램프가 **더하는** 보유원가는
계좌 전체(수동 보유 포함)인데, 스냅샷 cash에서 **빼는** 기투자액은 프로그램
원장분뿐이기 때문이다. 손으로 산 종목이 있으면 그 원가만큼 프로그램이 예수금보다
많이 주문할 수 있다.

주문 TR은 현금 매수(`TTTC0802U`)뿐이라 신용은 구조적으로 불가능하지만, 국내 주식은
현금 주문이라도 종목별 증거금률(20~100%)에 따라 예수금의 최대 5배까지 체결되고
부족분이 D+2에 미수금으로 남는다. 증권사 계좌 설정은 코드가 알 수 없으므로
(잔고 조회에서 `ord_psbl_cash`를 읽지 않는다), 주문 금액 쪽에서 막는다.

이 가드는 증권사 설정과 무관하게 작동하는 유일한 방어선이다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.pipeline.workers.program_trader import snapshot_cash, DEPOSIT_SAFETY_RATIO


def test_수동보유가_있으면_예수금이_상한이다():
    """구멍 그 자체. 예산 600만·프로그램 보유 0인데 계좌 현금은 100만뿐인 경우
    (나머지 500만은 손으로 산 종목에 들어가 있다).

    클램프는 effective_budget(600만) <= 100만 + 500만 이라 통과시킨다. 가드가
    없으면 cash가 600만이 되어 예수금의 6배를 주문한다."""
    cash = snapshot_cash(effective_budget=6_000_000, invested_cost=0,
                         real_deposit=1_000_000, pending_cost=0)

    assert cash == 1_000_000 * DEPOSIT_SAFETY_RATIO


def test_예수금이_넉넉하면_예산이_상한이다():
    """정상 경로 회귀 방지 — 예수금이 예산보다 크면 예산 기준이 그대로 남는다.
    안전계수는 예수금 쪽에만 붙으므로 예산 전액을 쓴다."""
    cash = snapshot_cash(effective_budget=6_000_000, invested_cost=0,
                         real_deposit=10_000_000, pending_cost=0)

    assert cash == 6_000_000


def test_프로그램_보유분은_예산에서_빠진다():
    """기존 동작. 예산 600만 중 200만을 이미 샀으면 남은 건 400만이고,
    예수금 500만은 그보다 크므로 400만이 그대로 간다."""
    cash = snapshot_cash(effective_budget=6_000_000, invested_cost=2_000_000,
                         real_deposit=5_000_000, pending_cost=0)

    assert cash == 4_000_000


def test_미체결_매수는_예수금에서도_빠진다():
    """`prvs_rcdl_excc_amt`(D+2 예상 예수금)가 미체결 주문을 반영한다는 보장이
    없다. 반영 안 된 값에 상한을 걸면 이미 낸 주문의 돈을 두 번 쓴다.

    예수금 600만에 미체결 100만이면 실제로 쓸 수 있는 건 500만이다."""
    cash = snapshot_cash(effective_budget=10_000_000, invested_cost=0,
                         real_deposit=6_000_000, pending_cost=1_000_000)

    assert cash == 6_000_000 * DEPOSIT_SAFETY_RATIO - 1_000_000


def test_예수금이_0이면_매수하지_않는다():
    """조회가 0을 주면 살 돈이 없다는 뜻이다. 예산이 남아 있어도 주문하지 않는다
    (fail-closed). 조회 실패와 0의 구분은 호출부의 책임이다 — 실패하면 bal이
    None이고 그 경로는 이 함수에 닿기 전에 끊긴다."""
    assert snapshot_cash(effective_budget=6_000_000, invested_cost=0,
                         real_deposit=0, pending_cost=0) == 0.0


def test_음수가_되지_않는다():
    """미체결이 예수금을 넘거나 기투자액이 예산을 넘어도 0이다. 음수 cash는
    심의 매수 가드(`cash < cost`)를 통과시키지는 않지만, NAV 계산에 섞이면
    사이징이 뒤집힌다."""
    assert snapshot_cash(effective_budget=1_000_000, invested_cost=2_000_000,
                         real_deposit=5_000_000, pending_cost=0) == 0.0
    assert snapshot_cash(effective_budget=6_000_000, invested_cost=0,
                         real_deposit=1_000_000, pending_cost=2_000_000) == 0.0


def test_안전계수는_1보다_작고_수수료보다_크다():
    """매수 수수료(0.015%)와 시장가 슬리피지를 덮어야 한다. 1.0이면 수수료만큼
    모자라 마지막 주문이 거부되고, 너무 낮으면 예수금을 놀린다."""
    from src.trade.fees import BUY_FEE_RATE

    assert BUY_FEE_RATE < 1 - DEPOSIT_SAFETY_RATIO < 0.05


def test_스냅샷이_실제로_이_함수를_쓴다():
    """순수 함수만 테스트하면 **호출부가 빠져도 초록**이다. 2026-12-08에 같은
    모양으로 "소비자가 0개인 코드"를 만든 적이 있다.

    `run_program_trading` 본문이 `snapshot_cash`를 호출하는지 AST로 확인한다 —
    문자열 grep은 주석·독스트링에도 걸려 거짓 초록을 낸다."""
    import ast
    import inspect
    from src.pipeline.workers import program_trader

    src = inspect.getsource(program_trader)
    tree = ast.parse(src)
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == 'run_program_trading'), None)
    assert fn is not None, 'run_program_trading이 사라졌다 — 이 테스트의 전제가 깨졌다'

    calls = {n.func.id for n in ast.walk(fn)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert 'snapshot_cash' in calls, (
        'run_program_trading이 snapshot_cash를 부르지 않는다 — 가드가 배선되지 '
        '않았으므로 예수금 상한은 존재하지 않는 것과 같다'
    )
