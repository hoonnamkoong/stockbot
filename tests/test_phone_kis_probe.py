# -*- coding: utf-8 -*-
"""폰에서 KIS 연결을 재는 측정기와 하루 판정 (폰 이관 1단계).

여기서 통과가 잘못 나오면 돈 경로를 불안정한 폰으로 옮기게 된다. 그래서
빈 날·늦은 시작·겹친 실행이 통과로 새지 않는지를 주로 본다.
"""
import datetime as dt

import pytest

from scripts import kis_preflight
from scripts import phone_kis_probe as p

DAY = dt.date(2026, 12, 30)
OPEN = dt.datetime(2026, 12, 30, 9, 0, 3, tzinfo=p.KST)

def rows(skip=(), bad=None):
    bad = bad or {}
    return [(OPEN + dt.timedelta(minutes=2 * i), bad.get(i, 'ok'), 1)
            for i in range(195) if i not in skip]

def fake_probe(fails, ok):
    def probe(log):
        for _ in range(fails):
            log('x')
        return ok
    return probe

def test_measure_counts_attempts():
    assert p.measure(fake_probe(0, True), lambda: True) == ('ok', 1)
    assert p.measure(fake_probe(2, True), lambda: True) == ('ok', 3)
    assert p.measure(fake_probe(3, False), lambda: True) == ('kis_fail', 3)

def test_wifi_down_is_not_blamed_on_kis():
    assert p.measure(fake_probe(3, False), lambda: False) == ('net_down', 3)

def test_full_day_passes():
    r = p.judge_day(rows(), DAY)
    assert (r['ok'], r['missing'], r['longest_bad'], r['passed']) == (195, 0, 0, True)

def test_threshold_is_192_slots():
    assert p.judge_day(rows(skip=(10, 50, 90)), DAY)['passed'] is True
    assert p.judge_day(rows(skip=(10, 50, 90, 130)), DAY)['passed'] is False

def test_three_bad_slots_in_a_row_fail_even_when_mixed():
    r = p.judge_day(rows(skip=(10,), bad={11: 'kis_fail', 12: 'net_down'}), DAY)
    assert (r['missing'], r['kis_fail'], r['net_down']) == (1, 1, 1)
    assert (r['longest_bad'], r['passed']) == (3, False)

def test_no_data_fails():
    r = p.judge_day([], DAY)
    assert (r['missing'], r['longest_bad'], r['passed']) == (195, 195, False)

def test_late_start_and_early_stop_are_missing():
    r = p.judge_day(rows(skip=(0, 1, 2, 193, 194)), DAY)
    assert (r['missing'], r['passed']) == (5, False)

def test_two_runs_in_one_slot_count_once_and_success_wins():
    extra = [(OPEN + dt.timedelta(seconds=30), 'kis_fail', 3)]
    assert p.judge_day(rows() + extra, DAY)['ok'] == 195

def test_outside_session_and_other_days_are_ignored():
    other = [(OPEN.replace(hour=8), 'ok', 1), (OPEN.replace(hour=15, minute=30), 'ok', 1),
             (OPEN + dt.timedelta(days=1), 'ok', 1)]
    assert p.judge_day(other, DAY)['ok'] == 0

def test_round_trip_skips_truncated_line(tmp_path):
    f = tmp_path / 'log.csv'
    p.append(str(f), OPEN, 'ok', 1)
    with open(f, 'a', encoding='utf-8') as h:
        h.write('2026-12-30T09:0\n')
    p.append(str(f), OPEN, 'kis_fail', 3)
    assert p.read_rows(str(f)) == [(OPEN, 'ok', 1), (OPEN, 'kis_fail', 3)]

def test_report_exit_code_needs_every_day(tmp_path, capsys):
    f = tmp_path / 'log.csv'
    def judge(days):
        return p.main(['--report', '--log', str(f), '--days', days])

    for shift in (0, 5):                                  # 12-30(수), 01-04(월)
        for t, r, n in rows():
            p.append(str(f), t + dt.timedelta(days=shift), r, n)
    assert judge('20261230,20270104,20270105') == 1       # 마지막 날 기록 없음
    assert '2027-01-05' in capsys.readouterr().out
    for t, r, n in rows():
        p.append(str(f), t + dt.timedelta(days=6), r, n)
    assert judge('20261230,20270104,20270105') == 0
    # 날짜를 덜 넣거나 겹쳐 넣어 3일을 채운 것처럼 보이게 할 수 없다
    assert judge('20261230') == 1
    assert judge('20261230,20261230,20261230') == 1


def test_weekend_is_rejected():
    with pytest.raises(SystemExit):
        p.main(['--report', '--days', '20270102'])        # 토요일


def test_online_follows_egress_lookup(monkeypatch):
    """kis_preflight의 실패 문구가 바뀌면 와이파이 장애가 KIS 불통으로 샌다."""
    def down(*a, **k):
        raise OSError
    real = kis_preflight.egress_ip
    monkeypatch.setattr(p, 'egress_ip', lambda: real(opener=down))
    assert p._online() is False
    monkeypatch.setattr(p, 'egress_ip', lambda: '203.0.113.9')
    assert p._online() is True


def test_single_run_records_kst_row_without_ip(tmp_path, monkeypatch, capsys):
    f = tmp_path / 'log.csv'
    monkeypatch.setattr(p, 'egress_ip', lambda: '203.0.113.9')
    monkeypatch.setattr(p, 'measure', lambda: ('ok' if p._online() else 'net_down', 1))
    assert p.main(['--log', str(f)]) == 0
    (at, result, attempts), = p.read_rows(str(f))
    assert (at.utcoffset(), result, attempts) == (dt.timedelta(hours=9), 'ok', 1)
    assert '203.0.113.9' not in capsys.readouterr().out + f.read_text(encoding='utf-8')
