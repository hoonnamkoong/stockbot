# -*- coding: utf-8 -*-
"""실전 심이 run 중에 쓴 상태가 다음 런까지 살아남는다 — 주문이 있었는지와 무관하게.

`_make_adapter`가 `sim.save_state`를 no-op으로 바꾸므로, 실전에서 심 상태가 다음
런까지 사는 길은 원장에 되돌려 쓰는 것뿐이다. 그 머지가 원장 마감 경로 **두 벌 중
주문이 있는 쪽에만** 붙어 있었다(2026-12-01 수정). 만석이거나 예수금이 없으면
주문이 안 나가므로, 그런 사이클에서 심이 쓴 플래그는 통째로 버려졌다.

⚠ `peak_price`는 이 결함의 피해자가 **아니었다**. `program_trader.py:1297`이 원장
고점을 매 런 직접 올린다(KIS 잔고조회 `prpr`). 처음 이 파일을 쓸 때 그 writer를
못 찾고 "실전 트레일링은 구조적으로 발동 불가"라고 보고했는데 **틀렸다** — 실전
경로는 같은 날 실제로 트레일링으로 청산했다. 돈 경로에서 "이 값은 저장되지 않는다"를
주장하기 전에 그 필드명을 해당 파일 **전체에** grep할 것. 호출 그래프 추론으로
대신하면 직접 writer를 놓친다.

그래서 이 파일의 단언은 특정 키가 아니라 **계약**을 본다 — 심이 쓴 임의의 키가
승계되는지, 체결 진실(수량·평단)이 심의 의도로 덮이지 않는지, 실패 종목이
제외되는지, 마감 경로가 하나인지.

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
# 50,500원은 아래 체결가 47,900원이 트레일링(-5%)에 걸리는 값이다
# — 47900/0.95 = 50,421원 초과여야 한다.
RAISED_PEAK = 50500.0


def _pos(**kw):
    p = {'name': '파리티테스트', 'quantity': 13, 'avg_price': ENTRY,
         'peak_price': ENTRY, 'entry_date': '2026-11-24', 'is_scaled_out': False}
    p.update(kw)
    return p


def _fixture(snap_overrides=None):
    """원장 = 지난 런이 남긴 것, 스냅샷 = 이번 런에 심이 올려놓은 것."""
    positions = {'999999': _pos()}
    snap_pos = _pos(peak_price=RAISED_PEAK)
    snap_pos.update(snap_overrides or {})
    snapshot = {'portfolio': {'999999': snap_pos}, 'cooldown_codes': {'000500': 2}}
    ledger = {'positions': {}, 'turn': {}, 'realized_pnl': 0}
    return ledger, positions, snapshot


# ── 주문 0건 사이클 (이번 버그의 자리) ──────────────────────────────
def test_raised_peak_survives_a_cycle_with_no_orders():
    """주문이 안 나간 사이클에서도 심이 올린 고점이 원장에 남는다.

    수정 전에는 이 경로가 `ledger['positions'] = positions`만 하고 스냅샷을
    버렸다. 고점 자체는 `:1297`이 잔고조회 가격으로 따로 올려 주지만, **심이 본
    가격**(후보 피드 우선)은 여기서 버려졌다 — 두 피드가 어긋나면 페이퍼와 청산
    시점이 갈린다.
    """
    ledger, positions, snapshot = _fixture()
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW)
    assert ledger['positions']['999999']['peak_price'] == RAISED_PEAK


def test_frozen_peak_closes_the_trailing_condition():
    """트레일링이 고점에 얼마나 민감한지를 산수로 고정한다.

    고점=평단이면 발동 조건이 **논리적으로 닫힌다** — `수익률 ≥ +5%`와 `고점 대비
    −5%`를 동시에 요구하므로 "평단보다 5% 위"와 "평단보다 5% 아래"가 같이 참이어야
    한다. 그래서 고점을 **누가 어떤 가격으로 올리는지**가 청산 시점을 결정한다.

    실전 원장의 고점은 KIS 잔고조회 `prpr`로, 페이퍼는 후보 목록 현재가로 오른다.
    2026-12-01에 같은 종목이 페이퍼와 실전에서 약 4시간 갈린 것이 그 결과다.
    이 테스트는 그 민감도가 유지되는지만 지킨다(동결이 실제로 일어났다는 뜻은
    아니다 — 그 주장은 틀렸다).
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

    sim.state['portfolio'] = {'X': _pos(peak_price=ENTRY)}       # 고점이 안 오른 경우
    frozen = [px for px in trajectory
              if sim.check_trailing_stop('X', px, activation_pct=5.0, callback_pct=5.0)]

    sim.state['portfolio'] = {'X': _pos(peak_price=ENTRY)}       # 고점이 매 틱 오르는 경우
    live = []
    for px in trajectory:
        sim.update_peak_prices({'X': px})
        if sim.check_trailing_stop('X', px, activation_pct=5.0, callback_pct=5.0):
            live.append(px)

    assert frozen == [], f'고점이 안 오르면 트레일링은 발동할 수 없다: {frozen}'
    assert live, '고점이 오르면 발동한다'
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
    assert ledger['positions']['999999']['유니콘_플래그'] == {'nested': 1}


def test_fill_truth_is_never_overwritten_by_sim_intent():
    """수량·평단은 체결이 진실이고 심 state의 값은 의도일 뿐이다.

    이 제외가 깨지면 심이 "팔았다고 생각한" 수량이 원장에 박혀 실잔고와
    갈라진다 — 돈이 틀리는 경로다.
    """
    ledger, positions, snapshot = _fixture({'quantity': 99, 'avg_price': 1.0,
                                            'tag': '남의_턴_태그'})
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW)
    merged = ledger['positions']['999999']
    assert merged['quantity'] == 13
    assert merged['avg_price'] == ENTRY
    assert 'tag' not in merged


def test_failed_orders_do_not_merge_their_flags():
    """주문이 거부·실패한 종목은 의도와 체결이 어긋난 상태다. 플래그를 머지하면
    원장이 '팔았다'고 믿는다. 다음 런에서 심이 같은 판단을 다시 내리면 된다."""
    ledger, positions, snapshot = _fixture()
    pt._finalize_ledger(ledger, positions, snapshot, 'sim4_bull', {}, NOW,
                        failed_codes={'999999'})
    assert ledger['positions']['999999']['peak_price'] == ENTRY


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
