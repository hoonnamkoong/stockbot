# -*- coding: utf-8 -*-
"""실전 심의 상태가 다음 런까지 살아남는다 — 주문이 있었는지와 무관하게.

2026-12-01 발견. 실계좌가 삼아알미늄을 들고 있는데 같은 종목을 페이퍼 Sim4는
+13.29%에 트레일링으로 팔았고 실계좌는 팔지 않았다. 전략이 아니라 영속화
문제였다.

`_make_adapter`가 `sim.save_state`를 no-op으로 바꾸므로, 실전에서 심 상태가
다음 런까지 살아남는 길은 원장에 되돌려 쓰는 것뿐이다. 그 머지가 원장 마감
경로 **두 벌 중 주문이 있는 쪽에만** 붙어 있었다. 만석이거나 예수금이 없으면
주문이 안 나가므로 심이 올린 `peak_price`가 매 사이클 버려지고, 원장의 고점이
진입가에 동결된다.

동결되면 트레일링 조건이 논리적으로 닫힌다 — 발동에 `수익률 ≥ +5%`와 `고점
대비 −5%`가 동시에 필요한데, 고점=평단이면 "평단보다 5% 위"와 "평단보다 5%
아래"를 같이 요구한다. 그래서 `sim4_bull`·`sim_psych`는 실전에서 수익 종목을
파는 경로가 아예 없었다. 프로그램 매매 첫 구현(6612511fa) 이래 줄곧.

설계: docs/superpowers/plans/2026-12-01-program-state-parity.md
"""
import io
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.pipeline.workers import program_trader as pt

NOW = datetime(2026, 12, 1, 10, 33)
ENTRY = 42200.0
# 실제 고점은 모른다(원장이 비공개 레포에 있다). 50,500원은 관측된 체결가
# 47,900원이 트레일링(-5%)에 걸리는 값이다 — 47900/0.95 = 50,421원 초과.
RAISED_PEAK = 50500.0


def _pos(**kw):
    p = {'name': '삼아알미늄', 'quantity': 13, 'avg_price': ENTRY,
         'peak_price': ENTRY, 'entry_date': '2026-11-27', 'is_scaled_out': False}
    p.update(kw)
    return p


def _fixture(snap_overrides=None):
    """원장 = 지난 런이 남긴 것, 스냅샷 = 이번 런에 심이 올려놓은 것."""
    positions = {'006110': _pos()}
    snap_pos = _pos(peak_price=RAISED_PEAK)
    snap_pos.update(snap_overrides or {})
    snapshot = {'portfolio': {'006110': snap_pos}, 'cooldown_codes': {'000500': 2}}
    ledger = {'positions': {}, 'turn': {}, 'realized_pnl': 0}
    return ledger, positions, snapshot


# ── 주문 0건 사이클 (이번 버그의 자리) ──────────────────────────────
def test_raised_peak_survives_a_cycle_with_no_orders():
    """만석·예수금 부족으로 주문이 안 나간 사이클에서도 고점이 원장에 남는다.

    수정 전에는 이 경로가 `ledger['positions'] = positions`만 하고 스냅샷을
    버렸다. 그래서 고점이 진입가에 동결되고 트레일링이 영구 불발이었다.
    """
    ledger, positions, snapshot = _fixture()
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW)
    assert ledger['positions']['006110']['peak_price'] == RAISED_PEAK


def test_frozen_peak_closes_the_trailing_condition():
    """동결이 왜 치명적인지를 산수로 고정한다 — 실제 청산 함수로 판정.

    이 단언이 깨지면 트레일링 식이 바뀐 것이므로, 위 테스트의 근거도 다시
    써야 한다.
    """
    from src.strategy.simulators.base_simulator import BaseSimulator

    class _S(BaseSimulator):
        def __init__(self):
            self.state = {'portfolio': {}}

        def get_universe(self):
            return []

        def save_state(self, current_prices=None):
            pass   # 파일·NAV 계산 없이 고점 갱신만 본다

    sim = _S()
    trajectory = [44400, 47000, RAISED_PEAK, 47900, 45000, 40000, 37000]

    sim.state['portfolio'] = {'X': _pos(peak_price=ENTRY)}       # 동결(수정 전 실전)
    frozen = [px for px in trajectory
              if sim.check_trailing_stop('X', px, activation_pct=5.0, callback_pct=5.0)]

    sim.state['portfolio'] = {'X': _pos(peak_price=ENTRY)}       # 갱신(페이퍼)
    live = []
    for px in trajectory:
        sim.update_peak_prices({'X': px})
        if sim.check_trailing_stop('X', px, activation_pct=5.0, callback_pct=5.0):
            live.append(px)

    assert frozen == [], f'고점이 동결되면 트레일링은 발동할 수 없다: {frozen}'
    assert live, '고점이 갱신되면 발동한다 — 이게 페이퍼가 팔았던 이유다'
    assert 47900 in live, '고점 50,500원에서 47,900원은 -5.15% — 관측된 체결가다'


# ── 제외 목록 (포함 목록이 아니다) ──────────────────────────────────
def test_an_unknown_strategy_flag_survives_without_being_enumerated():
    """키 이름을 아무도 열거하지 않아도 승계된다.

    이번 사고의 부류는 "사람이 적은 목록에서 키가 빠졌다"다. 그래서 가드는
    **알려진 키 이름을 쓰지 않는다** — 심이 새 플래그를 추가하거나 새 심이
    실전에 올라가도 이 단언이 계속 유효해야 한다.
    """
    ledger, positions, snapshot = _fixture({'유니콘_플래그': {'nested': 1}})
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW)
    assert ledger['positions']['006110']['유니콘_플래그'] == {'nested': 1}


def test_fill_truth_is_never_overwritten_by_sim_intent():
    """수량·평단은 체결이 진실이고 심 state의 값은 의도일 뿐이다.

    이 제외가 깨지면 심이 "팔았다고 생각한" 수량이 원장에 박혀 실잔고와
    갈라진다 — 돈이 틀리는 경로다.
    """
    ledger, positions, snapshot = _fixture({'quantity': 99, 'avg_price': 1.0,
                                            'tag': '남의_턴_태그'})
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW)
    merged = ledger['positions']['006110']
    assert merged['quantity'] == 13
    assert merged['avg_price'] == ENTRY
    assert 'tag' not in merged


def test_failed_orders_do_not_merge_their_flags():
    """주문이 거부·실패한 종목은 의도와 체결이 어긋난 상태다. 플래그를 머지하면
    원장이 '팔았다'고 믿는다. 다음 런에서 심이 같은 판단을 다시 내리면 된다."""
    ledger, positions, snapshot = _fixture()
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW,
                        failed_codes={'006110'})
    assert ledger['positions']['006110']['peak_price'] == ENTRY


# ── 마감 경로가 하나인지 ────────────────────────────────────────────
def test_cooldown_and_run_metadata_are_stamped_on_every_path():
    ledger, positions, snapshot = _fixture()
    pt._finalize_ledger(ledger, positions, snapshot, 'sim_psych', {}, NOW)
    assert ledger['cooldown_codes'] == {'000500': 2}
    assert ledger['last_run'] == NOW.isoformat()
    assert ledger['sim'] == 'sim_psych'


def test_the_merge_has_exactly_one_call_site():
    """복제된 마감 경로가 이번 사고의 형태였다 — 둘 중 하나에만 단계가 붙었다.

    머지 호출부가 두 개로 늘어나는 순간 같은 사고가 가능해진다. 정의 한 줄과
    호출 한 줄만 있어야 한다(`_finalize_ledger` 안).
    """
    src = io.open(pt.__file__, encoding='utf-8').read()
    assert src.count('_merge_strategy_flags(') == 2, \
        '머지는 _finalize_ledger 안에서 한 번만 불려야 한다(정의 1 + 호출 1)'
    assert src.count('_finalize_ledger(ledger') == 3, \
        '정의 1 + 호출 2(주문 있음·없음) — 그 외 마감 경로가 생기면 여기서 걸린다'
