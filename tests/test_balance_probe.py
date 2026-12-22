"""잔고 조회 실패 집계 — 원장에 세고(program_trader) 브리핑이 읽는다(daily_brief).

2026-12-22에 KIS 연결 타임아웃으로 198 사이클 중 18건이 잔고 조회에서 skip됐는데,
워크플로는 전부 초록이라 사람은 EOD 실패 알림을 따라 들어가서야 알았다. 그 9%가
30%로 악화되는 걸 사람이 알아채게 하는 것이 이 집계의 목적이다.
"""

import sys, os, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from datetime import datetime

from src.pipeline.workers.program_trader import (
    BALANCE_PROBE_KEY, bump_balance_probe, read_balance_probe, _release_payload,
)
from src.pipeline.daily_brief import _balance_probe_block, build_daily_brief

DAY = '2026-12-22'


# ── 세는 쪽 ───────────────────────────────────────────────────────────────
def test_bump_counts_success_as_tried_only():
    ledger = {}
    bump_balance_probe(ledger, DAY, True)
    assert ledger[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 1, 'failed': 0}


def test_bump_counts_failure_in_both():
    ledger = {}
    bump_balance_probe(ledger, DAY, False)
    assert ledger[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 1, 'failed': 1}


def test_bump_accumulates_across_cycles():
    ledger = {}
    for ok in (True, False, True, True, False):
        bump_balance_probe(ledger, DAY, ok)
    assert ledger[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 5, 'failed': 2}


def test_bump_resets_on_new_day():
    """어제 수치가 오늘 분모에 섞이면 비율이 거짓이 된다."""
    ledger = {BALANCE_PROBE_KEY: {'date': '2026-12-21', 'tried': 198, 'failed': 18}}
    bump_balance_probe(ledger, DAY, True)
    assert ledger[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 1, 'failed': 0}


def test_bump_tolerates_corrupt_probe():
    """원장이 손상돼 있어도 집계가 예외로 사이클을 죽이면 안 된다."""
    for junk in (None, 'x', 42, []):
        ledger = {BALANCE_PROBE_KEY: junk}
        bump_balance_probe(ledger, DAY, False)
        assert ledger[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 1, 'failed': 1}


def test_probe_survives_lock_release():
    """락만 비우고 나가는 경로(_release_lock)가 집계를 같이 저장해야 한다 —
    잔고 실패는 **전부** 그 경로로 나가므로, 안 실리면 실패가 하나도 안 세어진다."""
    ledger = {'lock_run_id': 'r1', 'lock_at': 'now'}
    bump_balance_probe(ledger, DAY, False)
    out = _release_payload(ledger)
    assert out['lock_run_id'] is None
    assert out[BALANCE_PROBE_KEY] == {'date': DAY, 'tried': 1, 'failed': 1}


# ── 읽는 쪽 ───────────────────────────────────────────────────────────────
def test_read_probe_distinguishes_missing_from_failure(monkeypatch):
    from src.trade import secret_store

    # 조회 실패 → None(측정 불가). {}로 읽으면 화면이 '실패 0건'으로 보인다.
    monkeypatch.setattr(secret_store, 'fetch_text', lambda p, log=print: (None, None))
    assert read_balance_probe(log=lambda *_: None) is None

    # 파일 없음 → {}(집계 없음)
    monkeypatch.setattr(secret_store, 'fetch_text', lambda p, log=print: ('', None))
    assert read_balance_probe(log=lambda *_: None) == {}

    # 집계 키가 없는 원장 → {}
    monkeypatch.setattr(secret_store, 'fetch_text',
                        lambda p, log=print: (json.dumps({'positions': {}}), None))
    assert read_balance_probe(log=lambda *_: None) == {}


def test_write_read_roundtrip_agrees_on_the_key(monkeypatch):
    """세는 쪽과 읽는 쪽이 같은 키를 쓰는지 — 둘이 다른 모듈에 있으니 여기서 묶는다."""
    from src.trade import secret_store

    ledger = {'positions': {}}
    for ok in [True] * 180 + [False] * 18:
        bump_balance_probe(ledger, DAY, ok)
    monkeypatch.setattr(secret_store, 'fetch_text',
                        lambda p, log=print: (json.dumps(ledger), None))

    probe = read_balance_probe(log=lambda *_: None)
    assert _balance_probe_block(probe, DAY) == ['🔌 잔고 조회 실패   18/198 (9%)']


# ── 보여 주는 쪽 ──────────────────────────────────────────────────────────
def test_block_shows_unmeasurable_on_read_failure():
    assert _balance_probe_block(None, DAY) == ['🔌 잔고 조회 집계: 측정 불가 (원장 조회 실패)']


def test_block_is_silent_without_todays_numbers():
    """프로그램 매매 OFF·집계 없음·어제 집계 — 0을 지어내지 않고 줄을 안 낸다."""
    assert _balance_probe_block({}, DAY) == []
    assert _balance_probe_block({'date': '2026-12-21', 'tried': 198, 'failed': 18}, DAY) == []
    assert _balance_probe_block({'date': DAY, 'tried': 0, 'failed': 0}, DAY) == []


def test_block_shows_zero_failures():
    """실패 0건이어도 보여 준다 — 계측이 살아 있다는 증거가 이 기능의 요점이다."""
    assert _balance_probe_block({'date': DAY, 'tried': 198, 'failed': 0}, DAY) == \
        ['🔌 잔고 조회 실패   0/198 (0%)']


def test_brief_includes_the_line_under_the_account_block():
    msg = build_daily_brief(
        {'deposit': 1_000_000, 'holdings': []}, [], datetime(2026, 12, 22, 15, 0), '15:00',
        {'date': DAY, 'tried': 198, 'failed': 18})
    lines = msg.split('\n')
    assert '🔌 잔고 조회 실패   18/198 (9%)' in lines
    assert lines.index('🔌 잔고 조회 실패   18/198 (9%)') > lines.index('💼 실전 계좌 (KIS)')


def test_brief_omits_the_line_when_caller_passes_nothing():
    """집계를 안 넘긴 기존 호출부는 줄이 늘지 않는다."""
    msg = build_daily_brief({'deposit': 1_000_000, 'holdings': []}, [],
                            datetime(2026, 12, 22, 15, 0), '15:00')
    assert '잔고 조회 실패' not in msg
    assert '측정 불가' not in msg
