"""StockBot 실전 매매 진입점 — 태스커가 직접 부르는 워크플로의 본체.

================================================================
왜 매매가 스크래핑의 상위에 있는가
================================================================
예전에는 태스커가 scraper.yml을 부르고 그 안에서 매매가 곁다리로 돌았다.
그래서 스크래핑이 매매를 세 가지 방식으로 방해했다.

  1. concurrency 그룹이 같아, 4분짜리 스크래핑 런이 도는 동안 들어온 트리거가
     대기열에 밀려 취소됐다 — 2026-08-07 실측으로 하루 196런 중 26런(13%)이
     그렇게 사라졌고, 그만큼 매매 사이클이 통째로 없어졌다.
  2. 같은 프로세스라 스크래핑이 느려지면 매매도 같이 늦었다.
  3. 스크래퍼가 죽으면 매매도 죽었다.

이제 방향이 뒤집혔다. 태스커 → **이 워크플로** → (필요할 때만) scraper.yml.
매매가 스크래핑을 기다리지 않고, 스크래퍼가 죽어도 매매와 국면은 살아 있다.

================================================================
2분 트리거로 1분 매매를 얻는 방법
================================================================
태스커 최소 간격이 2분이다. 그런데 새 런을 띄우는 데만 셋업이 든다
(체크아웃·pip·db-data 페치). 그래서 "매분 새 런"은 물리적으로 불가능하다.

대신 런 하나가 셋업을 **한 번만** 내고 안에서 여러 바퀴 돌 수 있게 설계했다.

    t=0     런 시작 → 셋업
    t≈20s   1바퀴
    t≈80s   2바퀴          (TRADE_INTERVAL_SEC = 60)
    t≈85s   배포 후 종료    (LOOP_BUDGET_SEC)
    t=120s  다음 태스커 트리거 → 새 런

⚠ **위 타임라인은 설계 의도이고, 2026-08-19 이후 사실이 아니다.** 그날 버즈 불필요
심 전체를 이 루프로 옮기면서(유니버스 공유 보강) 1바퀴가 25초를 넘겼고, 그때부터
**2바퀴는 한 번도 돌지 않았다.** `has_budget_for_another_turn`이 `e + 60 <= 85`이므로
2바퀴에는 1바퀴가 **25초 안에** 끝나야 하는데 실측은 71~88초다:

    2026-11-19  루프 예산 소진(71/85초) · TradeLoop 완료 (1바퀴)
    2026-11-25  루프 예산 소진(77/85초) · TradeLoop 완료 (1바퀴)
    2026-11-26  루프 예산 소진(88/85초) · TradeLoop 완료 (1바퀴)  ← 예산도 넘겼다

**즉 실효 매매 주기는 60초가 아니라 트리거 간격(2분)이다.** 아무도 몰랐던 이유는
"예산 소진"이 매 런 찍혀 정상 종료로 읽혔기 때문이다 — 옆의 `(1바퀴)`가 3개월 내내
답을 들고 있었다.

그래서 `LOOP_BUDGET_SEC`는 이름과 달리 **예산이 아니라 "다음 바퀴 허가 게이트"**다.
이 값을 올려 바퀴를 늘리는 산수는 성립하지 않는다(140으로 올려도 3바퀴에는 1바퀴가
20초 안에 끝나야 한다). 바퀴를 늘리려면 1바퀴 자체를 줄여야 하고, 그 시간의 과반은
공유 보강의 KIS 유량제한(`trade_engine._pace`, 종목당 0.35초 상수)이다.

잡 전체는 셋업+루프+배포가 태스커 간격(120초)을 넘지 않아야 한다 — 넘으면 다음
트리거와 겹치고, 겹치면 concurrency가 하나를 취소해 사이클이 사라진다.
2026-11-26에 그 합이 182초가 되어 장중 런의 99%가 잘렸다.

================================================================
여기서 하지 않는 것
================================================================
  - **스크래핑·AI·텔레그램**: scraper.yml 소관. 이 워크플로는 그걸 깨우기만 한다.
  - **나머지 페이퍼 심**: 전 심을 60초마다 돌리면 예산을 넘긴다. 실전이 돌린 심의
    페이퍼 쌍둥이만 같은 주기로 갱신해 program-trading-parity를 지킨다.
  - **국면을 매 바퀴 갱신**: 국면은 최근 5회 관측의 과반으로 확정되므로 호출
    주기가 곧 평활 시간상수다. 60초마다 갱신하면 50분치 평활이 5분치가 된다.
    그래서 10분 격자에서만 갱신한다(scraper.yml과 같은 격자).
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import requests

from src import alerts
from src.data import market_cap_universe
from src.data.storage_manager import StorageManager
from src.pipeline import scrape_gate
from src.pipeline.context import PipelineContext
from src.pipeline.trading_cycle import run_trade_only_cycle

# 바퀴 사이 간격(초). 두 바퀴 이상 도는 런에서만 의미가 있다 — 실측으로는
# 1바퀴만 돌고 있어 **지금은 쓰이지 않는 값**이다(모듈 독스트링 참고).
TRADE_INTERVAL_SEC = 60

# ⚠ 이름이 실제 역할과 다르다. **예산이 아니라 "다음 바퀴 허가 게이트"**다 —
# `has_budget_for_another_turn`이 `elapsed + TRADE_INTERVAL_SEC <= 이 값`을 보고
# 다음 바퀴를 허가할 뿐, 진행 중인 바퀴를 자르지 않는다. 그래서 1바퀴가 이 값을
# 넘겨도(2026-11-26 실측 88/85초) 아무 일도 일어나지 않는다.
#
# 2바퀴에는 1바퀴가 25초 안에 끝나야 하는데 실측 71~88초다. 올려서 바퀴를 늘리는
# 산수는 성립하지 않는다(tests/test_trade_loop.py가 그 산수를 고정한다).
LOOP_BUDGET_SEC = 85

DEPLOY_MANIFEST = os.path.join('data', '.lite_deploy_manifest')

# sim_diag(진단 CSV)를 쓰는, 버즈 불필요라 이 60초 루프로 옮겨온 심들.
# scraper.yml은 이 심들의 diag 파일을 배포 제외해야 한다 — 안 그러면 이 루프가
# 매 사이클 push하는 파일을 scraper.yml도 같은 이름으로 밀어 non-fast-forward
# 충돌이 난다(2026-08-24). sim1처럼 이 루프로 안 옮겨온 심의 diag는 여기 없고
# scraper.yml의 `data/*.csv` 기본 경로로만 나간다.
DIAG_LOG_SIM_IDS = {'sim6_bear': 'sim6', 'sim9_gap_fade': 'sim9'}

_SCRAPER_WORKFLOW = 'scraper.yml'
_REPO = os.environ.get('GITHUB_REPOSITORY') or 'hoonnamkoong/stockbot'


def has_budget_for_another_turn(elapsed_sec: float) -> bool:
    """지금까지 elapsed_sec를 썼을 때 한 바퀴를 더 돌 여유가 있는가.

    순수 함수로 뺀 이유: "2분 트리거로 1분 매매"가 성립하는지가 전적으로 이
    산수에 달려 있다. 셋업 + 루프 + 배포 < 태스커 간격(120초)이어야 다음 트리거와
    겹치지 않고, 겹치면 concurrency가 하나를 취소해 매매 사이클이 통째로 사라진다
    (2026-08-07 실측 13% → 11-24 49% → 11-26 99%).

    ⚠ **지금 이 함수는 항상 False를 돌려준다.** 2바퀴에는 `elapsed <= 25`가
    필요한데 실측 1바퀴가 71~88초다(2026-08-19 공유 보강 확장 이후). 즉 실효
    매매 주기는 60초가 아니라 트리거 간격이다 — 모듈 독스트링과
    `tests/test_trade_loop.py`의 산수 테스트를 같이 읽을 것.
    """
    return elapsed_sec + TRADE_INTERVAL_SEC <= LOOP_BUDGET_SEC


def _gh_token() -> str | None:
    return os.environ.get('GH_PAT') or os.environ.get('GITHUB_TOKEN')


def scraper_is_running(log=print) -> bool:
    """스크래퍼가 지금 돌고 있는가(실행 중 또는 대기 중).

    스크래핑 런은 4분쯤 걸리는데 이 워크플로는 2분마다 깨어난다. 그 사이
    게이트 상태 파일은 아직 갱신 전이라 "아직 스크래핑 안 했다"로 보인다 —
    확인 없이 부르면 같은 사이클에 두세 번 dispatch한다. 중복 런은 스크래퍼의
    자체 게이트가 걸러내지만 그때까지 셋업 50초를 태우고 나서다.

    조회에 실패하면 False(=부른다)를 돌려준다. 여기서 True로 닫으면 스크래핑이
    영영 안 도는 쪽으로 실패한다.
    """
    token = _gh_token()
    if not token:
        return False
    url = (f'https://api.github.com/repos/{_REPO}/actions/workflows/'
           f'{_SCRAPER_WORKFLOW}/runs')
    try:
        for status in ('in_progress', 'queued'):
            res = requests.get(url, params={'status': status, 'per_page': 1},
                               headers={'Authorization': f'token {token}',
                                        'Accept': 'application/vnd.github.v3+json'},
                               timeout=10)
            if res.status_code == 200 and (res.json() or {}).get('total_count', 0) > 0:
                return True
        return False
    except Exception as e:
        log(f'[Scraper] 실행 여부 조회 실패(부르는 쪽으로 진행): {e}')
        return False


def dispatch_scraper(log=print, regime: str | None = None) -> None:
    """scraper.yml을 깨운다. 응답을 기다리지 않는다 — 매매가 스크래핑에 묶이면
    이 구조를 만든 이유가 사라진다.

    GITHUB_TOKEN으로도 된다: workflow_dispatch와 repository_dispatch는 GitHub이
    재귀 방지 규칙에서 명시적으로 예외 처리한 두 이벤트다. 다만 그 경우
    워크플로에 `permissions: actions: write`가 있어야 한다.

    regime: 방금 갱신한 국면을 함께 넘긴다. 파일로만 주고받으면 스크래퍼는
      **정상 경로에서 항상** 한 격자 낡은 값을 읽는다 — 스크래퍼가 db-data를
      체크아웃하는 시점(dispatch +30초)이 이 런의 배포 시점(+75초)보다 빠르기
      때문이다. Sim10처럼 국면이 소유자를 바꾸는 심에서는 그 어긋남이 국면
      전환 격자에 이중 주문(양쪽 다 '내 소관')이나 무주문(양쪽 다 '네 소관')이
      된다. 값을 모르면(None) 넘기지 않는다 — 스크래퍼가 '국면 없음'과
      '안 넘어옴'을 구분해야 파일 폴백을 쓸 수 있다.
    """
    token = _gh_token()
    if not token:
        log('[Scraper] GH 토큰 없음 → dispatch 불가')
        return
    if scraper_is_running(log):
        log('[Scraper] 이미 실행 중 — dispatch 생략')
        return
    url = (f'https://api.github.com/repos/{_REPO}/actions/workflows/'
           f'{_SCRAPER_WORKFLOW}/dispatches')
    payload = {'ref': os.environ.get('GITHUB_REF_NAME') or 'main'}
    if regime:
        payload['inputs'] = {'regime': regime}
    res = requests.post(
        url,
        headers={'Authorization': f'token {token}',
                 'Accept': 'application/vnd.github.v3+json'},
        json=payload,
        timeout=10)
    if res.status_code in (204, 201, 200):
        log('[Scraper] dispatch 완료')
    else:
        log(f'[Scraper] dispatch 실패 HTTP {res.status_code}')


def refresh_regime(ctx, storage, log=print) -> str | None:
    """Sim0(리베로) 국면을 갱신하고 확정 국면을 돌려준다(판단 불가면 None).

    반환값은 dispatch_scraper가 스크래퍼에 실어 보낸다 — 파일로만 주고받으면
    스크래퍼가 정상 경로에서 항상 한 격자 낡은 값을 읽는다.

    **이 프로세스가 유일 writer다.**

    scraper.yml은 읽기만 한다. 두 곳에서 갱신하면 같은 순간이 regime_history에
    두 번 누적되어 평활이 왜곡된다(sim0_libero._confirm_regime).

    writer를 매매 쪽에 둔 이유: 국면은 매매의 입력이다(소유권 판정과 Sim10의
    하위 전략 선택이 이걸 읽는다). 스크래퍼에 두면 스크래퍼가 죽었을 때 국면이
    굳고, 매매가 굳은 국면으로 계속 돈다.

    판단 불가는 **예외 없이** None으로 돌아온다(run_regime_stage가 log_error 후
    None). 그래서 호출부는 성공과 구분하지 못하고 게이트를 '갱신했다'로 찍는다 —
    여기서 사람을 부르는 이유다(→ src/alerts.notify_regime_refresh_failed).
    """
    from src.pipeline.workers.trade_engine import TradeEngineWorker
    regime = TradeEngineWorker(ctx, storage).run_regime_stage()
    log(f'[국면] 갱신 완료: {regime or "판단 불가"}')
    if regime is None:
        alerts.notify_regime_refresh_failed(ctx.now_kst, log=log)
    return regime


# 순위 블록. 이름이 CSV의 source 컬럼이 되고, 상태 파일의 키가 되고, 조인 키의
# 한 자리가 된다 — 한 번 정하면 바꿀 때 옛 행과 뜻이 갈린다.
#
# frgn_inst의 market 기본값이 '0001'(코스피)이라 kospi_updown과 상시 겹친다.
# 겹침 자체는 정상이다. 문제는 예전처럼 세 블록을 이어붙여 1..N을 매길 때다 —
# 중복이 순위 자리를 소비하지 않아, 사이클마다 달라지는 교집합 크기만큼 뒤
# 블록이 통째로 밀렸다.
RANK_BLOCKS = (
    ('kospi_updown', '등락률(코스피)', lambda p: p.get_fluctuation_rank(market='0001', limit=200)),
    ('kosdaq_updown', '등락률(코스닥)', lambda p: p.get_fluctuation_rank(market='1001', limit=200)),
    ('frgn_inst', '외인기관 순매수', lambda p: p.get_foreign_institution_rank(limit=200)),
)


def collect_rank_snapshot(log=print):
    """KIS 순위를 찍고 직전 스냅샷과의 차분을 기록한다. 런당 한 번.

    **추가 API 호출이 0인 신호다.** 순위 API는 몇 종목을 가져오든 호출 1번이고
    (`rows[:limit]`으로 자를 뿐), 지금 그 결과는 매 사이클 버려진다
    (`_set_rank_cache`가 TTL 캐시라 직전 스냅샷이 남지 않는다). 저장하고 빼기만
    하면 "게시글 증분의 돈 버전"이 생긴다 — 게시글은 가격에 후행하지만
    (직전 10분 수익률과 +0.082) 순위는 사는 행위 자체다.

    런당 한 번인 이유: 수집 주기가 루프 주기를 따라가면 루프 튜닝이 신호를
    조용히 오염시킨다. 태스커 트리거가 120초이므로 런당 1회가 곧 cycle_id
    격자(120초)와 일치하고, 그래야 sim_diag·1분봉과 조인된다.

    **런 시작 컨텍스트를 받지 않고 여기서 시계를 다시 읽는다.** 이 함수는 매매
    루프가 끝난 뒤에 불리므로 런 시작보다 최대 85초 뒤다 — 시작 시각으로 적으면
    120초 격자에서 상시 한 칸 어긋나고, 그러면 조인된다는 전제 자체가 거짓이 된다.

    반환: 기록했으면 그때의 시각(datetime), 아니면 None. 실패는 예외로 올리지
    않는다 — 페이퍼 신호 수집이 실전 매매를 막으면 안 된다.
    """
    from src.data import rank_snapshot as rs
    from src.trade.kis_data_provider import KISDataProvider

    p = KISDataProvider()
    blocks: list[tuple] = []
    missing: list[str] = []
    for source, label, fetch in RANK_BLOCKS:
        try:
            got = fetch(p) or []
        except Exception as e:
            log(f'[순위] {label} 조회 실패: {e}')
            got = []
        if not got:
            missing.append(label)
        blocks.append((source, got))
    if missing:
        # **부분 스냅샷을 적느니 이 사이클을 건너뛴다.** 빈 블록을 그대로 저장하면
        # 다음 사이클에 그 블록 전 종목이 '신규 진입'으로 잡히고, 그 다음 사이클에는
        # 전 종목이 '이탈'로 사라진다 — 없는 사건을 두 번 만든다.
        # 그리고 이 결손은 except로 안 잡힌다: KISDataProvider._get은 실패해도
        # 예외 없이 {}를 준다(토큰 만료·유량 초과·rt_cd≠0). 장중에 빈 블록은
        # 정상이 아니다 — 세 순위 모두 항상 200종목을 채운다.
        # 직전 상태(rank_state.json)도 그대로 둔다. 다음 성공 사이클이 마지막
        # 정상 스냅샷과 비교하면 창이 넓어질 뿐, 방향을 지어내지는 않는다.
        log(f'[순위] {", ".join(missing)} 결손 — 이번 사이클 기록 생략'
            f'(부분 스냅샷은 없는 진입·이탈을 만든다)')
        return None

    snap_ctx = PipelineContext.from_env()
    now = snap_ctx.now_kst
    state, records = rs.snapshot(blocks, rs.load_state('data'), snap_ctx.cycle_id, now)
    n = rs.append_records(records, rs.day_path(now, 'data'))
    rs.save_state(state, now, 'data')
    log(f'[순위] {n}행 기록 ('
        + ' / '.join(f'{src} {len(m)}종목' for src, m in state.items()) + ')')
    return now


def money_output_files(now) -> list[str]:
    """순위 스냅샷이 쓰는 파일들(data/ 기준 상대 이름).

    ⚠ `rank_state.json`이 db-data를 왕복하지 못하면 컨테이너가 새로 뜰 때마다
    직전 스냅샷이 사라져 **모든 사이클이 warmup**이 되고 delta가 영원히 빈다.
    2026-08-08 국면 게이트에서 똑같은 함정을 겪었다.

    파일명은 런타임에 현재 월을 해석해야 한다 — 배포 스텝이 `[ -f data/$name ]`로
    한 줄씩 존재를 검사하므로 와일드카드가 매칭되지 않는다.
    """
    from src.data.rank_snapshot import STATE_FILENAME, day_path
    return [STATE_FILENAME, os.path.basename(day_path(now, 'data'))]


def regime_output_files(now) -> list[str]:
    """국면 갱신이 쓰는 파일들(data/ 기준 상대 이름).

    이 워크플로가 국면의 유일 writer가 됐으므로, 여기서 빠뜨리면 갱신한 국면이
    db-data에 영영 도달하지 못한다 — 그러면 두 워크플로가 모두 얼어붙은 국면을
    읽게 되고, 그건 실패가 아니라 '조용히 낡은 값으로 매매'다.

    관측 이력은 월별 파일이다. 파일명을 런타임에 해석해야 한다 — 배포 스텝이
    `[ -f data/$name ]`로 한 줄씩 존재를 검사하므로 와일드카드가 매칭되지 않는다.
    `now`는 **관측을 기록한 시각**이어야 한다(= trade_engine이 쓴 ctx.now_kst).
    """
    from src.strategy.registry import get_sim_registry
    from src.strategy.regime_observations import month_path
    from src.strategy import regime_scorecard

    # 게이트 파일도 함께 올린다. 이게 db-data에 도달하지 못하면 다음 런이 "아직
    # 안 갱신했다"로 읽어 격자당 3회로 되돌아간다 — 게이트를 만든 의미가 사라진다.
    # 아카이브(regime_observations.csv)는 올리지 않는다 — 읽기 전용이라 안 바뀐다.
    # 채점표는 **누적 파일**이다. 배포 목록에서 빠지면 로컬에서만 쌓이고 매 런
    # db-data 사본으로 덮여 영영 한 줄짜리가 된다(심9-1 매매기록이 그랬다).
    # 복원은 trading.yml이 `git checkout db-data -- data/`로 폴더째 하므로 별도
    # 목록이 필요 없다.
    out = [os.path.basename(month_path(now)), 'regime_gate_state.json',
           regime_scorecard.FILENAME]
    # `analyzer`가 아니라 `produces_regime`로 고른다. 2026-10-07 Sim17(패닉바닥)이
    # 두 번째 분석기로 들어왔지만 EOD 심이라 이 루프에서 돌지 않는다 — 여기 얹으면
    # 쓰지도 않은 파일을 trading.yml이 '내 소유'라고 주장하게 된다.
    for s in get_sim_registry(include_analyzers=True):
        if s.get('produces_regime'):
            out += [s['state_file'], s['csv_file']]
    return out


def us_brief_output_files() -> list[str]:
    """미국장 마감 브리핑(09:00 KST)이 쓰는 파일(data/ 기준 상대 이름).

    **국면 목록에 얹지 않는다.** `regime_output_files`는 `include_regime`
    (=그 사이클에 국면을 갱신했는가)일 때만 매니페스트에 들어간다. 국면 갱신은
    10분 격자인데 브리핑 창은 40분·2분 간격(트리거 20번)이라, 브리핑을 보낸
    사이클이 마침 국면도 갱신한 사이클일 확률이 5분의 1이다. 나머지에서는
    게이트 상태가 db-data에 도달하지 못해 다음 트리거가 "아직 안 보냈다"로
    읽고 브리핑이 반복 발송된다 — 배선이 막으려던 실패를 배선이 만든다.
    """
    from src.report.gate import US_BRIEF_STATE_FILENAME
    return [US_BRIEF_STATE_FILENAME]


def _check_readiness(ctx) -> None:
    """개장 직후 1회, 주문을 내지 않고 "쏠 수는 있는 상태인가"만 본다.

    이걸 통과해두면 그날 매매가 0건이어도 **전략 문제로 좁혀진다.** 통과하지
    못하면 0건은 사고다. 2026-09-01에는 이 구분이 없어서 로그를 뒤지고 코드를
    읽어야 했다.

    창은 09:00~09:10. 그 안에 2분 간격으로 다섯 번 들어오고, 억제는 두 겹이다.
      - **연속 실패 문턱**(readiness.READINESS_ALERT_RUNS) — 한 사이클짜리
        네트워크 blip으로는 사람을 깨우지 않는다. 2026-12-17 09:10이 그랬다.
      - `send_alert_once` 쿨다운 — 지속 장애를 하루 한 통으로 줄인다.
    로그에는 매번 남긴다 — 스킵과 미발화가 같은 모양이면 안 된다.
    """
    hhmm = ctx.now_kst.strftime('%H:%M')
    if not ('09:00' <= hhmm <= '09:10'):
        return
    try:
        from src.pipeline import readiness
        ok, msg = readiness.evaluate(readiness.collect(ctx.log))
        # 카운터는 판정과 같은 자리에서 센다 — 정상 런은 0으로 되돌려야
        # 한 런짜리 blip이 며칠 뒤의 blip과 이어 붙지 않는다.
        streak = alerts.bump_outage_streak('trade_readiness', not ok, log=ctx.log)
        ctx.log(f'[준비상태] {"OK" if ok else f"실패(연속 {streak}런)"}'
                f' — {msg.splitlines()[0]}')
        text = readiness.alert_text(ok, msg, streak)
        if text:
            alerts.send_alert_once('trade_readiness', text, now=ctx.now_kst,
                                   cooldown_min=360, log=ctx.log)
        elif not ok:
            # 억제했다는 사실 자체를 남긴다. 안 보낸 것과 안 돈 것이 같은
            # 모양이면, 문턱이 일하는지 아무도 확인할 수 없다.
            ctx.log(f'[준비상태] 알림 억제 — 연속 {streak}런'
                    f'(문턱 {readiness.READINESS_ALERT_RUNS}런)')
    except Exception as e:
        ctx.log(f'[준비상태] 점검 실패(무시하고 계속): {type(e).__name__}: {e}')


def _warn_if_no_trades(ctx) -> None:
    """14시를 넘겼는데 전 심 합계 매매가 0건이면 사람을 부른다.

    개별 심의 0건은 정상이라 알리지 않는다. 열몇 개 심이 서로 다른 전략으로
    돌면서 단 한 건도 없는 것이 비정상이다.

    **매매 루프를 절대 막지 않는다.** 이 루프에는 실전 주문이 흐르고, 감시가
    매매를 죽이면 감시가 사고가 된다. 그래서 통째로 삼킨다.

    반복 발송은 `send_alert_once`의 쿨다운이 막는다 — 2분마다 도는 경로라
    억제가 없으면 하루 수십 통이 나가고, 도배는 침묵과 같다.
    """
    try:
        from src.pipeline.trade_outcome import count_trades_by_sim, outcome_verdict

        counts = count_trades_by_sim('data', ctx.now_kst.strftime('%Y-%m-%d'))
        msg = outcome_verdict(counts, ctx.now_kst.strftime('%H:%M'))
        if msg:
            alerts.send_alert_once('no_trades_today', msg, now=ctx.now_kst,
                                   cooldown_min=180, log=ctx.log)
    except Exception as e:
        ctx.log(f'[결과감시] 판정 실패(무시하고 계속): {type(e).__name__}: {e}')


def _send_us_brief_if_due(now_kst, log=print) -> bool:
    """09:00 KST 미국장 마감 브리핑. 보냈으면 True.

    반환값이 배포 매니페스트를 연다 — 슬롯 상태가 db-data를 왕복하지 못하면
    다음 트리거가 다시 보낸다.

    **실패해도 매매 루프를 멈추지 않는다.** 이 루프에는 실전 주문이 흐른다.
    그리고 발송에 **성공한 직후에만** 슬롯을 닫는다 — 실패를 '보냈다'로 적으면
    그날 회차가 통째로 사라진다(mark_sent 주석과 같은 이유).
    """
    # 게이트 판정까지 try 안에 둔다. `_due`는 지금은 예외를 안 내지만, 이 함수의
    # 계약은 "무슨 일이 있어도 매매 루프를 멈추지 않는다"이므로 그 보장이 구현
    # 세부에 기대면 안 된다 — 게이트가 나중에 바뀌면 조용히 거짓이 된다.
    try:
        from src.report import gate
        if not gate.us_brief_due(now_kst, 'data'):
            return False
        from src.pipeline.us_brief import build_us_brief, collect_us_sim_brief
        from src.telegram_manager import TelegramManager

        sims = collect_us_sim_brief('data', now_kst)
        if TelegramManager().send_message(build_us_brief(sims, now_kst)):
            gate.mark_sent(gate.US_BRIEF_SLOT, now_kst, 'data',
                           filename=gate.US_BRIEF_STATE_FILENAME)
            log('[USBrief] 미국장 마감 브리핑 발송 완료 — 슬롯을 닫습니다')
            return True
        log('[USBrief] 텔레그램 발송 실패 — 슬롯을 열어 둡니다(다음 틱 재시도)')
    except Exception as e:
        log(f'[USBrief] 브리핑 실패: {type(e).__name__}: {e}')
    return False


def _write_deploy_manifest(sim_id: str | None, log=print,
                           now=None,
                           include_regime: bool = False,
                           include_us_brief: bool = False,
                           include_money=None,
                           include_alerts: bool = False,
                           extra_sim_ids: set[str] | None = None) -> None:
    """이번 런이 실제로 갱신한 파일 이름을 적어둔다. 워크플로 배포 스텝이 읽는다.

    "바뀐 파일을 전부 올린다"로는 안 된다. 이 런은 선택 심(+버즈 불필요 심
    전체)과 국면만 갱신하는데 data/에는 런 시작 시점에 받아온 다른 심들의
    사본도 함께 있다. 그 사이 스크래퍼가 그 심들을 갱신했다면, 파일이
    '다르다'는 이유로 낡은 사본을 올려 스크래퍼의 갱신을 되돌리게 된다
    (lost update). 두 워크플로는 concurrency 그룹이 달라 실제로 동시에 돈다.

    extra_sim_ids: 2026-08-19, 버즈 불필요 심 전체(Sim2/3/4/6/8/9 등)를 이
    워크플로의 60초 루프로 옮기면서 추가됨. sim_id(선택심) 하나만 올리던
    시절과 이유는 같다 — 여기서 안 올리면 매분 계산한 그 심들의 매매가
    컨테이너 종료와 함께 증발하고 다음 런은 db-data의 옛 상태에서 다시
    시작한다(매분 도는 의미가 사라진다).
    """
    if include_regime and now is None:
        # try 안에 두면 아래 except가 삼켜서 로그 한 줄로 끝난다. 그러면 월 경계에
        # 조용히 지난달 파일을 올리게 되고, 그게 이 가드가 막으려던 바로 그 실패다.
        raise ValueError('include_regime에는 기록 시각(now)이 필요하다')
    try:
        names = []
        if include_regime:
            names += regime_output_files(now)
        if include_us_brief:
            names += us_brief_output_files()
        if include_money is not None:
            names += money_output_files(include_money)
        if include_alerts:
            # 알림 쿨다운 기록. 평소에는 스크래퍼가 data/*.json으로 올리지만,
            # 휴장 판정 실패 분기에서는 스크래퍼가 아예 안 뜬다 — 그때 여기서
            # 안 올리면 아무도 안 올려서 매 런이 '첫 알림'이 된다.
            names.append(alerts.STATE_FILENAME)
        all_sim_ids = set(extra_sim_ids or set())
        if sim_id:
            all_sim_ids.add(sim_id)
        if all_sim_ids:
            from src.strategy.registry import get_sim_registry
            reg = {s['id']: s for s in get_sim_registry(include_analyzers=True)}
            for sid in sorted(all_sim_ids):
                entry = reg.get(sid)
                if entry:
                    names += [entry['state_file'], entry['csv_file']]
                else:
                    log(f"[Deploy] '{sid}' 레지스트리에 없음 — 심 파일 생략")
            # sim_diag(진단 CSV)를 쓰는 버즈 불필요 심들. scraper.yml에 남은 심
            # (예: sim1)의 diag는 그쪽 `data/*.csv` 기본 경로로 나가지만, 이
            # 60초 루프로 옮겨온 심(sim6·sim9)은 위 명시적 매니페스트로만
            # 배포되므로 여기 안 적으면 diag가 컨테이너와 함께 사라진다.
            # 2026-08-20: sim6에서 이 함정을 잡고 고쳤는데, 같은 날 이 루프로
            # 옮겨온 sim9도 diag를 쓰면서 똑같이 빠져 있었다.
            if now is not None:
                for reg_id, diag_prefix in DIAG_LOG_SIM_IDS.items():
                    if reg_id in all_sim_ids:
                        from src.data.sim_diag import day_path
                        names.append(os.path.basename(
                            day_path(diag_prefix, now.strftime('%Y%m%d'))))
                # 결정 스냅샷 — 그림자 운전(이관 3단계)의 판정 재료다.
                # 위 diag와 달리 **심 목록에 매이지 않는다**: 파일이 writer별로
                # 하나라 심이 늘어도 여기 자리가 늘지 않는다. 그게 이 파일을
                # 심별로 만들지 않은 이유다(DIAG_LOG_SIM_IDS가 그 반대 사례).
                from src.data.decision_log import log_path as _dec_path
                names.append(os.path.basename(
                    _dec_path(now.strftime('%Y%m%d'))))
        if not names:
            return
        os.makedirs('data', exist_ok=True)
        with open(DEPLOY_MANIFEST, 'w', encoding='utf-8') as f:
            f.write('\n'.join(dict.fromkeys(names)) + '\n')
        log(f"[Deploy] 배포 대상: {names}")
    except Exception as e:
        log(f"[경고] 배포 목록 기록 실패(배포 생략됨): {e}")


# EOD 배치 미발화 알림의 억제 간격(분). 하루 한 번만 울리면 충분하다 —
# 배치는 하루 1회고, 고칠 수 있는 시점도 그날 마감 뒤 한 번뿐이다.
EOD_STALE_ALERT_COOLDOWN_MIN = 480


def eod_batch_is_stale(now_kst, watchlist_date: str | None) -> bool:
    """전날 EOD 배치가 오늘 세션용 산출물을 남겼는지.

    감시 목록의 날짜 키를 프로브로 쓴다. 배치는 "아직 안 끝난 가장 가까운 세션"을
    찍으므로(kr_calendar.watchlist_target_date), 오늘 장중에는 그 키가 오늘이어야
    한다. 뒤처져 있으면 어젯밤 배치가 없었거나 실패한 것이다.

    앞선 키는 장애가 아니다 — 배치가 최근에 돌았다는 뜻이다.

    2026-08-27: eod_data.yml의 cron이 그날 한 번도 발화하지 않았는데, 워크플로가
    실패한 게 아니라 **아예 안 생겨서** Actions에 빨간 X조차 없었다. 심9-1·심11은
    그날 판단 자체가 없었고 아무도 몰랐다(silent-failure-needs-a-human-path).
    """
    if not watchlist_date:
        return True
    return watchlist_date < now_kst.strftime('%Y%m%d')


def warn_if_eod_batch_stale(ctx) -> None:
    """낡았으면 사람에게 알린다. 매매는 멈추지 않는다 — 나머지 심은 정상이다."""
    try:
        from src.strategy.simulators.sim11_minervini import WATCHLIST_PATH
        try:
            with open(WATCHLIST_PATH, encoding='utf-8-sig') as f:
                stamped = json.load(f).get('date')
        except Exception:
            stamped = None
        if not eod_batch_is_stale(ctx.now_kst, stamped):
            return
        ctx.log(f"[경고] EOD 배치 산출물이 낡았습니다(감시 목록 날짜={stamped or '없음'})")
        alerts.send_alert_once(
            'eod_batch_stale',
            f"<b>EOD 배치가 안 돌았습니다</b>\n\n"
            f"심11 감시 목록 날짜가 <b>{stamped or '없음'}</b>입니다 "
            f"(오늘 {ctx.now_kst.strftime('%Y%m%d')} 세션용이 아닙니다).\n"
            f"어젯밤 eod_data.yml이 안 돌았거나 실패했습니다 — GitHub cron은 "
            f"발화 자체가 드롭될 수 있습니다.\n\n"
            f"영향: 심9-1(돈치안)·심11(미너비니)은 오늘 매매 판단이 없습니다.\n"
            f"복구: eod_data.yml → Run workflow (마감 후라면 그대로, "
            f"장중이면 force=true).",
            now=ctx.now_kst,
            cooldown_min=EOD_STALE_ALERT_COOLDOWN_MIN,
            log=ctx.log,
        )
    except Exception as e:
        ctx.log(f"[경고] EOD 신선도 점검 실패(무시): {e}")


def run_trade_loop(ctx: PipelineContext) -> None:
    storage = StorageManager()

    ctx.log("=" * 50)
    ctx.log(f"StockBot TradeLoop V{PipelineContext.VERSION} 시작")
    ctx.log("=" * 50)

    # 휴장일 판정은 3값 fail-closed다. None(판정 불가)을 휴장으로 뭉뚱그리면
    # 조용히 멈추고, True로 폴백하면 휴장일에 주문이 나간다(2026-07-17 사고).
    trading = ctx.is_trading_day()
    if trading is None:
        ctx.log(f"[중단] 거래일 여부를 판정할 수 없습니다({ctx.today_display}).")
        # 여기서 return하면 스크래퍼도 안 뜬다(dispatch가 아래에 있다). 즉 봇이
        # 통째로 멈추는데 워크플로는 초록색이다 — 사람 경로가 반드시 필요하다.
        alerts.notify_holiday_check_failed(ctx.today_display, ctx.now_kst, ctx.log)
        # 쿨다운 기록은 db-data를 왕복해야 **다음 런에** 보인다. 이 분기는 아래
        # 매니페스트 기록보다 앞에서 return하고 스크래퍼도 (dispatch가 아래에
        # 있으므로) 안 뜬다 — 여기서 안 올리면 아무도 안 올려서 억제가 무력화되고
        # 09:00~15:30 2분 간격 195건이 나간다. 억제 없는 알림은 알림이 없는 것과 같다.
        _write_deploy_manifest(None, ctx.log, now=ctx.now_kst,
                               include_alerts=alerts.state_was_written())
        return
    if not trading:
        ctx.log(f"오늘은 휴장일({ctx.today_display})입니다. 종료합니다.")
        return

    warn_if_eod_batch_stale(ctx)

    # ── 10분 격자: 국면 갱신 + 스크래퍼 깨우기 ────────────────────
    # 매매보다 먼저 한다. 매매가 국면을 읽어 소유권을 정하므로, 갱신이 뒤에 오면
    # 이번 런 전체가 한 사이클 낡은 국면으로 판단하게 된다.
    #
    # 둘 다 실패해도 매매는 계속한다 — 국면은 직전 값이 남아 있고, 스크래핑은
    # 다음 격자에 다시 시도된다. 매매를 멈출 이유가 아니다.
    # 두 게이트는 격자가 같을 뿐 **다른 게이트다.** 스크래핑 게이트는 스크래퍼가
    # 끝나 db-data에 반영돼야 닫히는데 그게 4~5분 뒤라, 국면까지 그걸 쓰면 그
    # 사이 2분마다 들어오는 런이 전부 국면을 다시 갱신한다(격자당 3회, 평활
    # 시간상수 50분 → 14분). 국면 게이트는 이 워크플로가 직접 닫는다.
    regime_refreshed = False
    fresh_regime = None
    if scrape_gate.is_regime_due(ctx.now_kst):
        with ctx.stage("국면 갱신"):
            try:
                fresh_regime = refresh_regime(ctx, storage, ctx.log)
                # 성공한 갱신만 기록한다. 실패를 기록하면 다음 격자까지 낡은
                # 국면으로 매매하게 된다 — 다음 틱에 재시도하는 편이 낫다.
                scrape_gate.mark_regime(ctx.now_kst)
                regime_refreshed = True
            except Exception as e:
                ctx.log(f"[경고] 국면 갱신 실패(직전 국면으로 매매 계속): {e}")

    if scrape_gate.is_scrape_due(ctx.now_kst):
        with ctx.stage("스크래퍼 깨우기"):
            try:
                dispatch_scraper(ctx.log, regime=fresh_regime)
            except Exception as e:
                ctx.log(f"[경고] 스크래퍼 dispatch 실패(다음 격자에 재시도): {e}")

    # ── 매매 루프 ─────────────────────────────────────────────────
    started = time.monotonic()
    traded_sim_id = None
    buzz_free_ran: set[str] = set()
    turn = 0
    while True:
        turn += 1
        # 바퀴마다 컨텍스트를 새로 만든다. PipelineContext.now_kst는 생성 시점
        # 고정이라, 재사용하면 15:30 매수 차단선이 첫 바퀴 시각에 얼어붙어
        # 정규장이 닫힌 뒤에도 매수가 나간다.
        turn_ctx = ctx if turn == 1 else PipelineContext.from_env()
        # 시총 유니버스 공유도 **바퀴마다** 끊는다. 위 컨텍스트 재생성과 같은
        # 이유다 — 한 프로세스가 바퀴를 반복하므로(70~95초/바퀴) 안 끊으면
        # 다음 바퀴가 지난 바퀴의 유니버스로 매매한다. TTL(120초)은 이 간격보다
        # 길어서 백스톱이 되어 주지 않는다.
        market_cap_universe.reset_top100_cache()
        turn_ctx.log(f"── 매매 {turn}바퀴 ──")
        turn_started = time.monotonic()
        traded, ran_buzz_free = run_trade_only_cycle(turn_ctx, storage)
        traded_sim_id = traded or traded_sim_id
        # 버즈 불필요 심들은 프로그램 매매 ON/OFF와 무관하게 매 바퀴 돈다
        # (run_trade_only_cycle 참고) — 여러 바퀴에 걸쳐 돈 id를 전부 모아야
        # 마지막에 한 번 쓰는 배포 매니페스트가 빠짐없이 반영한다.
        buzz_free_ran |= ran_buzz_free

        if not traded:
            # OFF·버즈 필요 심(scraper 소관)·조회 실패 — 어느 쪽이든 60초 뒤에
            # 달라질 게 없다. 자며 유휴 컴퓨트를 태우지 않는다. 재시도는 2분 뒤
            # 태스커 하트비트가 한다.
            ctx.log("매매할 것 없음 — 루프를 더 돌지 않고 종료합니다.")
            break

        elapsed = time.monotonic() - started
        if not has_budget_for_another_turn(elapsed):
            ctx.log(f"루프 예산 소진({elapsed:.0f}/{LOOP_BUDGET_SEC}초) — 종료합니다.")
            break
        # 바퀴 '시작' 간격을 TRADE_INTERVAL_SEC로 맞춘다. 종료 기준으로 재우면
        # 매매가 오래 걸린 바퀴만큼 다음 간격이 늘어난다.
        time.sleep(max(0.0, TRADE_INTERVAL_SEC - (time.monotonic() - turn_started)))

    # ── 순위 스냅샷 (런당 1회, 매매 뒤) ────────────────────────────
    # 매매가 KIS 유량을 먼저 쓴다. 순위 수집이 앞서면 주문이 유량에 밀린다.
    # 실패해도 매매에는 영향이 없다 — 페이퍼 신호 수집이 실전을 막으면 안 된다.
    money_at = None
    with ctx.stage("순위 스냅샷"):
        try:
            money_at = collect_rank_snapshot(ctx.log)
        except Exception as e:
            ctx.log(f"[경고] 순위 스냅샷 실패(다음 사이클에 재시도): {e}")

    # 배포 목록은 루프가 끝난 뒤 한 번만 쓴다. 바퀴마다 밀면 db-data에 하루
    # 수백 커밋이 쌓인다.
    #
    # 국면 파일은 매매 여부와 무관하게 올려야 한다 — 이 워크플로가 국면의 유일
    # writer이므로, 매매를 안 한 사이클이라고 빼먹으면 갱신한 국면이 db-data에
    # 도달하지 못하고 모두가 얼어붙은 값을 읽게 된다.
    #
    # 알림 쿨다운도 이 런이 기록했으면 함께 올린다. 예전에는 휴장 판정 실패 분기
    # 에서만 올렸는데, program_prep_over_budget(쿨다운 60분)은 정상 경로에서 나므로
    # 그쪽 억제가 통째로 무력화돼 2분마다 발송됐다.
    # ── 결과 감시: 오늘 아무도 안 샀는가 ───────────────────────────
    # 워크플로가 초록이고 입력 산출물이 전부 최신인데도 매매가 0건일 수 있다.
    # 2026-09-01이 그랬고, 시스템은 아무 말도 하지 않았다 — 감시하던 10개가
    # 전부 입력·중간물이고 결과는 하나도 없었기 때문이다.
    _warn_if_no_trades(ctx)

    # ── 준비상태 점검 (개장 직후 1회, 주문 없음) ───────────────────
    # "안 살 이유가 있었다"와 "살 수 없는 상태였다"를 개장 직후에 가른다.
    _check_readiness(ctx)

    # ── 미국장 마감 브리핑 (09:00 KST, 런당 1회) ───────────────────
    # 매매 뒤에 둔다. 브리핑은 읽기만 하지만 KIS 유량과 루프 예산을 매매가 먼저
    # 써야 한다 — 페이퍼 요약이 실전 주문을 밀어내면 안 된다.
    us_brief_sent = _send_us_brief_if_due(ctx.now_kst, ctx.log)

    # **state_was_written() 앞에 둔다.** 여기서 알림이 나가면 쿨다운 기록이
    # 생기는데, 그 뒤에 판정하면 이 런의 배포 목록에 alert_dedup.json이 안 들어가
    # 다음 런이 백지에서 또 울린다([[alert-cooldown-needs-persisted-state]]).
    try:
        from src.trade.kis_data_provider import KISDataProvider
        alerts.notify_kis_refusals(KISDataProvider.attempt_counts,
                                   KISDataProvider.reject_counts,
                                   now=ctx.now_kst, log=ctx.log)
    except Exception as e:
        ctx.log(f'[TradeLoop] KIS 거부율 점검 실패(무시): {e}')

    # 보유 이력 공급 실패 판정(런당 1회). 위 주석의 'state_was_written() 앞'이 여기도
    # 그대로 필요하다 — 연속 카운터가 alert_dedup.json에 쓰이기 때문이다.
    #
    # 여기 한 곳이면 두 경로가 다 덮인다: 심 루프(trade_engine)와 program_trader가
    # 같은 프로세스에서 같은 모듈 집계에 쌓고, attach_holding_history 호출자는 그
    # 둘뿐이다(EOD는 이 경로를 쓰지 않는다). 그리고 이 자리는 매매 `while` 루프
    # **밖**이라 바퀴를 두 번 돌아도 판정은 한 번이다 — 바퀴마다 세면 한 런이
    # 혼자 연속 문턱을 넘어 blip 억제가 통째로 무력화된다.
    try:
        from src.trade import holding_history
        holding_history.finalize_supply_alert(now=ctx.now_kst, log=ctx.log)
    except Exception as e:
        ctx.log(f'[TradeLoop] 보유 이력 공급 판정 실패(무시): {e}')

    alerts_written = alerts.state_was_written()
    if (traded_sim_id or regime_refreshed or money_at or alerts_written
            or buzz_free_ran or us_brief_sent):
        # 배포 목록의 월별 파일명은 **기록한 시각**에서 나와야 한다. 런 시작 시각을
        # 쓰면 월 경계를 넘어간 런에서 방금 쓴 파일이 아니라 지난달 파일을 올린다.
        _write_deploy_manifest(traded_sim_id, ctx.log, now=ctx.now_kst,
                               include_regime=regime_refreshed,
                               include_us_brief=us_brief_sent,
                               include_money=money_at,
                               include_alerts=alerts_written,
                               extra_sim_ids=buzz_free_ran)

    ctx.log("=" * 50)
    ctx.log(f"TradeLoop 완료 ({turn}바퀴)")
    ctx.log("=" * 50)


if __name__ == "__main__":
    # [V8.9.9.5 Hotfix] Windows cp949 인코딩 에러 방지 (Emoji 출력 지원).
    # import 시점이 아니라 여기서 한다 — 모듈을 import하는 쪽(테스트 등)의
    # stdout을 가로채면 그쪽 캡처가 깨진다.
    if sys.platform == 'win32':
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    run_trade_loop(PipelineContext.from_env())
