# -*- coding: utf-8 -*-
"""폰에서 KIS 연결을 재는 측정기와 하루 판정 (폰 이관 1단계).

여기서 통과가 잘못 나오면 돈 경로를 불안정한 폰으로 옮기게 된다. 그래서
빈 날·늦은 시작·겹친 실행이 통과로 새지 않는지를 주로 본다.
"""
import datetime as dt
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
    for t, r, n in rows():
        p.append(str(f), t, r, n)
    assert p.main(['--report', '--log', str(f), '--days', '20261230']) == 0
    assert p.main(['--report', '--log', str(f), '--days', '20261230,20270104']) == 1
    assert '2027-01-04' in capsys.readouterr().out
