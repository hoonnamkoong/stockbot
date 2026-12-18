"""미국 주식 유니버스 소스 — 네이버 시총랭킹의 미국판.

api.nasdaq.com 스크리너는 키가 필요 없고 나스닥·NYSE·AMEX 상장 전체를
시가총액 포함해 JSON으로 준다(거래소 필터를 생략하면 셋 다 들어온다).
ETF·우선주·워런트는 심볼에 `.`/`^`/`/`가 섞이거나 marketCap이 비는 경우가
많아 그걸로 거른다 — 완벽하지는 않지만 추가 조회 없이 되는 선에서의 근사다.
"""
import json
import os
import time

from src.core import net

NASDAQ_SCREENER_URL = 'https://api.nasdaq.com/api/screener/stocks'

# 소프트 차단 재시도. 2026-08-24·25에 us_eod_watchlist가 이걸로 죽어 미국
# 워치리스트가 이틀 결손이었고, 미국 심 3개가 그 세션을 통째로 잃었다.
# HTTP 200에 rows만 비어 오므로 raise_for_status로는 안 걸린다.
#
# 4xx/5xx는 재시도하지 않는다 — 소프트 차단과 달리 반복해봐야 차단만 깊어진다.
SOFT_BLOCK_RETRIES = 4
SOFT_BLOCK_BACKOFF_SEC = (5, 20, 60)
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Accept': 'application/json',
}


def _to_float(v):
    try:
        v = str(v).replace(',', '').strip()
        return float(v) if v else None
    except (TypeError, ValueError):
        return None


def fetch_us_universe(limit: int = 1000) -> list[dict]:
    """나스닥 스크리너에서 미국 상장 종목을 가져온다. 실패하면 예외를 올린다."""
    params = {
        'tableonly': 'true',
        'limit': str(limit),
        'offset': '0',
        # exchange를 아예 보내지 않는다. 2026-08-26 확인 — 'nasdaq,nyse,amex'처럼
        # 콤마로 이으면 HTTP 200에 0행을 준다(단일 값은 동작). 생략하면 세 거래소가
        # 모두 들어온다(NASDAQ의 NVDA·AAPL과 NYSE의 JPM·WMT·XOM 동시 확인).
        # download=true도 같은 날 죽었다 — data.rows를 늘 null로 준다.
        # 정렬을 명시하지 않으면 limit=1000이 "시총 상위 1000"이 아니라
        # API 기본 순서(심볼 알파벳 등)의 앞 1000이 될 수 있다.
        'sortColumn': 'marketcap',
        'sortOrder': 'desc',
    }
    rows = None
    for attempt in range(SOFT_BLOCK_RETRIES):
        # required=True가 `raise_for_status()`를 대신한다 — 4xx/5xx는 바로
        # 올린다(net도 서버가 대답한 실패는 재시도하지 않는다).
        # **아래 소프트 차단 루프는 그대로 둔다**: HTTP 200에 rows만 비어 오는
        # 실패라 net이 볼 수 없다(2026-08-24·25가 그 형태였다).
        r = net.get(NASDAQ_SCREENER_URL, policy=net.FAST, target='nasdaq',
                    params=params, headers=HEADERS, required=True)
        body = r.json()
        data = (body or {}).get('data') or {}
        # 현행은 data.table.rows. data.rows는 구 download 모드의 형태로, 되살아날
        # 경우를 위해 폴백으로만 남긴다.
        rows = (data.get('table') or {}).get('rows') or data.get('rows')
        if rows:
            break
        if attempt < SOFT_BLOCK_RETRIES - 1:
            wait = SOFT_BLOCK_BACKOFF_SEC[min(attempt, len(SOFT_BLOCK_BACKOFF_SEC) - 1)]
            print(f'[US-Universe] 빈 응답(소프트 차단 의심) — {wait}초 뒤 재시도 '
                  f'({attempt + 1}/{SOFT_BLOCK_RETRIES})')
            time.sleep(wait)
    if not rows:
        raise RuntimeError(
            f'나스닥 스크리너가 {SOFT_BLOCK_RETRIES}회 연속 빈 응답을 반환했다'
            '(data.table.rows/data.rows가 null·비어있음) — HTTP 200이지만 '
            '소프트 차단이나 파라미터 변경으로 실패했을 가능성이 높다.'
        )
    out = []
    for row in rows:
        out.append({
            'symbol': row.get('symbol', ''),
            'name': row.get('name', ''),
            'market_cap': _to_float(row.get('marketCap')),
            'country': row.get('country', ''),
            'sector': row.get('sector') or None,
        })
    return out


def filter_universe(rows: list[dict]) -> list[dict]:
    """ETF/우선주/워런트 및 시총 결손 종목을 제외한다."""
    out = []
    for r in rows:
        symbol = r.get('symbol', '')
        if not symbol or any(c in symbol for c in ('.', '^', '/')):
            continue
        mc = r.get('market_cap')
        if not mc or mc <= 0:
            continue
        out.append(r)
    return out


def save_universe(rows: list[dict], path: str) -> None:
    """원자적으로 쓴다 — 임시 파일에 다 쓴 뒤 바꿔 끼운다.

    `open(path, 'w')`로 바로 쓰면 직렬화 도중 중단될 때(Ctrl-C·디스크 가득) 파일이
    잘린 채 남는다. 2026-12-18부터 이 파일은 **갱신이 수동**이고(나스닥이 Actions를
    차단) 사람이 터미널에서 직접 돌리므로 Ctrl-C가 현실적인 입력이다. 예전에는 다음
    런이 나스닥에서 다시 받아 복구했지만 그 경로가 없어졌다 — 여기서 깨지면
    resolve_universe가 폴백할 원본을 잃고 워치리스트가 통째로 빈다.
    """
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f'{path}.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        # BaseException이다 — KeyboardInterrupt가 Exception을 타지 않는다.
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_universe(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []
