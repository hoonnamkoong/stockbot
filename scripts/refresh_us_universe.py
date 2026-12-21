# -*- coding: utf-8 -*-
"""미국 유니버스를 수동으로 갱신한다. **로컬에서만 동작한다.**

나스닥이 GitHub Actions(Azure) 출발 트래픽을 막는다(2026-12-18 확정, 런 50245522298:
read 60초를 줘도 무응답, 대조군 sec.gov는 0.3초에 200). 그래서 `us_eod_watchlist`는
직전 유니버스로 폴백하고, 갱신은 사람이 로컬에서 한다 — 같은 코드가 로컬에서는
0.7초에 993종목을 받는다.

**git을 건드리지 않는다.** 파일만 새로 쓰고 끝낸다. db-data 푸시는 런 사이 창에서
사람이 판단해 한다 — 진행 중인 런에 덮인 사고가 있었다.

**주기는 분기 1회가 기본이다.** 그보다 당길 때는 하나뿐이다: `US 유니버스가
낡았습니다` 알림(일봉 미수신 20건 이상)이 왔을 때. 자주 갱신해서 얻는 이득은 거의
없다 — `MIN_HISTORY_DAYS = 220` 때문에 상장 11개월 미만 종목은 유니버스에 있든
없든 워치리스트에 오르지 못하고, 상장폐지 종목은 일봉이 안 와서 자동으로 탈락한다.
2026-12-18 실측으로 2거래일 차이가 겹침 97.8%(교체 11종목, 전부 시총 1000위 경계를
오가는 기존 종목)였다.

쓰는 법:

    python scripts/refresh_us_universe.py              # data/us_universe.json
    python scripts/refresh_us_universe.py --path <경로>

종료 코드 0은 갱신 성공, 1은 조회 실패(**파일 미변경**)다.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.data.us_universe import (  # noqa: E402
    fetch_us_universe, filter_universe, load_universe, save_universe,
)

DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'us_universe.json')
SHOW_LIMIT = 20


def _report(prev: list[dict], fresh: list[dict]) -> None:
    """무엇이 바뀌는지 보여 준다 — 보고 나서 올릴지 판단할 수 있어야 한다."""
    if not prev:
        print('[갱신] 비교 대상 없음 (기존 파일이 없거나 비어 있다)')
        print(f'[갱신] 새 유니버스 {len(fresh)}종목')
        return

    ps = {r['symbol'] for r in prev}
    fs = {r['symbol'] for r in fresh}
    dropped = sorted(ps - fs)
    added = sorted(fs - ps)
    union = ps | fs
    overlap = len(ps & fs) / len(union) * 100 if union else 0.0

    print(f'[갱신] 이전 {len(ps)}종목 → 이후 {len(fs)}종목 (겹침 {overlap:.1f}%)')
    print(f'[갱신] 빠진 것 {len(dropped)}: {dropped[:SHOW_LIMIT]}'
          + (' …' if len(dropped) > SHOW_LIMIT else ''))
    print(f'[갱신] 새로 든 것 {len(added)}: {added[:SHOW_LIMIT]}'
          + (' …' if len(added) > SHOW_LIMIT else ''))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='미국 유니버스를 수동 갱신한다 (로컬 전용)')
    ap.add_argument('--path', default=DEFAULT_PATH, help='유니버스 JSON 경로')
    args = ap.parse_args(argv)

    # 순서가 계약이다: **먼저 받고, 비어 있지 않은지 확인한 뒤에만 쓴다.**
    # 실패했는데 파일에 손대면 폴백할 원본을 잃는다.
    try:
        fresh = filter_universe(fetch_us_universe(limit=1000))
    except Exception as e:
        print(f'[갱신] 조회 실패({type(e).__name__}: {e}) — 파일을 건드리지 않았다')
        print('[갱신] 로컬에서도 실패하면 네트워크나 나스닥 쪽을 먼저 확인할 것.')
        return 1

    if not fresh:
        # 빈 유니버스를 쓰면 워치리스트 0종목이 정상처럼 보인다.
        print('[갱신] 조회는 됐으나 유니버스가 비었다 — 파일을 건드리지 않았다')
        return 1

    _report(load_universe(args.path), fresh)
    save_universe(fresh, args.path)
    print(f'[갱신] 저장 완료: {args.path}')
    print()
    print('[갱신] git은 건드리지 않았다. 이 파일의 소비자는 **db-data 브랜치뿐**이다 —')
    print('       main에는 추적되지 않으므로 거기 올리지 않으면 런너는 계속 옛 것을 쓴다.')
    print('       main에 커밋하지 말 것(`git add data/`에 쓸려 들어가기 쉽다).')
    print()
    print('       반영 (런 사이 창에서):')
    print('         git clone --branch db-data --depth 1 <repo> /tmp/dbdata')
    print(f'         cp {args.path} /tmp/dbdata/data/us_universe.json')
    print('         cd /tmp/dbdata && git add data/us_universe.json \\')
    print('           && git commit -m "chore(us): 유니버스 수동 갱신" && git push')
    print()
    print('       피할 시간대: us_eod_watchlist(평일 22:00 UTC 전후, 지연 배달 있음)와')
    print('       us_trading이 db-data에 쓰는 동안. 겹치면 푸시가 거부되거나 덮인다.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
