"""화면 예수금이 '측정 불가'와 '0원'을 구분하는지 검사한다.

2026-12-04까지 `TradeClient.tsx`는 D+2·D+0이 둘 다 없을 때 **"0 원"을 찍었다.**
`kis-api.ts`가 `parseInt(output2.dnca_tot_amt || '0')`로 결손을 0으로 승격시키고,
`real-account-summary.ts`가 `?? 0`으로 한 번 더 덮고, 화면이 `|| 0`으로 세 번째로
덮었다 — **세 층이 같은 방향으로 틀려서 어느 한 층만 봐도 정상으로 보였다.**

이 레포의 절대 금지 항목이다: 조회 실패를 0으로 채우지 않는다. 금융 수치는
'측정 불가'를 명시한다.

파이썬이 TSX를 읽는 이유: `TradeClient.tsx`는 JSX라 `node --test`가 import하지
못한다(이 레포의 다른 TSX 가드도 같은 이유로 파이썬에 있다 —
`test_sim_registry_consistency.py`). 소스 스캔이라 한계가 있다: 렌더 결과가 아니라
코드 모양을 본다. 그래서 **되돌아갈 수 있는 구체적 모양**만 금지하고, 세 갈래가
존재한다는 양성 조건을 같이 요구한다.
"""

import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
TRADE_CLIENT = os.path.join(ROOT, 'src', 'app', 'trade', 'TradeClient.tsx')
SUMMARY = os.path.join(ROOT, 'src', 'lib', 'real-account-summary.ts')


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_화면이_예수금_결손을_0으로_접지_않는다():
    src = _read(TRADE_CLIENT)
    banned = [
        'Number(deposit) || 0',
        'deposit ?? 0',
        'Number(deposit ?? 0)',
        '(deposit || 0)',
    ]
    hit = [b for b in banned if b in src]
    assert not hit, (
        f'TradeClient.tsx가 예수금 결손을 0으로 접는다: {hit}\n'
        "조회 실패가 화면에 '0 원'으로 찍힌다 — 계좌를 비운 상태와 구분이 사라진다. "
        "이 레포의 절대 금지 항목이다."
    )


def test_화면에_측정_불가_갈래가_있다():
    """금지만 걸면 `deposit`을 아예 안 쓰는 쪽으로도 통과한다 — 양성 조건을 같이 본다."""
    src = _read(TRADE_CLIENT)
    assert 'deposit !== null' in src, (
        "TradeClient.tsx에 예수금 null 분기가 없다 — '측정 불가'를 그릴 길이 없다"
    )
    assert '측정 불가' in src, "TradeClient.tsx에 '측정 불가' 표시가 없다"


def test_요약이_예수금을_nullable로_올린다():
    """화면이 세 갈래를 그리려면 그 위 층이 null을 올려야 한다.

    여기를 `deposit: number`로 되돌리면 화면 분기가 죽은 코드가 되는데, 타입이
    통과시켜 버린다(number는 항상 `!== null`이다). 그래서 시그니처를 직접 본다.
    """
    src = _read(SUMMARY)
    assert re.search(r'deposit:\s*number\s*\|\s*null', src), (
        'summarizeAccount의 deposit이 `number | null`이 아니다 — '
        '못 구한 예수금을 표현할 수 없다'
    )
    assert '?? 0' not in src.split('return { deposit')[0].split('const raw')[-1], (
        '예수금 산출에 `?? 0`이 돌아왔다'
    )
