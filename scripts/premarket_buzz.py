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

**모집단은 급증배수 30 하나다.** 처음엔 거래대금 상위 70을 합쳤는데,
2026-12-08 첫 실런에서 **거래대금 축이 0건**이었다. `stock_list('quantTop')`은
**당일 누적** 거래량으로 순위를 매기므로 08:50에는 분모가 비어 빈 목록을 준다 —
나는 그 원천을 **장 마감 후에** 검증하고 개장 전에 쓴다고 썼다(같은 경로를 같은
시각으로 검사하지 않았다).

대안을 재고 **축을 뺐다**(2026-12-08 실측):

  - `ohlcv_top100.csv`(전일 거래대금)는 **KOSPI top100**이다. 그날 야간 산출물
    30종목 중 그 안에 있는 건 7개뿐이고 1위 코오롱티슈진(KOSDAQ, 1,237글)은
    구조적으로 못 담는다.
  - 더 결정적으로, **거래대금 축은 순위를 밀어낸다.** 같은 창으로 재니 삼성전자
    1,785글·SK하이닉스 1,702글 > 코오롱티슈진 1,226글이다. 그 둘은 파이프라인
    유니버스 **상주**(기준선 저장소에 6/6일)라 애초에 놓치는 종목이 아니고, 심1이
    이미 과선택하는 종목이다. 즉 **놓치지 않는 종목을 데려와 놓치는 종목을 가린다** —
    이 산출물의 목적(횡단면 순위로 누락 종목 찾기)과 반대 방향이다.

**남은 약점**: 급증배수 30은 **가격 축으로 선택된 모집단**이라, 야간 발견이 그
선택에 조건부다. 거래대금 축은 그것을 고치지 못한다(그쪽도 가격·규모 축이다).
제대로 고치는 길은 **전수 수집**이고(KOSPI 575 + KOSDAQ 975 = 1,550종목,
`stock_list('marketValue', mk, 3000)` 상한), 절대 글 수로 줄 세우면 전수여도
대형주가 1·2위이므로 **자기 기준선 대비 상대 순위**가 같이 필요하다. 그 기준선은
전수 수집을 시작하는 날부터 쌓인다. 비용은 실측 기준 약 4분(스텝이 30종목·50페이지에
7초 = 페이지당 실효 1.12s)이라 07:20~08:50 창에 들어가지만, 4분 지속 부하의 실패율을
먼저 재기로 했다. `source` 열은 그때 두 축을 가르기 위해 남겨 둔다.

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

# `market`·`prev_close`·`prev_amount`는 2026-12-08에 뺐다. 세 열은 거래대금 축에서만
# 채워졌고(급증배수 CSV는 컬럼이 `code,name` 둘뿐이다) 그 축을 뺐으므로 **영원히 빈
# 칸**이 된다. 채울 수 없는 열을 남기면 '측정 불가'와 '그냥 빈 값'이 섞인다.
# `source`는 남긴다 — 전수 수집이 들어오면 두 축을 가를 자리다.
COLUMNS = ('date', 'code', 'name', 'source', 'since',
           'night_posts', 'night_posters', 'posts_per_poster',
           'saturated', 'failed', 'pages',
           'first_post_ts', 'last_post_ts', 'collected_at')

# 모집단이 이보다 작으면 **조용히 넘기지 않는다.** 급증배수 상위는 30 설계인데,
# 2026-12-08에 거래대금 축이 0건으로 죽어 모집단이 100→30이 됐는데도 경고가 0줄
# 이었다 — `if not pop`은 **전체가 비었을 때만** 걸려서 한 축의 전멸을 못 봤다.
MIN_POPULATION = 10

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


def build_population(surge_path: str) -> dict:
    """급증배수 상위(= `premarket_data.yml`이 만든 전일 거래대금 급증배수 상위 30).

    축이 하나뿐이라 `source`는 전부 `surge`다. 그래도 열을 남기는 이유는 머리말에
    적었다(전수 수집이 들어오면 두 축을 가른다).
    """
    surge = load_surge_universe(surge_path)
    pop = {code: {'name': info.get('name', ''), 'source': 'surge'}
           for code, info in surge.items()}
    print(f'[premarket-buzz] 모집단 {len(pop)}종목 (급증배수 {len(surge)})')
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
                'source': r.get('source', ''), 'since': since,
                'night_posts': r['posts'], 'night_posters': r['unique_posters'],
                # 글이 0이면 빈 칸이다. 0으로 채우면 '글 없음'과 '한 사람이 0글'이
                # 같은 값이 된다.
                'posts_per_poster': '' if ppp is None else f'{ppp:.2f}',
                'saturated': int(bool(r['saturated'])),
                'failed': int(bool(r['failed'])), 'pages': r['pages'],
                'first_post_ts': r.get('first_post_ts') or '',
                'last_post_ts': r.get('last_post_ts') or '',
                'collected_at': now,
            })
    os.replace(tmp, path)
    return len(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='개장 전 야간 버즈 선별(수집 전용)')
    p.add_argument('--universe', default='data/premarket_universe.csv',
                   help='급증배수 상위 목록(code,name). 이게 모집단의 유일한 원천이다')
    p.add_argument('-o', '--out', default=None)
    p.add_argument('--min-population', type=int, default=MIN_POPULATION,
                   help='이보다 작으면 산출물을 쓰지 않고 실패한다(조용한 축소 방지)')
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

    pop = build_population(a.universe)
    if len(pop) < a.min_population:
        # **빈 목록을 실패와 같이 다룬다.** 0건만 보던 가드는 한 축의 전멸을
        # 못 봤다(2026-12-08). 모집단이 줄어든 산출물은 다른 날과 횡단면 비교가
        # 안 되므로, 쓰고 넘어가는 것이 안 쓰는 것보다 나쁘다.
        print(f'[premarket-buzz] 모집단 {len(pop)}종목 < 최소 {a.min_population} — '
              f'원천({a.universe})이 비었거나 줄었다. 산출물을 쓰지 않는다')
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
