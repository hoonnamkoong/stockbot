# -*- coding: utf-8 -*-
"""돈 경로 파일 목록 — 변경이 사용자 확인 없이 병합되면 안 되는 자리.

프로젝트 규칙의 **절대 금지** 항목이다: "돈 경로(실주문 API · program_trader ·
원장 · 사이징, 페이퍼↔실전 동일 동작) 변경을 사용자 확인 없이 병합하지 않는다."

2026-12-02까지 그 규칙을 **강제하는 장치가 하나도 없었다.** `main`에 브랜치 보호가
없고(`404 Branch not protected`) rulesets가 `[]`이고 `CODEOWNERS`가 없었다.
`check_pr_checklist.py`는 PR 본문만 보고 **변경 경로를 보지 않았다** — 즉 돈 경로를
고치는 PR과 오타를 고치는 PR이 게이트에서 같은 모양이었다.

이 목록은 그 둘을 가른다. 기계가 읽는 유일한 정본이고, 규칙이 사람의 기억에만
있으면 세션이 바뀔 때마다 새로 깨진다.

**stdlib만 쓴다.** `pr_checklist.yml`에는 `pip install` 스텝이 없다 — PyYAML을 쓰면
게이트가 조용히 죽는다(그러면 돈 경로 검사가 없는 것과 같다).

목록을 넓히는 기준: **그 파일이 틀리면 실제 돈이 잘못 움직이거나, 움직인 기록이
틀리게 남는가.** 심 전략 파라미터는 여기 넣지 않는다 — 사람 판정 범위이긴 하지만
페이퍼에서 먼저 드러나고, 전부 넣으면 목록이 "거의 모든 파일"이 되어 게이트가
의미를 잃는다.
"""
import fnmatch

# fnmatch 패턴이다. `*`는 `/`도 먹으므로 `src/trade/*.py`가 하위 디렉터리까지
# 잡는다 — 이 레포에는 `src/trade/` 아래 디렉터리가 없어 문제가 안 되고, 넓은
# 쪽으로 틀리는 것이 돈 경로에서는 맞는 비대칭이다.
MONEY_PATHS = (
    # ── 실주문이 실제로 나가는 자리 ──
    'src/app/api/trade/order/route.ts',       # 유일한 주문 문(TS). 신규 주문 전부가 여기
    'src/app/api/trade/program/route.ts',     # 프로그램 매매 ON/OFF
    'src/lib/kis-api.ts',                     # buildOrderRequest · placeRealOrder · 잔고
    'src/trade/order_cancel.py',              # 취소만 파이썬이 KIS를 직접 부른다(비대칭)
    'src/trade/auth.py',                      # 주문 토큰
    'src/trade/balance.py',                   # 실잔고 — 사이징의 분모
    # 아래 둘은 2026-12-04에 빠져 있던 것이 드러났다. `test_money_path_coverage.py`가
    # "실주문 엔드포인트를 아는 파이썬 파일은 전부 이 목록에 있다"를 검사하면서 잡혔다.
    # 목록을 손으로 유지하는 한 같은 누락이 또 생기므로, 사람 눈이 아니라 그 테스트가
    # 다음 누락을 잡는다.
    'src/trade/shadow.py',                    # is_shadow() — **실주문이냐 그림자냐의 유일한 판정**
    'src/trade_executor.py',                  # place_order_via_vercel — 주문 전송과 원장 기록
    # ── 결정과 원장 ──
    'src/pipeline/workers/program_trader.py', # 심 선택=실전 동일 동작 · 원장 · 사이징
    # 아래 둘은 2026-12-07에 **둘 다** 빠져 있던 것이 드러났다. 주문은
    # `run_program_trading` 안쪽에서 나가므로 "엔드포인트를 아는 파일" 규칙에
    # 안 걸렸다. `test_money_path_coverage.py`의 두 번째 되유도 규칙
    # (그 함수를 AST로 *호출*하는 파일)이 다음 호출부도 잡는다.
    'src/pipeline/trading_cycle.py',          # C1 호출부 — 매일 주문을 내는 경로. 파리티 배선(universe_override·price_override)이 여기 있다
    'src/pipeline/workers/trade_engine.py',   # C3 호출부 — fetch_prices · _enrich_universe(F1, 페이퍼·실전 공용)
    'src/trade/pending.py',                   # 미체결 추적 · realized_pnl 정정
    'src/trade/realized_pnl.py',              # 누적 손익 — 사이징 원금에 들어간다
    'src/trade/executions.py',                # 체결 조회
    'src/trade/fees.py',                       # 수수료·세금 — 손익의 부호를 바꾼다
    'src/trade/holding_history.py',           # 보유 이력
    # ── 페이퍼↔실전 동일 동작의 공유 규칙 ──
    'src/lib/sim-reset-targets.ts',
    'src/lib/us-sim-reset-targets.ts',
    'src/app/api/simulation/reset/route.ts',
    'src/app/api/simulation/reset-us/route.ts',
    # ── 실전 후보 **집합**을 정하는 자리 ──
    # 2026-12-07에 둘 다 빠져 있던 것이 드러났다. 실전 경로
    # (`program_trader._resolve_candidates`)는 심의 `get_universe()`가 돌려준
    # 목록을 그대로 후보로 쓴다 — **그 목록이 틀리면 실주문이 다른 종목에
    # 나간다.** 그런데 이 파일들은 주문 엔드포인트도 TR ID도 모르고
    # `run_program_trading`도 안 불러서 **되유도 규칙 둘 다 안 걸렸다.**
    # 세 번째 규칙(심 `get_universe` 안에서 import하는 모듈)을 같이 넣었고,
    # 그 규칙이 `market_cap_universe` 하나를 찾으러 갔다가 `kis_data_provider`
    # 까지 **둘을** 찾아냈다 — 손으로는 전자만 보고 있었다.
    'src/data/market_cap_universe.py',        # 심5·심10의 시총 top100. 사이클 공유 캐시도 여기
    'src/trade/kis_data_provider.py',         # 심3·4·4-1·8·9·10의 등락률 순위 유니버스
    # 2026-12-08: 심을 **거치지 않는** 후보 경로가 또 있었다. `trade_engine.run()`은
    # 넘겨받은 `stocks`를 `candidates`로 만들어 `run_program_trading`에 그대로
    # 주는데, 그 목록을 만들어 건네는 자리가 이 둘이다(orchestrator:185·196).
    # 주문 엔드포인트도 TR ID도 모르고 `run_program_trading`도 안 부르고 심 모듈도
    # 아니어서 **되유도 규칙 1·2·3에 전부 안 걸렸다.** 네 번째 규칙
    # (`TradeEngineWorker.run()`의 첫 인자로 흘러드는 변수를 대입하는 Worker)이
    # 잡는다 — 사용자가 `data_fetcher` 하나를 지시했는데 규칙은 **둘**을 찾았다.
    'src/pipeline/workers/data_fetcher.py',   # 버즈 유니버스 생산 — 1차 필터가 후보를 가른다
    'src/pipeline/workers/llm_analyzer.py',   # 그 목록을 재할당한다(stocks, candidates = run(stocks))
    # ── 게이트 자신 ──
    # 게이트를 무력화하는 변경이 게이트를 통과하면 안 된다.
    'scripts/money_paths.py',
    'scripts/check_pr_checklist.py',
    '.github/workflows/pr_checklist.yml',
)


def touched(changed) -> list:
    """변경 파일 목록에서 돈 경로에 해당하는 것만 돌려준다(정렬된 중복 없는 목록)."""
    hit = set()
    for path in changed:
        p = path.strip().replace('\\', '/')
        if not p:
            continue
        for pat in MONEY_PATHS:
            if fnmatch.fnmatch(p, pat):
                hit.add(p)
                break
    return sorted(hit)
