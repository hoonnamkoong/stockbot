# -*- coding: utf-8 -*-
"""실전 선택 심 전수 — 청산 주문 시퀀스가 페이퍼와 글자 단위로 같다.

2026-12-01. "심 선택 = 실전 정확히 동일 동작"은 프로그램 매매의 1번 원칙인데,
그걸 **끝까지 돌려서** 확인하는 테스트가 없었다. 심별 파리티 테스트는 결정 함수의
수학만 재현하므로 한 사이클 안에서만 본다. 이번 버그는 사이클 **사이**에서 났다.

실전은 매 런이 새 clone·새 프로세스다. 심 상태가 다음 런까지 남는 길은 원장에
되돌려 쓰는 것뿐인데, 그 머지가 원장 마감 경로 두 벌 중 주문이 있는 쪽에만
붙어 있었다. 만석·예수금 부족이면 주문이 안 나가므로 `peak_price`가 매 사이클
버려지고, 고점이 진입가에 동결되면 트레일링 조건이 논리적으로 닫힌다.

이 하네스를 수정 전 코드에 대면 이렇게 갈라진다(실측):

    심          페이퍼               수정 전 실전
    sim4_bull   트레일링 익절 +13.5%  아무것도 안 팜
    sim_psych   트레일링 익절 +13.5%  동적 손절가 이탈 −12.3%  ← 25.8%p 차이
    나머지 4개  (동일)               (동일)

즉 고점 동결은 "안 파는" 것으로 끝나지 않는다. 익절이 손절로 바뀐다.

가드가 특정 키 이름(`peak_price`)을 쓰지 않는 것이 핵심이다 — 새 심이 실전
화이트리스트에 올라가거나 심이 새 상태를 쓰기 시작해도 이 테스트는 계속 유효하다.

진입은 여기서 보지 않는다(심별 테스트 소관). 교차 런 상태만 노린다.

설계: docs/superpowers/plans/2026-12-01-program-state-parity.md
"""
import copy
import datetime as dt
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.pipeline.workers.program_trader import _finalize_ledger, _make_adapter
from src.strategy.registry import get_simulator_by_id, get_tradeable_simulator_ids

CODE = '006110'
BUDGET = 2_900_000
AVG = 42200.0
# 올라갔다 꺾이는 궤적. 50,500 고점 뒤 47,900은 -5.15%라 트레일링(-5%)에 걸리고,
# 계속 내려가 손절 계열도 지난다.
TRAJECTORY = [44400, 47000, 50500, 47900, 45000, 40000, 37000]

_KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(_KST).replace(tzinfo=None)
TODAY = NOW.strftime('%Y%m%d')
ENTRY_DATE = (NOW - dt.timedelta(days=3)).strftime('%Y-%m-%d')

# 날짜 있는 이력 계약(engine이 run 직전에 채우는 것과 같은 모양). 양쪽에 **같은
# 값**을 준다 — 안 주면 ATR 기반 손절이 양쪽에서 똑같이 건너뛰어져 커버리지가
# 준다. 실전에서는 attach_holding_history가 KIS에서 받아오지만 여기서 망을 타지
# 않는다.
# 변동성을 현실적으로(ATR ≈ 3,000원 ≈ 7%) 잡는 것이 중요하다. 처음에 하루
# 100원씩 오르는 이력을 썼더니 ATR이 100원이 되어 ATR 기반 청산(심4 3배 손절·
# 심리 동적 목표가)이 트레일링보다 **먼저** 터졌다 — 파리티는 통과하지만 정작
# 이번 버그의 자리(고점 영속화)를 지나가지 않는 공허한 초록이었다.
HISTORY = [{'date': (NOW - dt.timedelta(days=30 - i)).strftime('%Y%m%d'),
            'close': 40000 + (3000 if i % 2 else 0)} for i in range(25)]


def _position():
    return {'name': '파리티테스트', 'quantity': 13, 'avg_price': AVG,
            'peak_price': AVG, 'entry_date': ENTRY_DATE, 'is_scaled_out': False}


def _fresh_sim(sim_id, tmpdir):
    """새 런 = 새 프로세스. 상태·로그·기록 파일을 tmp로 돌려 실제 data/를 안 건든다."""
    sim = get_simulator_by_id(sim_id, initial_cash=BUDGET)
    assert sim is not None, f'{sim_id}가 화이트리스트에서 사라졌다'
    base = os.path.join(tmpdir, sim_id)
    sim.state_file = base + '_state.json'
    sim.log_file = base + '_log.json'
    sim.csv_file = base + '_hist.csv'
    sim.load_state()          # tmp 파일이 없으면 reset_state()가 tmp에 쓴다
    sim.price_history = {CODE: list(HISTORY)}
    return sim


def _record_sells(sim, step, out):
    orig = sim.sell

    def _rec(*a, **k):
        code = a[0] if a else k['code']
        reason = k.get('reason', a[3] if len(a) > 3 else '')
        out.append((step, code, str(reason)))
        return orig(*a, **k)

    sim.sell = _rec


def _paper_exits(sim_id, tmpdir):
    """페이퍼 경로 — 상태가 자기 파일로 왕복한다."""
    seed = _fresh_sim(sim_id, tmpdir)
    seed.state['portfolio'] = {CODE: _position()}
    seed.state['cash'] = BUDGET
    seed.save_state()

    out = []
    for step, price in enumerate(TRAJECTORY):
        sim = _fresh_sim(sim_id, tmpdir)
        _record_sells(sim, step, out)
        sim.run([], current_prices={CODE: price})
    return out


def _program_exits(sim_id, tmpdir, finalize=_finalize_ledger):
    """실전 경로 — 상태가 원장으로 왕복한다. 매 스텝이 새 런이다.

    `finalize`를 갈아끼울 수 있게 둔 것은 수정 전 메커니즘을 재현해 이 가드가
    실제로 무언가를 지키는지 보이기 위함이다(아래 재현 테스트).
    """
    ledger = {'positions': {CODE: _position()}, 'turn': {}}
    out = []
    for step, price in enumerate(TRAJECTORY):
        sim = _fresh_sim(sim_id, tmpdir)
        positions = copy.deepcopy(ledger['positions'])
        invested = sum(p['avg_price'] * p['quantity'] for p in positions.values())
        snapshot = {
            'cash': max(0.0, BUDGET - invested), 'invested': invested,
            'portfolio': {c: dict(p) for c, p in positions.items()},
            'total_fees': 0, 'history': [BUDGET], 'daily_trades': [],
            'peak_nav': BUDGET, 'cooldown_codes': {}, 'exec_path': 'program',
        }
        orders = _make_adapter(sim, snapshot, TODAY, {}, set())
        sim.run([], current_prices={CODE: price})
        for o in orders:
            out.append((step, o['code'], str(o.get('reason', ''))))
            if o['side'] == 'sell':
                p = positions.get(o['code'])
                if p:
                    p['quantity'] -= o['qty']
                    if p['quantity'] <= 0:
                        del positions[o['code']]
        finalize(ledger, positions, snapshot, sim_id, {}, NOW)
    return out


TRADEABLE = sorted(get_tradeable_simulator_ids())
# 고점을 **읽는** 청산을 가진 심. 2026-12-01 수정 전 실전에서 수익 청산 경로가
# 아예 없던 둘이고, 리베로의 BULL 추천 3개 중 2개다.
TRAILING_SIMS = ('sim4_bull', 'sim_psych')


@pytest.mark.parametrize('sim_id', TRADEABLE)
def test_exit_sequence_is_identical_in_both_paths(sim_id):
    with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
        paper = _paper_exits(sim_id, d1)
        program = _program_exits(sim_id, d2)
    assert program == paper, (
        f'{sim_id}: 실전과 페이퍼의 청산이 갈렸다\n'
        f'  페이퍼: {paper}\n  실전  : {program}')


@pytest.mark.parametrize('sim_id', TRAILING_SIMS)
def test_the_trailing_path_is_actually_exercised(sim_id):
    """공허한 통과를 막는다 — 양쪽이 '안 팜'으로 같거나 다른 청산이 먼저 터지면
    파리티는 초록이지만 이번 버그의 자리(고점 영속화)를 지나가지 않는다.

    처음 쓴 픽스처가 정확히 그랬다. 하루 100원씩 오르는 이력이라 ATR이 100원이
    되고, ATR 기반 청산이 트레일링보다 먼저 터져 고점을 한 번도 쓰지 않았다.
    그래서 "팔았는가"가 아니라 "**트레일링으로** 팔았는가"를 묻는다.
    """
    with tempfile.TemporaryDirectory() as d:
        exits = _program_exits(sim_id, d)
    assert any('트레일링' in reason for _, _, reason in exits), (
        f'{sim_id}: 트레일링으로 청산하지 않았다 — 가드가 공허해졌다: {exits}')


@pytest.mark.parametrize('sim_id', TRAILING_SIMS)
def test_dropping_the_merge_reproduces_the_original_bug(sim_id):
    """수정 전 마감(원장에 positions만 대입)을 그대로 끼우면 트레일링이 죽는다.

    이 테스트가 통과하는 동안에만 위 파리티 테스트가 증거력을 갖는다. 어느 날
    이게 실패하면(= 머지를 빼도 트레일링이 걸리면) 고점이 다른 경로로 살아남는다는
    뜻이므로 가드 전체를 다시 설계해야 한다.

    실측된 피해는 "안 파는" 것으로 끝나지 않는다 — sim_psych는 페이퍼의 트레일링
    익절 +13.5%가 동적 손절가 이탈 −12.3%로 바뀐다.
    """
    def _prefix_finalize(ledger, positions, snapshot, sid, turn, now, **kw):
        ledger['positions'] = positions     # 2026-12-01 이전 '주문 없음' 경로 전체

    with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
        paper = _paper_exits(sim_id, d1)
        broken = _program_exits(sim_id, d2, finalize=_prefix_finalize)

    assert any('트레일링' in r for _, _, r in paper), (
        f'{sim_id}: 페이퍼가 트레일링으로 팔지 않으면 재현이 성립하지 않는다: {paper}')
    assert not any('트레일링' in r for _, _, r in broken), (
        f'{sim_id}: 머지를 빼도 트레일링이 걸렸다 — 고점이 다른 경로로 살아남는다: {broken}')
    assert broken != paper, f'{sim_id}: 머지를 빼도 결과가 같다 — 재현 실패'


def test_the_whitelist_is_the_parametrize_source():
    """심을 실전에 새로 올리면 자동으로 이 파리티 검사를 받는다.

    목록을 테스트에 손으로 적으면 새 심이 검사 밖으로 빠진다 — 그게 이번
    사고의 부류(사람이 적은 목록)다.
    """
    assert len(TRADEABLE) >= 6
    assert set(TRAILING_SIMS) <= set(TRADEABLE)
