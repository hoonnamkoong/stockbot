# -*- coding: utf-8 -*-
"""리베로 나우캐스트 채점판 — 모델별 예측 vs 정답을 하루 단위로 읽는다.

왜 스크립트인가: 채점은 `update_nowcast`/`finalize_eod`가 장중에 자동으로 한다.
문제는 **아무도 읽지 않는 것**이었다 — `calibration_log` 71건이 5개월 동안 쌓여
있었고 상관이 0.27이라는 사실을 아무도 몰랐다. 읽는 길을 코드로 둔다.

쓰기:
    python scripts/libero_scoreboard.py                 # 오늘(KST)
    python scripts/libero_scoreboard.py 2026-12-15      # 특정일
    python scripts/libero_scoreboard.py --days 10       # 최근 N일 모델 비교
    python scripts/libero_scoreboard.py --local         # 로컬 data/ 파일로
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)   # 스크립트는 PYTHONPATH 없이도 돌아야 한다

from src.core.clock import KST  # noqa: E402  (sys.path 설정 뒤라야 import된다)

STATE = 'data/sim_libero_state.json'


def load_state(local: bool) -> dict:
    if local:
        with open(os.path.join(ROOT, STATE), encoding='utf-8') as f:
            return json.load(f)
    r = subprocess.run(['git', 'show', f'origin/db-data:{STATE}'],
                       capture_output=True, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit('db-data에서 상태를 못 읽었다. `git fetch origin db-data` 먼저.')
    return json.loads(r.stdout.decode('utf-8', 'replace'))


def mae(rows) -> float | None:
    """평균절대오차. 표본이 없으면 None — 0으로 적으면 '완벽한 예측'이 된다."""
    if not rows:
        return None
    return sum(abs(e['gap']) for e in rows) / len(rows)


def fmt(v, width=6, suffix='') -> str:
    return f"{'측정불가':>{width}}" if v is None else f'{v:>{width}.2f}{suffix}'


def one_day(state: dict, day: str) -> None:
    log = [e for e in state.get('intraday_score_log', []) if e['date'] == day]
    feats = [f for f in state.get('feature_log', []) if f.get('date') == day]

    print(f'\n{"=" * 70}\n  리베로 채점판 — {day}\n{"=" * 70}')
    if not log:
        print('\n  채점 기록이 없다. 휴장일이거나, 아직 마감 채점(finalize_eod) 전이다.')
        print('  장중이면 EOD 예측은 아직 안 매겨진다 — 정답이 없으니 당연하다.')
    else:
        eod = [e for e in log if e['type'] == 'eod']
        actual = {e['actual'] for e in eod}
        print(f"\n  확정 EOD breadth: "
              f"{', '.join(f'{a:.1f}%' for a in sorted(actual)) or '—'}")

        models = sorted({e['model'] for e in eod})
        slots = sorted({e['made_at'] for e in eod})
        print(f'\n  ── EOD 예측 (행=모델, 열=예측 시각, 값=예측치 / 오차) ──')
        print(f"  {'모델':<14}" + ''.join(f'{s:>14}' for s in slots) + f"{'MAE':>9}")
        print('  ' + '-' * (14 + 14 * len(slots) + 9))
        for m in models:
            cells = []
            for s in slots:
                e = next((x for x in eod if x['model'] == m and x['made_at'] == s), None)
                cells.append('—'.rjust(14) if e is None
                             else f"{e['pred']:.0f} / {e['gap']:+.0f}".rjust(14))
            tag = ' *' if m == 'naive' else '  '
            print(f'  {m:<12}{tag}' + ''.join(cells) + fmt(mae([x for x in eod
                                                                if x['model'] == m]), 9))
        print('\n  * = 정본(대시보드·calibration_log가 읽는 모델)')

        h1 = [e for e in log if e['type'] == 'h1']
        if h1:
            print(f'\n  ── +1h 예측 (정본만) ── MAE {fmt(mae(h1), 1)}  n={len(h1)}')

    if feats:
        keys = [k for k in feats[0] if k not in ('date', 't', 'breadth')]
        print(f'\n  ── 외부 피처 (당일 등락률 %) ──')
        print(f"  {'시각':>6} {'breadth':>8}" + ''.join(f'{k:>10}' for k in keys))
        print('  ' + '-' * (15 + 10 * len(keys)))
        for f in sorted(feats, key=lambda x: x['t']):
            cells = ''.join(f"{'  측정불가' if f.get(k) is None else format(f[k], '+10.2f')}"
                            for k in keys)
            print(f"  {f['t']:>6} {f['breadth']:>8.1f}" + cells)
        missing = sum(1 for f in feats for k in keys if f.get(k) is None)
        total = len(feats) * len(keys)
        print(f'\n  수집 성공 {total - missing}/{total}칸'
              + (f'  ⚠ 결측 {missing}칸' if missing else ''))
    else:
        print('\n  ── 외부 피처 ── 기록 없음'
              ' (2026-12-15 이전이면 정상 — 그날 수집을 시작했다)')


def multi_day(state: dict, days: int) -> None:
    log = [e for e in state.get('intraday_score_log', []) if e['type'] == 'eod']
    if not log:
        raise SystemExit('EOD 채점 기록이 없다.')
    recent = sorted({e['date'] for e in log})[-days:]
    rows = [e for e in log if e['date'] in recent]
    models = sorted({e['model'] for e in rows})
    slots = sorted({e['made_at'] for e in rows})

    print(f'\n{"=" * 70}\n  모델 비교 — 최근 {len(recent)}거래일'
          f' ({recent[0]} ~ {recent[-1]})\n{"=" * 70}')
    print(f'\n  EOD 예측 MAE (낮을수록 좋다)\n')
    print(f"  {'모델':<14}" + ''.join(f'{s:>9}' for s in slots) + f"{'전체':>9}{'n':>6}")
    print('  ' + '-' * (14 + 9 * len(slots) + 15))
    for m in models:
        mine = [e for e in rows if e['model'] == m]
        cells = ''.join(fmt(mae([e for e in mine if e['made_at'] == s]), 9)
                        for s in slots)
        tag = ' *' if m == 'naive' else '  '
        print(f'  {m:<12}{tag}' + cells + fmt(mae(mine), 9) + f'{len(mine):>6}')

    # 정본 대비 일별 클러스터 t — 종목-일을 독립 표본으로 세면 t가 부풀려진다
    base = {(e['date'], e['made_at']): abs(e['gap'])
            for e in rows if e['model'] == 'naive'}
    print(f'\n  정본(naive) 대비 개선 — 일별 클러스터\n')
    for m in models:
        if m == 'naive':
            continue
        per_day: dict[str, list[float]] = {}
        for e in rows:
            if e['model'] != m:
                continue
            b = base.get((e['date'], e['made_at']))
            if b is not None:
                per_day.setdefault(e['date'], []).append(b - abs(e['gap']))
        daily = [sum(v) / len(v) for v in per_day.values()]
        if len(daily) < 2:
            print(f'  {m:<16} 표본 {len(daily)}일 — 판정 불가')
            continue
        mu = sum(daily) / len(daily)
        var = sum((x - mu) ** 2 for x in daily) / len(daily)
        t = mu / ((var / len(daily)) ** 0.5) if var else 0.0
        won = sum(1 for x in daily if x > 0)
        print(f'  {m:<16} {mu:+.2f}%p   t={t:+.2f}   이긴 날 {won}/{len(daily)}')
    print(f'\n  ※ 모델 비교에 필요한 표본은 수십 거래일이다. 며칠치 t는 '
          f'방향만 본다.\n')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('date', nargs='?', help='YYYY-MM-DD (기본: 오늘 KST)')
    ap.add_argument('--days', type=int, help='최근 N거래일 모델 비교')
    ap.add_argument('--local', action='store_true', help='db-data 대신 로컬 data/')
    a = ap.parse_args()

    sys.stdout.reconfigure(encoding='utf-8')
    st = load_state(a.local)
    if a.days:
        multi_day(st, a.days)
    else:
        one_day(st, a.date or datetime.now(KST).strftime('%Y-%m-%d'))
