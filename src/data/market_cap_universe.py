"""KOSPI 시가총액 상위 유니버스 — **중립** 종목 풀.

왜 필요한가: 기존 유니버스는 전부 방향이 있다.
  - `get_fluctuation_rank(sort='0')` = 오늘 오른 종목
  - `get_fluctuation_rank(sort='1')` = 오늘 내린 종목
  - `get_finance_ratio_rank` = ROE 수익성 상위
  - 버즈 후보 = 게시글이 몰린 종목(= 사실상 급등주)

방향이 있는 풀은 방향이 반대인 전략과 구조적으로 안 맞는다. 2026-08-14 실측:

    [레인지] 진입 없음 — 채널폭 통과 19개 중
    저점에 가장 가까운 000660 저점 대비 +24.4% (기준 +3% 이내)

심5(레인지 스윙)는 "박스권 저점 매수"인데 버즈 후보를 받고 있었다. 인기를
끌려면 올라야 하고, 오르면 채널 위쪽이다 — 저점 근처 후보가 **한 종목도**
들어올 수 없는 조합이었다. 심10도 SIDEWAYS 국면에서 같은 판단 함수를 쓴다.

시총 상위는 "오늘 어느 방향이었는가"와 무관하게 뽑히므로 박스권 저점도,
채널 상단 돌파도 똑같이 들어올 수 있다.

⚠ `_fetch_top100_breadth`(trade_engine)가 같은 시총 목록을 따로 부른다. 그쪽은
등락률만 쓰고 이쪽은 종목 목록을 쓴다 — 지금은 합치지 않았다. 합칠 때는 국면
판정 경로를 건드리게 되므로 별도로 검증해야 한다.

[2026-09-11] 원천이 finance.naver.com HTML 표에서 네이버 JSON API로 바뀌었다
(src/data/naver_api.py). 09-10에 옛 페이지가 302로 옮겨가 표를 못 찾았고, 그날부터
이 함수는 None을 냈다. 고정 열 인덱스로 읽던 위험은 필드명으로 사라졌다.
"""
import time

from src.data import naver_api

#: 사이클 경계 리셋을 **놓친 경로**를 위한 백스톱. 두 진입점(C1 바퀴 ·
#: C3 사이클)이 명시적으로 `reset_top100_cache()`를 부르므로 정상 경로에서는
#: 이 값이 쓰이지 않는다. 새 경로가 리셋을 안 걸었을 때 피해를 이 시간으로
#: 묶는다 — 이 레포는 "배포 목록과 복원 목록이 갈린다" 류의 **배선 누락**으로
#: 반복해 데였다. 120초는 C3의 실전→페이퍼 간격(실측 41~80초)을 덮고,
#: C1 바퀴 간격(70~95초)보다는 길다 — 그래서 C1은 TTL에 의존하면 안 되고
#: 바퀴마다 리셋해야 한다.
_TTL_SEC = 120

#: limit → (받은 시각(monotonic), 원본 행)
_cache: dict[int, tuple[float, list[dict]]] = {}


def reset_top100_cache() -> None:
    """사이클·바퀴 경계에서 공유를 끊는다.

    **여기를 안 부르면 다음 사이클이 지난 유니버스를 본다.** C1
    (`trade_loop.py`)은 한 프로세스에서 바퀴를 반복하므로(70~95초/바퀴)
    특히 중요하다 — C3는 프로세스당 1사이클이라 덜 민감하지만 같은 규칙을
    쓴다.
    """
    _cache.clear()


def to_universe_rows(rows: list[dict]) -> list[dict]:
    """시총 목록 행 → [{code, name, price, amount, change_rate}]. 가격이 없는 행은 버린다.

    ⚠ `amount`(거래대금)와 `change_rate`는 2026-08-17에 추가했다. 그전까지
    `{code, name, price}`만 돌려줬는데, **심5는 `amount < 10억`이면 `continue`**라
    키가 없으면 `get('amount', 0)` → 0 → **후보 99종목이 전부 첫 게이트에서 탈락**했다.
    실제로 심5는 배포 이래 거래 0건, 현금 200만원 그대로였다.

    거래대금은 현재가 × 거래량으로 만든다 — `get_fluctuation_rank`가 쓰는 방식과 같다.
    """
    out = []
    for r in rows:
        price = r.get('price')
        if not price or price <= 0:
            continue
        row_out = {'code': r['code'], 'name': r['name'], 'price': int(price)}
        # 거래량을 못 읽으면 키를 넣지 않는다 — 0을 넣으면
        # "유동성 0"으로 오판되어 유동성 게이트를 쓰는 심이 전량 탈락한다.
        if r.get('volume'):
            row_out['amount'] = int(price) * r['volume']
        if r.get('change_rate') is not None:
            row_out['change_rate'] = f"{r['change_rate']:+.2f}%"
        out.append(row_out)
    return out


def fetch_top100(limit: int = 100, fetch=None) -> list[dict] | None:
    """시총 상위 종목. **실패하면 None** — 빈 리스트와 구분한다.

    호출부(심의 get_universe)가 둘을 정반대로 처리한다: None이면 파이프라인
    후보를 그대로 쓰고, 빈 리스트면 '후보가 없다'가 된다. 조회 실패를 빈
    리스트로 돌려주면 그날 그 심이 조용히 아무것도 안 한다.

    **한 사이클 안에서는 결과를 공유한다**(2026-12-07). 그전까지 한 사이클에
    이 함수가 여러 번 돌았다:

        C3 실전 경로   program_trader._resolve_candidates → sim.get_universe()
        C3 페이퍼 경로 trade_engine:635 이 **비EOD 심 전부**에 get_universe()
        심5 · 심10     둘 다 진입 허용 횡보에서 fetch_top100(100)을 부른다
                       (심10은 심5의 `entry_allowed`를 그대로 쓴다)

    즉 최대 4회였다. 실측으로 확인한 것은 둘이다 — (1) 한 번의
    `fetch_top100(100)`이 **HTTP 요청 2회**다(`_PAGE_SIZE=100`에 ETF가 섞여 와
    1페이지로 100종목이 안 찬다). 그래서 이 목록은 **단일 시점 스냅샷이
    아니고**, 한 호출 안에서 `market_cap` 내림차순이 깨지는 것도 봤다(79/80위,
    +0.049%). (2) 그 때문에 호출마다 **순서가 달라진다**(15초 간격 7/7 불일치,
    연속 호출 3/24). 코드 **집합**은 장 마감 상태에서 24/24 · 7/7 동일했지만,
    그것은 시총이 얼어 있었기 때문이고 **장중 경계 이동을 배제하지 않는다** —
    100위와 101위의 시총 차이는 약 0.6%이고 ±1% 밴드에 3종목이 있었다.

    순서 차이 자체는 지금 무해하다(심5가 `(price/채널저점, code)`로 **재정렬**
    하고 code 타이브레이크가 입력 순서를 지운다). 공유하는 이유는 **집합**이다:
    실전과 페이퍼가 다른 목록을 보면 실전이 본 적 없는 종목을 페이퍼만 사는
    상태가 가능하고, 그건 "심 선택 = 실전 동일 동작" 원칙을 깬다. 확률을
    따지는 대신 **같은 목록을 보게** 만든다.

    실패는 캐시하지 않는다 — 한 번의 조회 실패가 TTL 동안 연장되면 장애가
    길어진다.

    `fetch`를 넘기면 캐시를 **통째로 우회**한다(주입 경로 · 테스트).
    """
    if fetch is not None:
        try:
            rows = fetch('marketValue', 'KOSPI', limit)
        except Exception:
            return None
        if not rows:
            return None
        return to_universe_rows(rows)[:limit] or None

    hit = _cache.get(limit)
    if hit and time.monotonic() - hit[0] < _TTL_SEC:
        # **사본을 준다.** `_enrich_universe`가 넘겨받은 dict를 제자리에서
        # 변이시키므로(`s['_needs_live_price'] = ...`) 같은 객체를 두 경로에
        # 주면 먼저 돈 쪽의 보강이 뒤에 도는 쪽의 후보를 오염시킨다 —
        # `trade_engine:690`이 이미 같은 이유로 심마다 사본을 만든다.
        return [dict(r) for r in hit[1]]

    try:
        rows = naver_api.stock_list('marketValue', 'KOSPI', limit)
    except Exception:
        return None
    if not rows:
        return None
    out = to_universe_rows(rows)[:limit] or None
    if out:
        _cache[limit] = (time.monotonic(), [dict(r) for r in out])
    return out
