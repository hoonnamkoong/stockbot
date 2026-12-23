# -*- coding: utf-8 -*-
"""심별 일별 자산곡선 — 매매기록과 일봉으로 되살린다. **읽기 전용이다.**

매일 NAV를 저장하지 않아도 된다: 매매기록을 처음부터 다시 돌리면 현금과 보유가
상태 파일과 원 단위까지 일치한다(2026-12-23 실측). 종가는 일봉 패널에서 읽는다.

쓰기:
    git fetch origin db-data
    python scripts/sim_equity_curve.py                       # 전 심 요약
    python scripts/sim_equity_curve.py sim4_bull_daytrading  # 그 심의 일별 표
    python scripts/sim_equity_curve.py --csv curve.csv       # 일별 전체 저장

심을 리셋하면 매매기록이 잘려 그 전 기간은 못 되살린다. **리셋 전에 `--csv`로 남길 것.**

국면은 **직전 거래일에 확정된** 라벨이다. 당일 라벨은 그날 종가로 정해지므로 룩어헤드다.
미국 심은 다루지 않는다(달러 종가가 일봉 패널에 없다).
"""
import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)   # 스크립트는 PYTHONPATH 없이도 돌아야 한다

from src.data import yahoo_daily                     # noqa: E402
from src.strategy.registry import get_sim_registry   # noqa: E402
from src.trade import fees                           # noqa: E402

REGIMES = ('상승', '횡보', '하락')
_CODE = re.compile(r'\(([0-9A-Z]{6})\)\s*$')


def replay(trades, initial_cash):
    """매매기록 → (현금, 보유 {code: 수량}, {YYYYMMDD: 그날 마지막 (현금, 보유)})."""
    cash, pos, eod = float(initial_cash), {}, {}
    for t in sorted(trades, key=lambda r: r['timestamp']):
        code = _CODE.search(t['symbol']).group(1)
        qty, price = float(t['quantity']), float(t['price'])
        if t['action'] == 'BUY':
            cash -= qty * price + fees.buy_cost(qty, price)
            pos[code] = pos.get(code, 0) + qty
        else:
            tax = 0 if code in fees.TAX_EXEMPT_ETF_CODES else fees.SELL_TAX_RATE
            cash += qty * price * (1 - fees.SELL_FEE_RATE - tax)
            pos[code] = pos.get(code, 0) - qty
        pos = {c: q for c, q in pos.items() if q}
        eod[t['timestamp'][:10].replace('-', '')] = (cash, dict(pos))
    return cash, pos, eod


def mismatch(cash, pos, state):
    """복원 결과가 상태 파일과 다르면 이유, 같으면 None."""
    held = {c: float(i['quantity']) for c, i in state['portfolio'].items()}
    if pos != held:
        return f'보유 불일치(복원 {len(pos)}종목 / 상태 {len(held)}종목)'
    if abs(cash - state['cash']) > 1:
        return f"현금 불일치({cash - state['cash']:+,.0f}원)"
    return None


def curve(eod, days, close, initial_cash):
    """첫 거래일부터의 일별 행. 종가를 하나라도 모르면 그날 자산은 None이다."""
    rows, prev, held = [], float(initial_cash), None
    for d in days:
        held = eod.get(d, held)
        if held is None:
            continue
        cash, pos = held
        px = {c: close(d, c) for c in pos}
        equity = None if None in px.values() else sum(q * px[c] for c, q in pos.items())
        nav = None if equity is None else cash + equity
        ret = None if nav is None or prev is None else nav / prev - 1
        rows.append({'date': d, 'cash': cash, 'equity': equity, 'nav': nav, 'ret': ret})
        prev = nav
    return rows


def prior_regime(days, levels):
    """{날짜: 직전 거래일에 확정된 국면}. 채점표에 그날이 없으면 None."""
    out = {}
    for prev, d in zip([None] + days, days):
        lv = levels.get(prev)
        out[d] = None if lv is None else '횡보' if lv == 0 else '상승' if lv > 0 else '하락'
    return out


def _git(*args):
    r = subprocess.run(['git', *args], capture_output=True, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit(f'db-data 읽기 실패: {" ".join(args)} — `git fetch origin db-data` 먼저.')
    return r.stdout.decode('utf-8-sig')


def _csv(path):
    return list(csv.DictReader(io.StringIO(_git('show', f'origin/db-data:{path}'))))


def load_closes(since):
    """일봉 패널의 {(날짜, 코드): 종가}. since가 든 달부터 읽는다."""
    first = f'data/daily_bars_{since[:4]}-{since[4:6]}.csv'
    files = _git('ls-tree', '--name-only', 'origin/db-data', 'data/').split('\n')
    return {(r['date'], r['code']): float(r['close'])
            for f in files if f.startswith('data/daily_bars_') and f >= first
            for r in _csv(f)}


def yahoo_closes(code, since, until):
    """패널에 없는 종목(0126Z0처럼 영문 섞인 코드)의 {날짜: 종가}. 못 받으면 {}.

    패널과 같은 원천이어야 한다. 네이버 일별 종가는 정규장 종가가 아니다 —
    2026-12-23 심4-1을 네이버로 평가하면 +13.05%가 +16.16%로 부푼다.
    """
    for market in yahoo_daily.SUFFIX:
        rows = yahoo_daily.daily_bars(code, market, since, until)
        if rows:
            return {r['date']: float(r['close']) for r in rows}
    return {}


def _pct(v, width=8):
    return f"{'측정불가':>{width - 4}}" if v is None else f'{v * 100:>+{width}.2f}'


def main(argv=None):
    p = argparse.ArgumentParser(description='심별 일별 자산곡선(읽기 전용)')
    p.add_argument('sim', nargs='?', help='심 id — 주면 일별 표를 찍는다')
    p.add_argument('--csv', help='일별 전체를 저장할 경로')
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding='utf-8')

    sims = [s for s in get_sim_registry() if a.sim in (None, s['id'])]
    if not sims:
        raise SystemExit(f'모르는 심: {a.sim}')

    ready = []
    for s in sims:
        trades = _csv(f"data/{os.path.basename(s['csv_file'])}")
        state = json.loads(_git('show', f"origin/db-data:data/{os.path.basename(s['state_file'])}"))
        if not trades:
            print(f"[제외] {s['label']}: 거래 없음")
            continue
        cash, pos, eod = replay(trades, state['initial_cash'])
        why = mismatch(cash, pos, state)
        if why:
            print(f"[제외] {s['label']}: {why} — 매매기록이 온전하지 않다")
            continue
        ready.append((s, eod, state['initial_cash']))
    if not ready:
        return 1

    since = min(min(eod) for _, eod, _ in ready)
    bars = load_closes(since)
    days = sorted({d for d, _ in bars})
    levels = {r['date'].replace('-', ''): int(r['level'])
              for r in _csv('data/regime6_scorecard.csv')}
    regime = prior_regime(days, levels)
    extra = {}   # 패널에 없는 종목의 종가

    def close(day, code):
        if (day, code) in bars:
            return bars[(day, code)]
        if code not in extra:
            extra[code] = yahoo_closes(code, since, days[-1])
        return extra[code].get(day)

    out = []
    print(f"\n일봉 {days[-1]}까지 · 국면은 직전 거래일 확정 · 괄호는 거래일 수")
    print('시작일    누적%    MDD%  ' + ''.join(f'{r}%/일'.ljust(12) for r in REGIMES) + '심')
    for s, eod, initial in ready:
        rows = curve(eod, days, close, initial)
        if not rows:
            print(f"{min(eod)}  아직 일봉이 없다  {s['label']}")
            continue
        for r in rows:
            r['regime'] = regime[r['date']]
            out.append({'sim': s['id'], **r})
        peak, mdd = initial, 0.0
        for r in rows:
            if r['nav'] is not None:
                peak = max(peak, r['nav'])
                mdd = min(mdd, r['nav'] / peak - 1)
        last = rows[-1]['nav']
        cells = ''
        for g in REGIMES:
            v = [r['ret'] for r in rows if r['regime'] == g and r['ret'] is not None]
            cells += f'{sum(v) / len(v) * 100:+.2f}({len(v)})'.ljust(14) if v else '-'.ljust(14)
        unknown = sum(r['nav'] is None for r in rows)
        print(f"{rows[0]['date']}{_pct(last and last / initial - 1)}{_pct(mdd)}  {cells}{s['label']}"
              + (f' · 측정 불가 {unknown}일' if unknown else ''))
        if a.sim:
            print('\n날짜            현금      평가액      총자산     일%  국면')
            for r in rows:
                num = ''.join(f'{r[k]:>12,.0f}' if r[k] is not None else f"{'측정불가':>8}"
                              for k in ('cash', 'equity', 'nav'))
                print(f"{r['date']}{num}{_pct(r['ret'])}  {r['regime'] or '모름'}")

    if a.csv:
        with open(a.csv, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=('sim', 'date', 'cash', 'equity', 'nav', 'ret', 'regime'))
            w.writeheader()
            w.writerows(out)
        print(f'\n저장: {a.csv} ({len(out)}행)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
