"""심10은 **왜 안 샀는지**를 남겨야 한다.

2026-12-07 측정에서 드러난 공백이다. 최근 5거래일 `decisions_*.csv` 40파일에
심10의 행이 **0건**이었다 — 그런데 같은 기간 심10은 매수를 28건 했다. 즉
"깔때기가 없다"가 "안 돌았다"의 증거가 되지 못하는 상태였고, 심10이 멈추면
원인을 볼 수 없었다.

원인은 설계가 아니라 **배선**이었다. 하위 전략의 결정 함수는 셋 다 `funnel`
인자를 **이미 갖고 있다**:

    decide_bull_daytrade(view, candidates, current_prices, funnel=None)
    decide_sideways(view, candidates, current_prices, funnel=None, *, allow_entry)

심10이 그걸 **안 넘겼을 뿐**이다. 그래서 탈락 사유가 하위 전략 라벨로도,
심10 라벨로도 남지 않았다 — 혼입이 아니라 완전한 공백이다.

`test_decision_logging_coverage.py`가 이걸 못 잡은 이유: 그 게이트는 **매수
루프 안의 조용한 continue**를 센다. 심10은 자기 매수 루프가 없어
`NO_BUY_LOOP`에 정당하게 등재돼 있고, 위임 구조에서 깔때기를 안 넘기는 것은
그 검사의 사각이다. 그래서 여기 따로 둔다.
"""
import json
import os
import sys
import tempfile
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.strategy.simulators import sim10_orchestrator
from src.strategy.simulators.sim10_orchestrator import Sim10OrchestratorSimulator

# 6단계 라벨을 만드는 확정 상태. 라우팅 축은 `regime6_state.base` 하나다.
_BASE6 = {
    'STRONG_BEAR': {'level': -2, 'vol10': 1.0},     # → 눌림목(sideways)
    'WEAK_SIDEWAYS': {'level': 0, 'vol10': 0.5},    # → 현금(cash)
    'STRONG_BULL': {'level': 2, 'vol10': 1.0},      # → 단타(daytrade)
}


def _sim(tmpdir, r6='STRONG_BEAR', write_libero=True):
    sim = Sim10OrchestratorSimulator(initial_cash=3_000_000)
    sim.data_dir = tmpdir
    sim.state_file = os.path.join(tmpdir, 'sim_orchestrator_state.json')
    sim.log_file = os.path.join(tmpdir, 'sim_orchestrator_log.json')
    sim.csv_file = os.path.join(tmpdir, 'trade_history_sim_orchestrator.csv')
    sim.reset_state()
    if write_libero:
        with open(os.path.join(tmpdir, 'sim_libero_state.json'), 'w', encoding='utf-8') as f:
            json.dump({'current_regime': 'SIDEWAYS', 'bull_score': 50.0,
                       'regime6_state': {'base': _BASE6[r6], 'today': None}}, f)
    return sim


_CANDS = [{'code': '005930', 'name': '삼성전자', 'price': 70000},
          {'code': '000660', 'name': 'SK하이닉스', 'price': 200000}]


def _run_capturing(sim, candidates=_CANDS):
    """`log_funnel` 호출을 가로채고, 하위 전략은 빈 주문을 돌려준다."""
    seen = {}

    def fake_log_funnel(label, cands, funnel, orders=None, **kw):
        seen['label'] = label
        seen['candidates'] = cands
        seen['funnel'] = funnel
        seen['kw'] = kw

    with mock.patch.object(sim10_orchestrator, 'log_funnel', fake_log_funnel), \
         mock.patch.object(sim10_orchestrator, 'decide_bull_daytrade',
                           return_value=[]) as bull, \
         mock.patch.object(sim10_orchestrator, 'decide_sideways',
                           return_value=[]) as side, \
         mock.patch.object(sim10_orchestrator, 'decide_bear_cash',
                           return_value=[]) as cash:
        sim.run(list(candidates), current_prices={'005930': 70000, '000660': 200000})
    return seen, {'daytrade': bull, 'sideways': side, 'cash': cash}


# ── 핵심: 깔때기를 하위 전략에 넘긴다 ────────────────────────────────────

@pytest.mark.parametrize('r6,slot', [('STRONG_BULL', 'daytrade'),
                                     ('STRONG_BEAR', 'sideways')])
def test_후보를_보는_슬롯은_깔때기를_넘긴다(r6, slot):
    """이게 변경의 핵심이다 — 안 넘기면 탈락 사유가 어디에도 안 남는다."""
    with tempfile.TemporaryDirectory() as d:
        seen, calls = _run_capturing(_sim(d, r6=r6))

    call = calls[slot].call_args
    assert call is not None, f'{slot} 슬롯이 안 불렸다'
    passed = list(call.args) + list(call.kwargs.values())
    assert any(isinstance(a, list) and a is seen.get('funnel') for a in passed), (
        f'{slot} 슬롯에 깔때기를 넘기지 않았다 — 하위 전략이 기록한 탈락 사유가 '
        f'버려진다. 넘긴 인자: args={len(call.args)} kwargs={sorted(call.kwargs)}')


def test_심10_라벨로_결정을_남긴다():
    """`decisions_*.csv`에 심10 행이 생기는 유일한 경로다."""
    with tempfile.TemporaryDirectory() as d:
        seen, _ = _run_capturing(_sim(d))

    assert seen.get('label'), '심10이 log_funnel을 아예 안 부른다'
    assert '오케스트레이터' in seen['label'], (
        f"라벨이 {seen['label']!r}이다 — 하위 전략 라벨로 남기면 심10의 결정이 "
        '다른 심 행에 섞여 귀속이 깨진다')
    assert seen['candidates'], '후보를 안 넘기면 build_rows가 seen 행을 못 만든다'


def test_현금_슬롯도_후보를_설명한다():
    """현금 대기는 **안 산 이유**다. 비워 두면 "후보 N인데 탈락 기록이 없다"가 된다."""
    with tempfile.TemporaryDirectory() as d:
        seen, calls = _run_capturing(_sim(d, r6='WEAK_SIDEWAYS'))

    assert calls['cash'].called, '현금 슬롯이 안 불렸다'
    codes = {f.get('code') for f in (seen.get('funnel') or [])}
    assert codes == {'005930', '000660'}, (
        f'현금 슬롯에서 후보가 이유 없이 사라진다(기록된 코드: {codes})')
    reasons = {f.get('reason') for f in seen['funnel']}
    assert reasons and all(reasons), f'이유가 비어 있다: {reasons}'


def test_판단_불가도_기록한다():
    """국면을 못 읽어 하위 전략을 안 돌린 날과 **심이 안 돈 날**을 가른다.

    이 구분이 없으면 `decisions_*.csv`의 침묵이 두 가지를 뜻하게 되고,
    그게 바로 2026-12-07에 심10을 진단할 수 없었던 이유다.
    """
    with tempfile.TemporaryDirectory() as d:
        seen, calls = _run_capturing(_sim(d, write_libero=False))

    assert not any(c.called for c in calls.values()), '판단 불가인데 하위 전략이 돌았다'
    assert seen.get('label'), '판단 불가면 아무 기록도 안 남는다 — 침묵과 구분이 안 된다'
    reasons = {f.get('reason') for f in (seen.get('funnel') or [])}
    assert reasons == {'no_regime'}, f'판단 불가 사유가 안 남았다: {reasons}'


# ── 파리티: 기록을 켜도 **결정이 바뀌지 않는다** ──────────────────────
#
# 심10은 `tradeable: true`다 — 실전 프로그램 매매 드롭다운에 있고 실주문에
# 닿는다. 그래서 "깔때기를 넘기기 시작했다"가 주문을 한 건이라도 바꾸면
# 그건 계측이 아니라 전략 변경이다. `_fn`은 `funnel is None`이면 즉시
# return하고 리스트면 append만 하므로 바뀌지 않아야 하는데, **그 전제를
# 코드에서 확인하지 않고 믿으면 안 된다**(하위 전략이 funnel 유무로 분기를
# 바꾸는 날 조용히 깨진다).

@pytest.mark.parametrize('r6', ['STRONG_BULL', 'STRONG_BEAR'])
def test_깔때기를_넘겨도_주문이_같다(r6):
    """같은 입력에 대해 funnel=None과 funnel=[]의 주문이 완전히 같아야 한다."""
    from src.strategy.simulators.sim4_bull_daytrading import decide_bull_daytrade
    from src.strategy.simulators.sim5_sideways_swing import decide_sideways

    cands = [{'code': '005930', 'name': '삼성전자', 'price': 70000,
              'change_rate': 1.2, 'amount': 9.9e10, 'tick_power': 120.0,
              'volume': 1_000_000},
             {'code': '000660', 'name': 'SK하이닉스', 'price': 200000,
              'change_rate': -0.4, 'amount': 5.5e10, 'tick_power': 95.0,
              'volume': 500_000}]
    prices = {'005930': 70000, '000660': 200000}

    with tempfile.TemporaryDirectory() as d:
        sim = _sim(d, r6=r6)
        view = sim._view(prices)

        if r6 == 'STRONG_BULL':
            a = decide_bull_daytrade(view, [dict(c) for c in cands], dict(prices))
            b = decide_bull_daytrade(view, [dict(c) for c in cands], dict(prices), [])
        else:
            a = decide_sideways(view, [dict(c) for c in cands], dict(prices),
                                allow_entry=True)
            b = decide_sideways(view, [dict(c) for c in cands], dict(prices), [],
                                allow_entry=True)

    assert a == b, (
        f'깔때기를 넘기자 주문이 달라졌다 — 계측이 전략을 바꿨다.\n'
        f'  funnel 없음: {a}\n  funnel 있음: {b}')


def test_fn은_장부가_없으면_아무것도_안_한다():
    """파리티의 근거다 — 이 성질이 깨지면 위 테스트가 왜 성립하는지가 사라진다."""
    from src.strategy.simulators.sim5_sideways_swing import _fn
    assert _fn(None, '005930', 'regime_gate') is None   # 안 터진다
    book = []
    _fn(book, '005930', 'regime_gate', held=3)
    assert book == [{'code': '005930', 'reason': 'regime_gate', 'held': 3}]
