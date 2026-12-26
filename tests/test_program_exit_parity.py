# -*- coding: utf-8 -*-
"""실전 선택 심 전수 — 청산 주문 시퀀스가 페이퍼와 글자 단위로 같다.

"심 선택 = 실전 정확히 동일 동작"은 프로그램 매매의 1번 원칙인데, 그걸 **끝까지
돌려서** 확인하는 테스트가 없었다. 심별 파리티 테스트는 결정 함수의 수학만
재현하므로 한 사이클 안에서만 본다. 실전은 매 런이 새 clone·새 프로세스이므로
사이클 **사이**에서 갈릴 수 있다.

2026-12-01 실측이 그 사례다. 같은 종목·같은 전략인데 페이퍼가 트레일링으로
청산한 뒤 실전 경로는 **약 4시간 늦게** 같은 트레일링으로 청산했다. 그 사이의
런 124개 전수에서 주문은 그 한 건뿐이었다. 원인은 고점을
만드는 **가격 피드가 둘**이라는 것이다 — 페이퍼는 후보 목록의 현재가로
`update_peak_prices`를, 실전 원장은 KIS 잔고조회 `prpr`로
`program_trader.py:1297`을 쓴다. 이 테스트는 그 부류를 잡으려고 있다.

⚠ **이 하네스의 함정.** 처음 쓸 때 운영 경로가 스냅샷 앞에서 하는 일
(`program_trader.py:1297-1302`의 원장 고점 직접 갱신)을 빼먹었다. 그러자
"수정 전 실전은 아무것도 안 판다"가 초록으로 나왔고, 나는 그걸 근거로 "실전
트레일링은 구조적으로 발동 불가"라고 보고했다. **틀린 보고였다** — 실전
경로는 같은 날 실제로 청산했다. 손으로 조립한 스냅샷은 운영 단계를 빠뜨리기 쉽다.
`_program_exits`가 그 단계를 포함하는지 항상 확인할 것.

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

CODE = '999999'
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


def _program_exits(sim_id, tmpdir):
    """실전 경로 — 상태가 원장으로 왕복한다. 매 스텝이 새 런이다."""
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
        # 운영 경로가 스냅샷 **앞에서** 하는 일: 원장 positions의 고점을 잔고조회
        # 현재가로 직접 올린다(program_trader.py:1297-1302). 하네스가 이 단계를
        # 빼먹은 탓에 2026-12-01에 "수정 전 실전은 안 판다"는 거짓 초록이 나왔다.
        for _p in positions.values():
            if price > _p.get('peak_price', 0):
                _p['peak_price'] = price
        snapshot['portfolio'] = {c: dict(p) for c, p in positions.items()}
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
        _finalize_ledger(ledger, positions, snapshot, sim_id, {}, NOW)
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


def test_the_whitelist_is_the_parametrize_source():
    """심을 실전에 새로 올리면 자동으로 이 파리티 검사를 받는다.

    목록을 테스트에 손으로 적으면 새 심이 검사 밖으로 빠진다 — 그게 이번
    사고의 부류(사람이 적은 목록)다.
    """
    assert len(TRADEABLE) >= 5  # 2026-12-26 심5 실전 제외로 6 → 5
    assert set(TRAILING_SIMS) <= set(TRADEABLE)
