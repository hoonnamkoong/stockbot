# -*- coding: utf-8 -*-
"""비선택 일봉 패널 수집 — KOSPI+KOSDAQ 전수. **1단계는 수집 전용이다.**

## 무엇을 고치는 것인가

연구·백테스트가 쓸 일봉이 `ohlcv_top100.csv`(KOSPI top100)뿐이어서, 코스닥
중소형을 포함한 횡단면 측정을 할 수 없었다. 분봉(`minute_*.csv`)은 봇이 보던
종목만 담아 **일중 평균 +4.247%**인 급등 선택 표본이라 벤치마크가 못 된다
(비선택 ohlcv는 −0.002%). 그 섞인 패널로 낸 첫 측정이 t=−13.37을 냈고 전부
**모집단 혼합 결함**이었다 — 전략이 아니라 수집 정책을 쟀다.

**심은 이 산출물을 읽지 않는다.** 전략 입력 교체는 사람 판정 범위이고, 1단계에
섞으면 어느 변경이 효과를 냈는지 가릴 수 없다.

## 멱등성이 이 스크립트의 핵심 설계다

매 런이 **최근 `--recent` 거래일을 다시 받아 `(date, code)`로 덮어쓴다.**
그래서:
  - cron이 드롭돼 하루를 건너뛰어도 다음 런이 메운다(이 레포는 고빈도 cron이
    실제로 0회 발화한 이력이 있다).
  - 장중에 잘못 잡힌 당일 봉이 있어도 다음 런이 정정한다.
  - 같은 날 두 번 돌아도 결과가 같다.

**덮어쓰기는 선착순의 정반대다.** `ohlcv_top100`은 가격을 선착순으로 확정해
(PR #126) 잠정 바가 하룻밤 남는 일이 있었다. 여기서는 늦게 온 값이 이긴다.

## 쓰지 않는 것

- `adjclose` — 분할 조정값과 미조정값을 섞으면 갭이 생긴다. raw OHLC만 쓴다.
- 폐지 종목 — 현재 상장 목록으로 모집단을 잡으므로 **생존편향이 남아 있다.**
  해결은 KIND `searchType=14`(폐지 1,884개)를 따로 받는 것이고 2단계다.
  연구 창이 3개월일 때 영향이 작아 미뤘다. 창을 넓히면 먼저 해결해야 한다.
- 조회 실패를 0으로 채우는 것 — 그 행을 안 쓴다.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.core import clock, net                      # noqa: E402
from src.data import naver_api, yahoo_daily          # noqa: E402

COLUMNS = ('date', 'code', 'market', 'open', 'high', 'low', 'close', 'volume')

# 전수를 받으려면 페이지 상한을 올려야 한다 — 기본 10페이지는 시장당 raw 1,000행에서
# 끊겨 KOSPI 575/908 · KOSDAQ 975/1,763만 들어왔다(2026-12-09 실측). 실측 소요
# 페이지는 KOSPI 25 · KOSDAQ 19이고, 40은 상장 증가 여유다.
LIST_MAX_PAGES = 40

# `stock_only=True`가 ETF·ETN을 전부 버리므로(KOSPI에 1,213종목) 매매 대상인 것만
# 명시적으로 더한다. **전수 수집은 효용이 0이다** — 1,213종목을 받아도 심이 고를
# 수 있는 건 아래 10종뿐이다.
#
# 목록의 근거는 "선언된 유니버스"다. 매매 대상이냐가 아니라 **심 코드가 코드로
# 적어 둔 종목이냐**로 고른다 — 심6·15·16이 지금 `tradeable: false`라서 하나도
# 사지 않지만, 성과를 재지 못하면 존치/폐기를 판정할 수 없고 그 판정에 일봉이
# 필요하다(사용자 결정 2026-12-09: "ETF 9종만 지정 수집해 측정부터").
#   sim6_bear_hedge.ASSETS + CASH_ETF → 069500·360750·148070·411060·305080·357870
#   sim15_adm.JUDGE_ASSETS + SAFE_ASSET → 133690 (069500·148070은 위와 겹침)
#   sim16_adm_leveraged.LEVERAGED_FOR  → 122630·418660
# 여기에 인버스 114800을 더해 10종. 이 목록을 늘릴 때는 심 코드의 상수에서
# 뽑을 것 — 손으로 고르면 빠진다(레슨: 손목록은 네 번 빠졌다).
#
# 9종 전부 야후에 adjclose까지 있다(2026-12-09 실측). 다만 **창이 갈린다** —
# 069500은 4,903행(2007-01-29~)인데 357870은 840행(2023-06-29~)뿐이다. 심6
# GTAA 6종이 모두 존재하는 구간은 2023-06-29 이후이므로, 그 전 구간의 성과는
# 대리 연장 없이는 측정할 수 없다. 창을 확인하지 않고 전구간 백테스트를 돌리면
# 짧은 자산이 조용히 빠진 채 결과가 나온다.
ETF_CODES = {
    '114800': 'KOSPI',   # KODEX 인버스 (상장 2009-09-16, 4,209행)
    '069500': 'KOSPI',   # KODEX 200                      4,903행 2007-01-29~
    '122630': 'KOSPI',   # KODEX 레버리지                  4,132행 2010-02-22~
    '133690': 'KOSPI',   # TIGER 미국나스닥100             3,969행 2010-10-18~
    '148070': 'KOSPI',   # KIWOOM 국고채10년               3,718행 2011-10-20~
    '305080': 'KOSPI',   # TIGER 미국채10년선물            2,028행 2018-08-30~
    '360750': 'KOSPI',   # TIGER 미국S&P500                1,551행 2020-08-07~
    '411060': 'KOSPI',   # ACE KRX금현물                   1,217행 2021-12-15~
    '418660': 'KOSPI',   # TIGER 미국나스닥100레버리지(합성) 1,173행 2022-02-22~
    '357870': 'KOSPI',   # TIGER CD금리투자KIS               840행 2023-06-29~
}

# 모집단 하한. 이보다 한참 작으면 `stock_list`가 부분 응답을 준 것이다. 줄어든
# 패널은 다른 날과 횡단면 비교가 안 되므로 **쓰고 넘어가는 것이 안 쓰는 것보다 나쁘다.**
#
# 2026-12-09에 값을 고쳤다. 옛 값 1_200은 **절단된 모집단**(1,552 = KOSPI 575 +
# KOSDAQ 977)을 기준으로 잡은 것이어서, 페이지 상한을 풀어 전수 2,672종목
# (KOSPI 908 + KOSDAQ 1,763 + ETF 10)이 된 뒤에는 절반이 사라져도 발동하지 않는다.
# 가드가 한 번도 발동하지 못하는 값이면 가드가 아니다.
MIN_POPULATION = 2_400

# 수집 성공률 하한. 이보다 낮으면 그날 횡단면이 기울어 벤치마크가 못 된다.
MIN_SUCCESS_RATE = 0.90

# 당일 봉이 확정되는 시각(KST, HHMM). 정규장 15:30 + 종료 동시호가 체결·반영
# 여유 10분. 이 전에 받은 당일 봉은 **진행 중인 값**이다 — 2026-12-08 11:36
# 실측에서 야후가 삼성전자 20261208 종가 185,000 · 거래량 485만(정규장 전량의
# 약 1/3)을 줬다. 그걸 쓰면 그날 전 종목의 일중 수익률이 틀린다.
SETTLE_HHMM = 1540

_local = threading.local()


def _session():
    s = getattr(_local, 's', None)
    if s is None:
        s = _local.s = naver_api.new_session()
    return s


def population() -> dict:
    """`{code: market}` — KOSPI+KOSDAQ 전수 + 매매 대상 ETF. 선별하지 않는 것이 요점이다."""
    pop = {}
    for market in ('KOSPI', 'KOSDAQ'):
        rows = naver_api.stock_list('marketValue', market, 3000,
                                    max_pages=LIST_MAX_PAGES) or []
        for r in rows:
            pop.setdefault(r['code'], market)
        print(f'[daily-bars] {market} {len(rows)}종목')
    # 목록 뒤에 더한다 — setdefault가 아니라 update인 이유는 없다(코드가 겹치지
    # 않는다). 겹치면 시장 표기가 ETF 쪽으로 통일되는 편이 안전하다.
    pop.update(ETF_CODES)
    print(f'[daily-bars] ETF {len(ETF_CODES)}종목 (매매 대상만)')
    return pop


def collect(pop: dict, since: str, until: str, workers: int) -> tuple[list, dict]:
    """(행 목록, 집계). 실패한 종목의 행은 하나도 넣지 않는다.

    실패는 **일시적이다** — 2026-12-08 실측에서 같은 창을 세 번 돌리니 매번
    3종목이 HTTP 404였는데 **매번 다른 종목**이었고, 두 번째 런이 첫 런의
    결손을 메웠다. 그래서 병합은 덮어쓰기이자 **누적**이어야 한다.
    """
    reasons: dict = {}
    stat = Counter()
    rows: list[dict] = []
    failed: list[str] = []
    lock = threading.Lock()

    def one(item):
        code, market = item
        got = yahoo_daily.daily_bars(code, market, since, until,
                                     session=_session(), reasons=reasons)
        return code, market, got

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for code, market, got in ex.map(one, sorted(pop.items())):
            if got is None:
                stat['실패'] += 1
                failed.append(code)
                continue
            stat['성공'] += 1
            if not got:
                stat['봉없음'] += 1          # 신규상장·거래정지 — 실패가 아니다
            with lock:
                for b in got:
                    rows.append({**b, 'code': code, 'market': market})
    return rows, {'stat': stat, 'reasons': reasons, 'failed': failed}


def merge_write(data_dir: str, rows: list[dict]) -> dict:
    """월별 파일에 `(date, code)` 키로 **덮어쓰기** 병합. 반환: 월→행수.

    기존 파일을 읽어 사전에 올리고 새 행으로 덮은 뒤 전체를 다시 쓴다. 월 파일이
    1,552×21 ≈ 33,000행(약 1.6MB)이라 통째로 다시 써도 싸고, 부분 갱신보다
    **원자적**이다(`os.replace`).
    """
    by_month: dict[str, dict] = defaultdict(dict)
    months = {r['date'][:6] for r in rows}

    for m in months:
        path = os.path.join(data_dir, f'daily_bars_{m[:4]}-{m[4:]}.csv')
        if os.path.exists(path):
            with open(path, encoding='utf-8-sig', newline='') as f:
                for r in csv.DictReader(f):
                    if r.get('date') and r.get('code'):
                        by_month[m][(r['date'], r['code'])] = r

    for r in rows:
        m = r['date'][:6]
        by_month[m][(r['date'], r['code'])] = {
            'date': r['date'], 'code': r['code'], 'market': r['market'],
            'open': f"{r['open']:.0f}", 'close': f"{r['close']:.0f}",
            # 고·저·거래량은 없으면 **빈 칸**이다. 0으로 채우면 '측정 불가'와
            # '값이 0'이 같은 값이 된다.
            'high': '' if r.get('high') is None else f"{r['high']:.0f}",
            'low': '' if r.get('low') is None else f"{r['low']:.0f}",
            'volume': '' if r.get('volume') is None else str(r['volume']),
        }

    out = {}
    os.makedirs(data_dir, exist_ok=True)
    for m, table in sorted(by_month.items()):
        path = os.path.join(data_dir, f'daily_bars_{m[:4]}-{m[4:]}.csv')
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction='ignore')
            w.writeheader()
            for key in sorted(table):
                w.writerow(table[key])
        os.replace(tmp, path)
        out[m] = len(table)
    return out


def window(recent: int, since: str | None, until: str | None) -> tuple[str, str]:
    """수집 창. `--since`가 있으면 그대로(백필), 없으면 최근 `recent` 일.

    달력으로 `recent`일을 빼는 것은 거래일이 아니라 **달력일**이다 — 거래일
    달력에 의존하지 않는 쪽이 낫다. 주말·연휴가 끼면 거래일이 더 적게 들어오고,
    그건 멱등 재수집이 메운다. 넉넉하게 잡는 쪽이 싸다(종목당 1콜은 창 폭과
    무관하게 같다).
    """
    now = clock.now()
    u = until or now.strftime('%Y%m%d')
    if since:
        return since, u
    import datetime as _dt
    s = (now - _dt.timedelta(days=max(recent, 1))).strftime('%Y%m%d')
    return s, u


def drop_unsettled(rows: list[dict], now) -> tuple[list[dict], int]:
    """확정 전 당일 봉을 버린다. 반환: (남은 행, 버린 수).

    0으로 채우거나 추정하지 않고 **그 날을 빼는** 이유: 진행 중인 종가는
    '틀린 값'이지 '없는 값'이 아니라서, 써 두면 다음 런이 덮기 전까지 조용히
    맞는 값처럼 보인다. 멱등 재수집이 다음 런에 제대로 채운다.
    """
    if now.hour * 100 + now.minute >= SETTLE_HHMM:
        return rows, 0
    today = now.strftime('%Y%m%d')
    keep = [r for r in rows if r['date'] < today]
    return keep, len(rows) - len(keep)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='비선택 일봉 패널 수집(수집 전용)')
    p.add_argument('--data-dir', default='data')
    p.add_argument('--since', help='YYYYMMDD — 주면 백필 모드')
    p.add_argument('--until', help='YYYYMMDD — 기본은 오늘')
    p.add_argument('--recent', type=int, default=10,
                   help='--since 없을 때 최근 며칠(달력일)을 다시 받을지. '
                        '덮어쓰기라 겹쳐 받는 것이 안전하다')
    p.add_argument('--workers', type=int, default=4,
                   help='야후 레이트리밋 여유를 두고 보수적으로')
    p.add_argument('--min-population', type=int, default=MIN_POPULATION)
    a = p.parse_args(argv)

    since, until = window(a.recent, a.since, a.until)
    print(f'[daily-bars] 창 {since} ~ {until} · 워커 {a.workers}')

    pop = population()
    if len(pop) < a.min_population:
        print(f'[daily-bars] 모집단 {len(pop)}종목 < 최소 {a.min_population} — '
              f'stock_list가 부분 응답을 줬다. 산출물을 쓰지 않는다')
        return 1
    print(f'[daily-bars] 모집단 {len(pop)}종목')

    rows, info = collect(pop, since, until, a.workers)
    stat, reasons, failed = info['stat'], info['reasons'], info['failed']
    done = stat['성공'] + stat['실패']
    rate = stat['성공'] / done if done else 0.0
    print(f'[daily-bars] 성공 {stat["성공"]} · 실패 {stat["실패"]} '
          f'({rate*100:.1f}%) · 봉없음 {stat["봉없음"]} · 행 {len(rows):,}')
    if reasons:
        print(f'[daily-bars] 실패 사유: {dict(sorted(reasons.items()))}')
    if failed:
        # 집계만 남기면 '매번 같은 3종목'과 '매번 다른 3종목'을 구분할 수 없다.
        # 전자는 심볼 매핑 결함이고 후자는 일시 실패다 — 대응이 다르다.
        print(f'[daily-bars] 실패 종목(최대 20): {sorted(failed)[:20]}')

    now = clock.now()
    rows, dropped = drop_unsettled(rows, now)
    if dropped:
        print(f'[daily-bars] 확정 전 당일({now.strftime("%Y%m%d")}) 봉 {dropped}행 '
              f'버림 — 지금 {now.strftime("%H:%M")} < {SETTLE_HHMM//100:02d}:'
              f'{SETTLE_HHMM%100:02d}. 다음 런이 채운다')

    if rate < MIN_SUCCESS_RATE:
        print(f'[daily-bars] 성공률 {rate*100:.1f}% < {MIN_SUCCESS_RATE*100:.0f}% — '
              f'그날 횡단면이 기울어 벤치마크가 못 된다. 산출물을 쓰지 않는다')
        return 1
    if not rows:
        if dropped:
            # 창이 확정 전 당일 하나뿐이었다. 가드가 제 일을 한 것이지 고장이
            # 아니다 — 여기서 1을 내면 바로 위에서 '다음 런이 채운다'고 말해
            # 놓고 🚨 알림을 쏜다(2026-12-16 런 49711310281). 장중에
            # `--since <오늘>`로 백필을 돌리면 매번 난다.
            print('[daily-bars] 쓸 행이 없다 — 창이 확정 전 당일뿐이다. '
                  '다음 런이 채운다')
            return 0
        print('[daily-bars] 쓸 행이 없다 — 창에 거래일이 없거나 전부 실패했다')
        return 1

    wrote = merge_write(a.data_dir, rows)
    for m, n in sorted(wrote.items()):
        print(f'[daily-bars] daily_bars_{m[:4]}-{m[4:]}.csv — {n:,}행')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
