# -*- coding: utf-8 -*-
"""폰에서 KIS에 닿는지 한 번 재서 로컬 파일에 남긴다 (폰 이관 1단계).

    python scripts/phone_kis_probe.py                              # 태스커가 2분마다
    python scripts/phone_kis_probe.py --report --days 20261230     # 판정

TCP 연결만 본다. 키를 읽지 않고 주문·계좌 API를 부르지 않는다. 폰의 출발 IP는
집 IP라 저장도 출력도 하지 않는다.

표준 라이브러리만 쓴다 — 폰에 pip 의존성을 깔지 않고 돌린다.
"""
import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from scripts.kis_preflight import egress_ip, kis_reachable  # noqa: E402
from src.core import clock  # noqa: E402

KST = clock.KST
DEFAULT_LOG = os.path.expanduser('~/kis_probe.csv')
RESULTS = ('ok', 'kis_fail', 'net_down')

SLOT_SEC = 120
SLOTS = 195          # 09:00~15:30, 마지막 칸 15:28
MIN_OK_SLOTS = 192
MAX_BAD_RUN = 2
REQUIRED_DAYS = 3


def _online() -> bool:
    return egress_ip() != '확인 못 함'


def measure(probe=kis_reachable, online=_online) -> tuple[str, int]:
    """(결과, 시도 횟수). 와이파이가 끊긴 것을 KIS 탓으로 적지 않는다."""
    fails = []
    if probe(log=fails.append):
        return 'ok', len(fails) + 1
    return ('kis_fail' if online() else 'net_down'), len(fails)


def append(path: str, now: dt.datetime, result: str, attempts: int) -> None:
    with open(path, 'a', encoding='utf-8') as f:
        f.write(f'{now.isoformat()},{result},{attempts}\n')


def read_rows(path: str) -> list[tuple[dt.datetime, str, int]]:
    """읽을 수 없는 줄은 버린다 — 강제 종료로 잘린 줄이 있을 수 있다."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                at, result, attempts = line.strip().split(',')
                row = (dt.datetime.fromisoformat(at), result, int(attempts))
            except ValueError:
                continue
            if result in RESULTS and row[0].tzinfo:
                out.append(row)
    return out


def judge_day(rows, day: dt.date) -> dict:
    """하루를 2분 칸으로 나눠 센다. 기록이 없는 칸은 누락이지 생략이 아니다."""
    start = dt.datetime.combine(day, dt.time(9), tzinfo=KST)
    slots = ['missing'] * SLOTS
    for at, result, _ in rows:
        i = int((at - start).total_seconds() // SLOT_SEC)
        if 0 <= i < SLOTS and slots[i] != 'ok':
            slots[i] = result
    longest = run = 0
    for s in slots:
        run = 0 if s == 'ok' else run + 1
        longest = max(longest, run)
    out = {k: slots.count(k) for k in (*RESULTS, 'missing')}
    out['longest_bad'] = longest
    out['passed'] = out['ok'] >= MIN_OK_SLOTS and longest <= MAX_BAD_RUN
    return out


def report(path: str, days: list[dt.date]) -> int:
    rows = read_rows(path)
    days = sorted(set(days))
    passed = len(days) >= REQUIRED_DAYS
    for day in days:
        r = judge_day(rows, day)
        passed = passed and r['passed']
        print(f'{day} 성공 {r["ok"]}/{SLOTS} · KIS 불통 {r["kis_fail"]} · '
              f'인터넷 끊김 {r["net_down"]} · 누락 {r["missing"]} · '
              f'최장 연속 {r["longest_bad"]}칸 · {"통과" if r["passed"] else "미통과"}')
    print(f'종합: {"통과" if passed else "미통과"} ({len(days)}일, 요구 {REQUIRED_DAYS}일)')
    return 0 if passed else 1


def _days(text: str) -> list[dt.date]:
    """주말은 거부한다. 평일 휴장일은 여기서 알 수 없어 사람이 뺀다."""
    days = [dt.datetime.strptime(d.strip(), '%Y%m%d').date() for d in text.split(',')]
    if any(d.weekday() >= 5 for d in days):
        raise ValueError('주말')
    return days


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--report', action='store_true', help='날짜별 판정을 본다')
    p.add_argument('--days', type=_days, help='YYYYMMDD,YYYYMMDD,...')
    p.add_argument('--log', default=DEFAULT_LOG)
    a = p.parse_args(argv)
    if a.report:
        if not a.days:
            p.error('--report에는 --days가 필요하다')
        return report(a.log, a.days)
    now = dt.datetime.now(KST)
    result, attempts = measure()
    append(a.log, now, result, attempts)
    print(result, attempts)
    return 0


if __name__ == '__main__':
    sys.exit(main())
