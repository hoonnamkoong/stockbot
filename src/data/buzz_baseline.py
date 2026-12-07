"""종목별 '평상시 게시글 수' 누적 저장소 — 심1의 비율 게이트 입력.

## 왜 생겼나

심1의 진입 조건은 "평상시 대비 2.2배"(`BUZZ_RATIO_MIN`)인데, 2026-11-24 라이브
`sim1_diag_*.csv` 54파일 37,032행 전수에서 `avg_posts`가 **100% 전부 1.0**이었다.
`buzz_ratio == posts`가 되어 그 게이트는 사실상 `posts >= 2.2`였고 바로 뒤의
`posts >= 30`에 흡수됐다 — 배포 이래 한 번도 작동하지 않았다. 남은 절대 개수
조건이 대형주 필터라 진입 18건 중 12건이 삼성전자였다.

원인은 **단계 순서**였다. `orchestrator`에서 Stage 3이 심을 돌리고, Stage 4의
`NotifierWorker._aggregate_multi_day`가 그 키를 만든다 — 생산자가 소비자보다 한
단계 뒤라 구조적으로 도달할 수 없었다.

## 그 함정을 설계로 없앤다

기준선은 **항상 오늘을 뺀** 이전 거래일들에서 계산한다. 그래서 `record()`와
`apply()`의 **순서가 결과를 바꾸지 않는다** — 같은 자리에서 연달아 불러도 된다
(`tests/test_buzz_baseline.py::test_order_of_record_and_apply_does_not_matter`).
오늘을 포함하면 폭발이 자기 기준선을 희석해 배수가 1에 수렴한다. notifier의
`avg_posts`가 정확히 그 모양이었다(삼성전자 `sparkline_posts=[800]*5`, 평균 800,
글 800 → 배수 1.0).

## 소유권과 보존

writer는 **둘**인데 **같은 프로세스·같은 워크플로**다(scraper.yml):
`DataFetcherWorker.run()`(Stage 1)과 `trade_engine.run()`(Stage 3). 순차 실행이고
`record()`가 load()를 먼저 하므로 누적이 보존된다. trading.yml의 60초 루프는
버즈 불필요 심만 돌리고 `DataFetcherWorker`도 타지 않아 이 파일을 쓰지 않는다 —
**두 워크플로**가 같은 누적 파일을 쓰면 lost update가 난다.

Stage 1이 쓰는 이유가 이 저장소의 정의를 정한다. Stage 3의 `candidates`는 버즈
문턱 통과분뿐이라(시각별 20~130, `context.py:_calc_threshold`) 그것만으로는
**조용한 날이 영영 안 쌓인다** — 2026-12-08 실측으로 기록 132건의 최솟값이
41(당시 문턱 40)이었고, `avg_posts`가 '평상시'가 아니라 '이미 시끄러웠던 날들'의
평균이었다. 전수가 존재하는 유일한 지점이 `data_fetcher.process_one`이라
거기서 적는다(`tests/test_buzz_baseline_full_sample.py`가 그 배선을 고정한다).

- 복원: scraper.yml은 런 시작에 `git checkout db-data -- data/`로 data/ 전체를
  받는다. **trading.yml은 2026-11-26부터 아니다** — db-data가 713MB로 커져 그
  복원이 38초가 됐고 3분 예산을 넘겨 장중 런의 99%가 잘렸다. 지금은
  `scripts/db_data_sparse.py`가 정한 범위만 받는다(무거운 계열을 배제한다).
  `buzz_baseline.json`은 그 배제에 걸리지 않아 **여전히 복원되지만, "전체를
  받으니 신경 쓸 필요 없다"는 전제는 더 이상 사실이 아니다** — 이 파일 이름이
  배제 패턴에 걸리게 되면 돈 루프가 기준선을 못 읽는다.
- 배포: scraper.yml이 `for f in data/*.json`으로 올린다(제외 목록에 없다).
- `record()`는 **반드시 먼저 load()** 한다. 새로 시작하면 누적 파일이 매 런
  잘린다 — 배포 목록과 복원 목록이 갈렸을 때 심9-1 매매기록 8건이 2행으로
  줄었던 사고와 같은 모양이다.

파일은 compact JSON으로 쓴다. 후보 유니버스가 날마다 바뀌어 코드가 계속 쌓이고,
db-data 크기가 이미 매매 사이클을 끌어내리고 있다(644MB).

## 측정 불가를 지어내지 않는다

- 이전 거래일이 `MIN_DAYS` 미달이면 `avg_posts`를 **주지 않는다**. 심1이
  `no_buzz_baseline`으로 거른다.
- 과거가 전부 0이면 배수가 무한이다. 바닥값(예: 1.0)을 두면 방금 제거한
  `or 1` 폴백이 그대로 돌아오므로 **측정 불가로 둔다**. 이건 문턱이 아니라
  전략 결정이라 사용자 판단 전까지 손대지 않는다.
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

FILENAME = 'buzz_baseline.json'

# 기준선 창(거래일). notifier의 5일 누적 보드와 같은 길이 — `BUZZ_RATIO_MIN=2.2`가
# 그 창을 전제로 정해진 값이다.
WINDOW_DAYS = 5
# 이보다 적으면 평균을 믿지 않는다. 1~2일 표본으로 '평상시'를 말할 수 없다.
MIN_DAYS = 3
# 창을 완전히 벗어난 코드를 걷어내는 달력 기준. 유니버스 churn으로 코드가
# 무한히 쌓이는 것을 막는다.
RETENTION_DAYS = 30
# 하루 수집 상한. 이 값에 **닿은** 글 수는 절단된 값이라 '그날의 글 수'가
# 아니다 — 진짜 값은 수집을 멈췄으니 어디에도 없다.
#
# 2026-12-07 측정: `posts = 800`인 229행이 `avg_posts`도 정확히 800이라
# `buzz_ratio`가 **1.00에 고정**돼 있었다(그 군의 최댓값도 1.00). 분자와
# 분모가 같이 깎여서다. 비포화군은 p50 0.83이라 1.00 몰림이 서명이다.
#
# `src/core/config.py`의 `SATURATION_POSTS`는 이름이 같지만 **선언만 있고
# 활성 코드에서 아무도 읽지 않는다**(legacy 백업에만 쓰임) — 800의 출처가
# 아니다. 실제 출처는 `data_fetcher.DISCUSSION_MAX_PAGES(8) × 100글/페이지`
# 이고, 둘이 어긋나면 포화 판정이 조용히 틀리므로
# `tests/test_buzz_saturation.py`가 일치를 고정한다. 여기 두는 이유는
# 소비자(기준선·심1)가 파이프라인 워커를 import하지 않게 하기 위함이다.
SATURATION_POSTS = 800


def _path(data_dir: str) -> str:
    return os.path.join(data_dir, FILENAME)


def load(data_dir: str = 'data') -> dict:
    """저장소를 읽는다. 없거나 깨졌으면 빈 저장소 — 기준선 없음과 같게 다룬다."""
    try:
        with open(_path(data_dir), 'r', encoding='utf-8') as f:
            store = json.load(f)
        codes = store.get('codes')
        return {'codes': codes if isinstance(codes, dict) else {}}
    except Exception:
        return {'codes': {}}


def save(store: dict, data_dir: str = 'data') -> None:
    os.makedirs(data_dir, exist_ok=True)
    with open(_path(data_dir), 'w', encoding='utf-8') as f:
        json.dump(store, f, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _prune(codes: dict, today: str) -> dict:
    try:
        cutoff = (date.fromisoformat(today) - timedelta(days=RETENTION_DAYS)).isoformat()
    except ValueError:
        return codes
    out: dict = {}
    for code, by_date in codes.items():
        if not isinstance(by_date, dict):
            continue
        kept = {d: v for d, v in by_date.items() if d >= cutoff}
        for d in sorted(kept, reverse=True)[WINDOW_DAYS + 1:]:
            kept.pop(d)
        if kept:
            out[code] = kept
    return out


def record(candidates: list[dict], today: str, data_dir: str = 'data') -> None:
    """오늘의 종목별 글 수를 적는다. 하루에 한 칸이고, 장중 누적이므로
    마지막 값(그 날 총계에 가장 가까운 값)이 남는다."""
    store = load(data_dir)          # 먼저 읽는다 — 안 그러면 매 런 잘린다
    codes = store['codes']
    for s in candidates or []:
        code = s.get('code')
        n = s.get('recent_posts_count')
        if not code or n is None:
            continue                # 모르는 값을 0으로 적지 않는다(0은 실제 0이다)
        if float(n) >= SATURATION_POSTS:
            # 절단된 값은 '평상시'가 아니다. 적으면 분모가 부풀어 **다른
            # 날**의 비율까지 과소평가된다. 이미 쌓인 날은 건드리지 않는다 —
            # 오늘 포화라고 어제까지의 표본을 버리면 표본이 더 얇아진다.
            continue
        codes.setdefault(code, {})[today] = float(n)
    store['codes'] = _prune(codes, today)
    save(store, data_dir)


def baseline_for(by_date: dict, today: str) -> float | None:
    """오늘을 뺀 최근 `WINDOW_DAYS` 거래일의 평균. 표본 미달이면 None.

    **포화한 날은 읽을 때도 뺀다.** `record()`가 이미 걸러도 저장소에는
    2026-12-07 이전에 적힌 절단값이 남아 있고(`RETENTION_DAYS`가 30일이라
    한 달간 분모로 쓰인다), 그동안 분모가 800으로 부풀어 비율이 1에 눌린
    상태가 유지된다 — 고쳤는데 효과가 한 달 뒤에 나타나는 모양이다.
    읽는 쪽에서 막으면 즉시 반영되고, 쓰는 쪽 필터가 언젠가 빠져도
    방어가 남는다(실측: 65종목 중 포화 기록 보유 2개 = 005930·000660).
    """
    prior = [d for d in sorted((d for d in by_date if d != today), reverse=True)
             if float(by_date[d]) < SATURATION_POSTS][:WINDOW_DAYS]
    if len(prior) < MIN_DAYS:
        return None
    vals = [float(by_date[d]) for d in prior]
    return sum(vals) / len(vals)


def apply(candidates: list[dict], today: str, data_dir: str = 'data') -> tuple[int, int]:
    """후보 dict에 `avg_posts`를 **제자리에서** 넣는다. (적용 수, 전체 수) 반환.

    제자리인 것이 중요하다 — `trade_engine`이 같은 리스트를 페이퍼
    (`_run_simulators`)와 실전(`run_program_trading`) 양쪽에 넘기므로, 여기서
    보강하면 두 경로가 같은 입력을 본다(심 선택 = 실전 동일 동작).
    """
    codes = load(data_dir)['codes']
    applied = total = 0
    for s in candidates or []:
        if not s.get('code'):
            continue
        total += 1
        avg = baseline_for(codes.get(s['code']) or {}, today)
        if avg is not None and avg > 0:
            s['avg_posts'] = avg
            applied += 1
    return applied, total
