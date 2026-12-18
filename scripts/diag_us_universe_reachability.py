# -*- coding: utf-8 -*-
"""runner에서 api.nasdaq.com에 닿는 경로가 하나라도 있는지 잰다. 아무것도 고치지 않는다.

2026-12-17~18에 us_eod_watchlist가 **4연속**으로 `NetError: ReadTimeout`을 내고 직전
유니버스로 폴백했다. 그런데 같은 코드가 **로컬에서는 0.7초에 993종목**을 받는다
(`fetch_us_universe()` 실측, raw=1000 filtered=993). 그래서 의심 대상이 코드가 아니라
출발지다 — 이 스크립트가 그 둘을 가른다.

읽기만 하고 로그만 남긴다. db-data를 건드리지 않고 알림도 보내지 않는다.

**차단기 오염을 target으로 피한다.** ①은 실전과 똑같이 `net.FAST`(read=5·attempts=3)로
치므로 세 번 실패하면 `target='nasdaq'`의 차단기가 열린다. 그 뒤 같은 target을 쓰면
뒤따르는 판정이 전부 `breaker_open`으로 나오고, 그건 도달성이 아니라 앞 실패의 잔상이다
([[blip-poisons-the-check-behind-the-loop]]). 그래서 ②부터는 **probe마다 다른 target**을
주고, 정책도 차단기를 안 거는 `_DIAG`(breaker_streak=0)로 바꾼다.

`requests`를 직접 부르지 않는다 — `tests/test_core_net.py`의 이관 가드가 그걸 막고,
그 가드가 옳다. 우회하려던 것은 차단기뿐이었고 그건 target으로 해결된다.

**대조는 실제 쓸 클라이언트로 한다.** 2026-12-18 로컬 진단에서 `curl`만 막히고
`requests`는 0.3초에 200을 받는 것을 "도메인 전체 차단"으로 잘못 읽었다
([[fred-blocks-urllib-not-curl]]의 거울상). 그래서 본 판정은 실제 스택(`net`→`requests`)으로
하고 `curl`은 워크플로의 참고용 대조로만 둔다.

종료 코드는 항상 0이다. **여기서는 실패가 정상 결과일 수 있다** — 빨간 X로 끝나면
"진단이 고장났다"와 "진단이 차단을 찾아냈다"가 같은 모양이 된다.
"""
import time

from src.core import net

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
HDRS = {'User-Agent': UA, 'Accept': 'application/json'}
SCREENER = 'https://api.nasdaq.com/api/screener/stocks'
PARAMS = {'tableonly': 'true', 'limit': '5', 'offset': '0',
          'sortColumn': 'marketcap', 'sortOrder': 'desc'}

# 진단 전용 정책. 재시도 1회로 **한 번의 시도를 그대로** 보고, 차단기를 안 걸어
# (breaker_streak=0) 앞 probe의 실패가 뒤를 오염시키지 않게 한다. read를 길게 둔 것은
# "느려서 못 받는가"와 "서버가 끊는가"를 가르기 위해서다.
_DIAG = net.Policy('DIAG', connect=5, read=60, attempts=1, backoff=0,
                   breaker_streak=0, recovery_sec=0)


def report(label: str, fn) -> None:
    """한 경로를 재고 한 줄로 남긴다. 예외는 타입과 메시지를 같이 찍는다."""
    t = time.time()
    try:
        detail = fn()
        print(f'[진단] {label} → 성공  {detail}  ({time.time() - t:.1f}s)')
    except Exception as e:
        print(f'[진단] {label} → 실패  {type(e).__name__}: '
              f'{str(e)[:160]}  ({time.time() - t:.1f}s)')


def _rows(r) -> str:
    """스크리너 응답에서 행 수를 센다. HTTP 200에 rows만 비는 소프트 차단을 가르려면
    상태 코드만으로는 모자란다 — 08-24·25가 정확히 그 모양이었다."""
    data = (r.json() or {}).get('data') or {}
    rows = (data.get('table') or {}).get('rows') or data.get('rows') or []
    return f'HTTP {r.status_code} rows={len(rows)} bytes={len(r.content)}'


def p_real_path() -> str:
    """실전과 같은 경로. net.FAST는 connect=3 read=5 attempts=3이고 target='nasdaq'이다."""
    from src.data.us_universe import fetch_us_universe, filter_universe
    u = fetch_us_universe(limit=1000)
    return f'raw={len(u)} filtered={len(filter_universe(u))}'


def p_long_read() -> str:
    """오래 기다리면 오는가. 로컬에서는 90초를 줘도 21.6초에 서버가 RST를 보냈다."""
    return _rows(net.get(SCREENER, policy=_DIAG, target='diag-long',
                         params=PARAMS, headers=HDRS, required=True))


def p_no_headers() -> str:
    return _rows(net.get(SCREENER, policy=_DIAG, target='diag-nohdr',
                         params=PARAMS, required=True))


def p_other_nasdaq_path() -> str:
    """스크리너만 막힌 건지 호스트가 막힌 건지."""
    r = net.get('https://api.nasdaq.com/api/quote/AAPL/info', policy=_DIAG,
                target='diag-quote', params={'assetclass': 'stocks'},
                headers=HDRS, required=True)
    return f'HTTP {r.status_code} bytes={len(r.content)}'


def p_www_root() -> str:
    r = net.get('https://www.nasdaq.com/', policy=_DIAG, target='diag-www',
                headers={'User-Agent': UA}, required=True)
    return f'HTTP {r.status_code} bytes={len(r.content)}'


def p_control_sec() -> str:
    """대조군. 같은 런에서 SEC가 멀쩡하면 runner의 외부망 자체는 정상이다."""
    r = net.get('https://www.sec.gov/files/company_tickers.json', policy=_DIAG,
                target='diag-sec', headers={'User-Agent': 'stockbot diagnostics'},
                required=True)
    return f'HTTP {r.status_code} bytes={len(r.content)}'


def p_egress_ip() -> str:
    """출발 IP. 차단이 대역 단위인지 판단하려면 어디서 나가는지를 알아야 한다."""
    r = net.get('https://api.ipify.org', policy=_DIAG, target='diag-ip',
                required=True)
    return f'출발 IP {r.text.strip()}'


def main() -> int:
    print('=== us_universe 도달성 진단 (읽기 전용) ===')
    report('① 실제 경로 fetch_us_universe(net.FAST)', p_real_path)
    report('② 스크리너 · read 60초 · 재시도 없음  ', p_long_read)
    report('③ 스크리너 · 헤더 없이                ', p_no_headers)
    report('④ api.nasdaq.com 다른 경로(quote)     ', p_other_nasdaq_path)
    report('⑤ www.nasdaq.com 루트                 ', p_www_root)
    report('⑥ 대조군 sec.gov                      ', p_control_sec)
    report('⑦ 출발 IP                             ', p_egress_ip)
    print('=== 끝 — 판정은 사람이 한다 ===')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
