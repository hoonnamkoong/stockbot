# -*- coding: utf-8 -*-
"""야후 v8 chart 일봉 — **비선택** 가격 패널의 원천.

## 왜 야후인가 (실측으로 고른 것이다)

레포 안 일봉은 `ohlcv_top100.csv` 하나뿐이고 **KOSPI top100**이다. 분봉
(`minute_*.csv`)은 봇이 보던 종목만 써서 **일중 평균 +4.247%**(중앙 +2.869%)인
급등 선택 표본이므로 횡단면 벤치마크로 쓸 수 없다(비선택 ohlcv는 −0.002%).
그래서 전수 모집단을 받을 레포 밖 원천이 필요했다.

후보 셋을 2026-12-08에 실호출로 재고했다:

| 원천 | 종가가 정규장 종가인가 | 비고 |
|---|---|---|
| **야후 v8 chart** | **예 — ohlcv_top100과 425/425 일치** | 채택 |
| 네이버 `siseJson.naver` | **아니다 — 35~41%만 일치**(차이 1% 초과가 20.5%) | 탈락 |
| 네이버 `item/sise_day.naver` | 측정 불가 | **HTTP 410 Gone** |
| 금융위원회(data.go.kr) | 측정 불가 | 키가 관세청 전용 구독 → 403 |
| KIS `FHKST03010100` | 미측정 | 장중 토큰 재발급이 실거래를 깨므로 안 했다 |

`siseJson`은 시가·거래량은 100% 일치하는데 **종가만** 다르다. 그게 무엇인지는
미확정이다(정규장 밖 체결 가설은 거래량이 100% 일치하는 것과 어긋난다) —
정본성 판정에 불필요해 열어 둔다. 자세한 경위는 볼트
`0 맥락/eod-bar-finalized-twice.md`.

## 계약

- 심볼은 `<6자리코드><.KS|.KQ>`. KOSPI=`.KS`, KOSDAQ=`.KQ`.
- **raw OHLC**(`indicators.quote[0]`)를 쓴다. `adjclose`는 쓰지 않는다 — 분할
  조정된 값과 미조정 값을 섞으면 갭이 생긴다.
- 날짜는 **KST 기준**으로 환산한다. 응답 `timestamp`는 UTC epoch이고, 한국장
  09:00 KST는 UTC 00:00이라 UTC 날짜로 찍으면 하루가 밀리지 않지만, 서머타임이
  없는 KST로 명시해 두면 그 추론에 의존하지 않는다.
- 어느 날의 `open`/`close`가 null이면 **그 행을 버린다.** 0으로 채우지 않는다
  (금융 수치에 거짓을 만들지 않는다 — 프로젝트 금지사항).
- 실패는 `None`. 빈 리스트(`[]`)는 "정상 응답인데 그 창에 봉이 없다"(신규 상장·
  거래정지·폐지)이고 실패와 **구분된다.**
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from src.core import net
from src.core.clock import KST

BASE = 'https://query1.finance.yahoo.com/v8/finance/chart/'
SUFFIX = {'KOSPI': '.KS', 'KOSDAQ': '.KQ'}

# 야후는 브라우저가 아닌 UA에 간헐적으로 429를 준다. 실측(150종목·워커 4)에서는
# 이 UA로 오류 0%였다.
HEADERS = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}


def symbol(code: str, market: str) -> str:
    """`005930`+`KOSPI` → `005930.KS`. 모르는 시장이면 `KeyError`를 올린다 —
    조용히 `.KS`로 떨어뜨리면 코스닥 전체가 틀린 심볼로 조회돼 **빈 패널**이
    되고, 그건 '데이터가 없다'와 구분이 안 된다."""
    return f'{code}{SUFFIX[market]}'


def _epoch(d: str, *, end: bool = False) -> int:
    """`YYYYMMDD` → epoch. 끝은 그날을 포함하도록 +1일 한다."""
    dt = datetime.strptime(d, '%Y%m%d').replace(tzinfo=KST)
    if end:
        dt += timedelta(days=1)
    return int(dt.timestamp())


def parse(payload: bytes | str) -> list[dict] | None:
    """응답 본문 → 행 목록. 모양이 아니면 `None`(실패와 같게 취급한다)."""
    try:
        doc = json.loads(payload)
        res = (doc.get('chart') or {}).get('result') or []
        if not res:
            return None
        node = res[0]
        stamps = node.get('timestamp') or []
        q = ((node.get('indicators') or {}).get('quote') or [{}])[0]
    except (ValueError, TypeError, AttributeError, IndexError, KeyError):
        return None

    out = []
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = q['open'][i], q['high'][i], q['low'][i], q['close'][i]
            v = (q.get('volume') or [None] * len(stamps))[i]
        except (KeyError, TypeError, IndexError):
            return None
        # 시가·종가가 없으면 그 날은 쓸 수 없다. 고·저·거래량은 비워 둔다.
        if not o or not c:
            continue
        out.append({
            'date': datetime.fromtimestamp(ts, KST).strftime('%Y%m%d'),
            'open': float(o), 'close': float(c),
            'high': float(h) if h else None,
            'low': float(l) if l else None,
            'volume': int(v) if v is not None else None,
        })
    return out


def daily_bars(code: str, market: str, since: str, until: str, *,
               session=None, reasons: dict | None = None) -> list[dict] | None:
    """`since`~`until`(둘 다 `YYYYMMDD`, 포함) 일봉. 실패는 `None`."""
    url = (f'{BASE}{symbol(code, market)}'
           f'?period1={_epoch(since)}&period2={_epoch(until, end=True)}'
           f'&interval=1d')
    res = net.get(url, policy=net.BULK, target='yahoo_chart',
                  session=session, reasons=reasons, headers=HEADERS)
    if res is None:
        return None
    return parse(res.content)
