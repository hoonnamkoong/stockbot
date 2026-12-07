# -*- coding: utf-8 -*-
"""개장 전 야간 버즈 선별 — 1단계(섀도).

**매매하지 않는다. 유니버스도 바꾸지 않는다.** 산출물을 `adopted_registry`에 쓰지
않으므로 실전 후보 집합이 그대로다 — 돈 경로가 아니다. 목적은 과거가 없는 데이터를
오늘부터 쌓는 것이다(`premarket_data.yml`의 설계 목적과 같다).

**왜**(2026-12-07 실측, `sim1_diag` 59거래일): 심1이 종목을 처음 보는 시각이 중앙
09:52다. 루프는 09:03에 도는데 종목-날짜의 85%가 장중에 새로 편입된다. 선별하는 두
축이 모두 **당일 누적**(`quantTop` 누적 거래량 · `posts` 당일 00:00 이후)이라
09:03에는 분모가 비어 있기 때문이다. 야간 글 수는 **개장 전에 이미 확정**돼 있어
그 지연을 받지 않는다.

**모집단을 급증배수 30보다 넓히는 이유**: 급증배수는 **가격 축**이고 컨셉(버즈로
급등하는 종목의 당일 등락률 중간 구간 진입)은 **버즈 축**이다. 버즈가 가격보다 먼저
뜨는 종목은 급증배수 상위에 없을 수 있어, 교집합만 보면 컨셉을 검증할 수 없다.
`source` 열에 어느 축에서 왔는지 남겨 사후에 가른다.

판정은 최소 20거래일 뒤다. 그 전에 문턱을 매매에 쓰지 않는다 — 효과를 과거
데이터로 측정할 수 없기 때문이다(09시 이전 글 수는 그 종목이 이미 유니버스에 있을
때만 기록돼 있어 선택 편향이 걸린다).
"""
import argparse
import csv
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.core import clock
from src.data import naver_api, night_buzz

COLUMNS = ('date', 'code', 'name', 'market', 'source', 'since',
           'night_posts', 'night_posters', 'posts_per_poster',
           'saturated', 'failed', 'pages', 'prev_close', 'prev_amount',
           'first_post_ts', 'last_post_ts', 'collected_at')

_local = threading.local()


def _session():
    """`new_session()`은 스레드 안전이 아니다 — 스레드마다 하나 만든다."""
    s = getattr(_local, 's', None)
    if s is None:
        s = _local.s = naver_api.new_session()
    return s


def load_surge_universe(path: str) -> dict:
    """`premarket_data.yml`이 만든 급증배수 상위 30(`code,name`)."""
    out = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            code = str(row.get('code') or '').strip().zfill(6)
            if len(code) == 6 and code.isdigit():
                out[code] = {'name': (row.get('name') or '').strip(), 'market': ''}
    return out


def load_amount_universe(limit: int) -> dict:
    """거래대금(거래량 순위) 상위. 개장 전이라 값은 **직전 세션 누적**이다.

    그 가정이 맞는지는 산출물의 `prev_amount`로 드러난다 — 0이나 터무니없이 작은
    값이 나오면 이 원천을 개장 전에 쓸 수 없다는 뜻이고, 첫 런에서 바로 보인다.
    조회가 실패하면 **부분 목록을 전체처럼 쓰지 않는다**(`stock_list`가 None을 준다).
    """
    out = {}
    for market in ('KOSPI', 'KOSDAQ'):
        rows = naver_api.stock_list('quantTop', market, limit)
        if rows is None:
            print(f'[premarket-buzz] {market} 순위 조회 실패 — 그 시장은 건너뛴다')
            continue
        for r in rows:
            out.setdefault(r['code'], {'name': r.get('name') or '', 'market': market,
                                       'prev_close': r.get('price'),
                                       'prev_amount': r.get('amount')})
    return out


def build_population(surge_path: str, top_amount: int) -> dict:
    surge = load_surge_universe(surge_path)
    amount = load_amount_universe(top_amount)
    pop = {}
    for code in set(surge) | set(amount):
        a, s = amount.get(code, {}), surge.get(code, {})
        pop[code] = {
            'name': a.get('name') or s.get('name') or '',
            'market': a.get('market') or s.get('market') or '',
            'prev_close': a.get('prev_close'),
            'prev_amount': a.get('prev_amount'),
            'source': 'both' if (code in surge and code in amount)
                      else ('surge' if code in surge else 'amount'),
        }
    print(f'[premarket-buzz] 모집단 {len(pop)}종목 '
          f'(급증배수 {len(surge)} · 거래대금 {len(amount)} · 교집합 '
          f'{len(set(surge) & set(amount))})')
    return pop


def collect(pop: dict, since: str, workers: int) -> list:
    def one(item):
        code, info = item
        r = night_buzz.night_posts(code, since, session=_session())
        return code, info, r

    rows = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for code, info, r in ex.map(one, sorted(pop.items())):
            rows.append({'code': code, **info, **r})
    return rows


def write_csv(path: str, today: str, since: str, rows: list) -> int:
    now = clock.now().strftime('%Y-%m-%d %H:%M:%S')
    rows = sorted(rows, key=lambda r: (-(r['posts'] or 0), r['code']))  # 호출부가 이미 정렬해도 산출물 순서를 여기서 보장한다
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            ppp = r.get('posts_per_poster')
            w.writerow({
                'date': today, 'code': r['code'], 'name': r.get('name', ''),
                'market': r.get('market', ''), 'source': r.get('source', ''),
                'since': since,
                'night_posts': r['posts'], 'night_posters': r['unique_posters'],
                # 글이 0이면 빈 칸이다. 0으로 채우면 '글 없음'과 '한 사람이 0글'이
                # 같은 값이 된다.
                'posts_per_poster': '' if ppp is None else f'{ppp:.2f}',
                'saturated': int(bool(r['saturated'])),
                'failed': int(bool(r['failed'])), 'pages': r['pages'],
                'prev_close': r.get('prev_close') or '',
                'prev_amount': r.get('prev_amount') or '',
                'first_post_ts': r.get('first_post_ts') or '',
                'last_post_ts': r.get('last_post_ts') or '',
                'collected_at': now,
            })
    os.replace(tmp, path)
    return len(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='개장 전 야간 버즈 선별(수집 전용)')
    p.add_argument('--universe', default='data/premarket_universe.csv',
                   help='급증배수 상위 목록(code,name). 없으면 거래대금 축만 쓴다')
    p.add_argument('-o', '--out', default=None)
    p.add_argument('--top-amount', type=int, default=70)
    p.add_argument('--workers', type=int, default=8,
                   help='종목 사이는 커서가 독립이라 병렬이 가능하다(한 종목 안은 직렬)')
    p.add_argument('--since', default=None, help='창 시작 ISO. 기본은 마지막 개장일 15:30')
    a = p.parse_args(argv)

    today_dt = clock.now().date()
    today = today_dt.strftime('%Y%m%d')
    since = a.since
    if not since:
        try:
            from src.market_calendar import load_calendar
            cal = load_calendar()
        except Exception as e:
            print(f'[premarket-buzz] 달력 로드 실패({e}) — 주말만 건너뛴다')
            cal = {}
        since = night_buzz.window_start(today_dt, cal)
    out = a.out or f'data/premarket_buzz_{today}.csv'

    pop = build_population(a.universe, a.top_amount)
    if not pop:
        print('[premarket-buzz] 모집단 0 — 산출물을 쓰지 않는다')
        return 1

    rows = collect(pop, since, a.workers)
    # CSV와 같은 순서로 찍는다. 로그가 다른 순서면 "상위"를 눈으로 확인할 수 없다.
    rows.sort(key=lambda r: (-(r['posts'] or 0), r['code']))
    n = write_csv(out, today, since, rows)

    got = [r for r in rows if r['posts'] > 0]
    failed = [r for r in rows if r['failed']]
    sat = [r for r in rows if r['saturated']]
    print(f'[premarket-buzz] 창 {since} 이후 · {n}행 기록 → {out}')
    print(f'[premarket-buzz] 글이 있는 종목 {len(got)}/{n} · 포화 {len(sat)} · 조회실패 {len(failed)}')
    for r in rows[:10]:
        print(f'  {r["code"]} {r.get("name","")[:12]:<13} 글 {r["posts"]:>4}'
              f' 작성자 {r["unique_posters"]:>4} {r.get("source","")}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
