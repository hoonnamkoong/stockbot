# -*- coding: utf-8 -*-
"""리베로 나우캐스트용 외부 시장 피처 — 당일 등락률 스냅샷.

왜 필요한가: 현행 예측기 `naive`(직전 실측 breadth 유지)의 EOD 오차는 09시에
15.5%p였다가 15시에 3.4%p로 줄어든다(51거래일). 그 오차는 "09시 이후 시장이
움직인 만큼"이고, naive는 **그 움직임의 단서를 하나도 안 본다.**

한국 장중에 같이 움직이는 것들이 단서가 될 수 있다 — 닛케이(같은 시간대),
S&P 선물(24시간), 원달러. 그런데 `intraday_score_log` 1,200건에는 breadth만
있어서 **소급 검증이 불가능하다.** 그래서 먼저 기록부터 시작한다.

이 모듈은 예측하지 않는다. 피처를 모아 로그에 남기기만 한다 — 계수를 붙이는 건
표본이 쌓인 뒤의 일이고, 지금 붙이면 같은 데이터로 계수를 뽑고 같은 데이터로
채점하는 짓이 된다(그 함정은 평균회귀 계수에서 이미 한 번 밟았다: 인샘플
+0.4%p가 OOS에서 −0.75%p였다).

실패한 항목은 **None**이다. 0으로 채우지 않는다 — 0%는 "보합"이라는 뜻이고
"못 쟀다"와 전혀 다르다.
"""
import json
import urllib.request

# 야후 차트 API. `Mozilla/5.0` UA가 필요하다 — python-urllib 기본 UA로는 429가
# 돌아온다(2026-12-15 실측). src/data/us_ohlcv.py가 같은 헤더를 쓴다.
HEADERS = {'User-Agent': 'Mozilla/5.0'}
BASE = 'https://query1.finance.yahoo.com/v8/finance/chart/'

# 한국 장중에 관측 가능한 것만 넣는다. 미국 현물 지수는 한국 장중에 멈춰 있어
# 전일 종가를 반복할 뿐이라 뺐다 — 선물(ES=F)이 그 자리를 대신한다.
SYMBOLS = {
    'kospi': '%5EKS11',    # 코스피: breadth와 같은 시장. 지수는 연속값이라
                           # 이산적인 breadth보다 노이즈가 작을 수 있다
    'nikkei': '%5EN225',   # 닛케이: 09:00~15:30이 한국과 거의 겹친다
    'es_fut': 'ES%3DF',    # S&P500 선물: 한국 장중에도 거래된다
    'usdkrw': 'KRW%3DX',   # 원달러: 외국인 수급의 대리 변수
}


def _pct_change(symbol: str, timeout: float) -> float | None:
    """당일 등락률(%). 못 재면 None."""
    req = urllib.request.Request(BASE + symbol + '?range=1d&interval=1d',
                                 headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        meta = json.loads(r.read())['chart']['result'][0]['meta']
    price = meta.get('regularMarketPrice')
    prev = meta.get('chartPreviousClose') or meta.get('previousClose')
    if not price or not prev:
        return None
    return round((price / prev - 1) * 100, 3)


def fetch_market_features(timeout: float = 8.0, log=print) -> dict:
    """당일 등락률 스냅샷. 키는 SYMBOLS와 같고, 못 잰 항목의 값은 None.

    한 심볼이 실패해도 나머지는 돌려준다 — 전부 아니면 전무로 묶으면 야후가
    한 종목에서 429를 줄 때 그날 피처가 통째로 빈다.
    """
    out: dict[str, float | None] = {}
    for key, symbol in SYMBOLS.items():
        try:
            out[key] = _pct_change(symbol, timeout)
        except Exception as e:
            out[key] = None
            log(f'[Features] {key} 조회 실패: {type(e).__name__}: {e}')
    return out
