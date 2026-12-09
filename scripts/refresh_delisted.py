# -*- coding: utf-8 -*-
"""폐지 종목 목록 — 갱신(기본)과 신선도 점검(`--check`).

왜 둘을 한 스크립트에 두는가: 같은 파일 하나(`data/delisted_kind.csv`)를 쓰고,
그 파일의 `generated` 열이 **유일한 상태**다. 별도 상태 파일을 두면 복원 목록과
배포 목록이 갈리는 사고를 하나 더 만든다(이 레포에 그 이력이 있다).

  python scripts/refresh_delisted.py           # KIND에서 받아 저장(사람이 명령)
  python scripts/refresh_delisted.py --check    # 1년 지났으면 텔레그램 알림
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src import alerts                              # noqa: E402
from src.core import clock                          # noqa: E402
from src.data import delisted                       # noqa: E402

DEFAULT_PATH = os.path.join(
    os.path.abspath(os.path.join(os.path.dirname(__file__), '..')),
    'data', 'delisted_kind.csv')


def check(path: str, log=print) -> int:
    """신선도만 본다 — 네트워크를 쓰지 않는다."""
    now = clock.now()
    gen, rows = delisted.load(path)
    age = delisted.age_days(gen, now.date())
    log(f'[Delisted] 목록 {len(rows)}종목 · generated={gen or "없음"} · '
        f'경과={age if age is not None else "측정 불가"}일 · '
        f'문턱={delisted.STALE_DAYS}일')
    # 파일이 없을 때(age=None, rows=0)도 알린다 — 한 번도 안 받은 상태가
    # "아직 안 낡았다"로 보이면 생존편향이 영구히 남는다.
    stale = (age is None) or (age >= delisted.STALE_DAYS)
    if not stale:
        log('[Delisted] 아직 유효 — 알리지 않는다')
        return 0
    sent = alerts.notify_delisted_stale(gen, age, len(rows), now, log=log)
    log(f'[Delisted] 갱신 알림 발송={sent}')
    return 0


def refresh(path: str, log=print) -> int:
    reasons: dict = {}
    html = delisted.fetch(reasons=reasons)
    if html is None:
        log(f'[Delisted] KIND 조회 실패 — 기존 파일을 건드리지 않는다. {reasons}')
        return 1
    rows = delisted.parse(html)
    if len(rows) < delisted.MIN_ROWS:
        # 짧은 목록으로 덮으면 "고쳤다"는 기록만 남고 실제로는 안 고친 상태가 된다.
        log(f'[Delisted] 파싱 {len(rows)}종목 < 하한 {delisted.MIN_ROWS} — '
            f'포맷이 바뀐 것으로 보고 저장하지 않는다')
        return 1
    gen = clock.date_str()
    n = delisted.save(rows, path, gen)
    by = {}
    for r in rows:
        by[r['market']] = by.get(r['market'], 0) + 1
    log(f'[Delisted] 저장 {n}종목 generated={gen} {by} -> {path}')
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true',
                    help='신선도만 점검하고 1년 지났으면 알린다(네트워크 미사용)')
    ap.add_argument('--path', default=DEFAULT_PATH)
    a = ap.parse_args(argv)
    return check(a.path) if a.check else refresh(a.path)


if __name__ == '__main__':
    raise SystemExit(main())
