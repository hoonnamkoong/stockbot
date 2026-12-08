"""야후 일봉 파서 — **실패·결손·0을 섞지 않는다.**

이 모듈이 비선택 가격 패널의 유일한 원천이므로, 조용히 틀린 값을 흘리면 그 위의
모든 횡단면 측정이 틀린다. 2026-12-08에 그런 일이 실제로 있었다: 급등 선택된
분봉 패널(일중 평균 +4.247%)을 비선택 패널과 섞어 벤치마크로 쓰자 t=-13.37이
나왔고 전부 결함이었다.

원천 선정 자체도 측정으로 했다 — 네이버 `siseJson`은 **종가가 다르다**(야후·
`ohlcv_top100`과 35~41%만 일치). 그 사실을 소스에 고정해 두는 가드가 아래 있다.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data import yahoo_daily as yd

KST = timezone(timedelta(hours=9))


def _payload(days, *, drop=(), volume=True):
    """야후 v8 응답 모양. `days`는 (YYYYMMDD, o, h, l, c, v)."""
    ts, o, h, l, c, v = [], [], [], [], [], []
    for d, oo, hh, ll, cc, vv in days:
        ts.append(int(datetime.strptime(d, '%Y%m%d')
                      .replace(hour=9, tzinfo=KST).timestamp()))
        o.append(oo); h.append(hh); l.append(ll); c.append(cc); v.append(vv)
    q = {'open': o, 'high': h, 'low': l, 'close': c}
    if volume:
        q['volume'] = v
    for k in drop:
        q.pop(k, None)
    return json.dumps({'chart': {'result': [
        {'timestamp': ts, 'indicators': {'quote': [q]}}]}})


def test_심볼은_시장별_접미사를_붙인다():
    assert yd.symbol('005930', 'KOSPI') == '005930.KS'
    assert yd.symbol('950160', 'KOSDAQ') == '950160.KQ'


def test_모르는_시장은_조용히_넘어가지_않는다():
    """`.KS`로 떨어뜨리면 코스닥 전체가 틀린 심볼로 조회돼 **빈 패널**이 되고,
    그건 '데이터가 없다'와 구분이 안 된다. 그래서 fail-closed다."""
    with pytest.raises(KeyError):
        yd.symbol('123456', 'KONEX')


def test_정상_응답을_행으로_바꾼다():
    rows = yd.parse(_payload([('20261204', 207500, 210500, 188400, 188800, 26210588)]))
    assert rows == [{'date': '20261204', 'open': 207500.0, 'close': 188800.0,
                     'high': 210500.0, 'low': 188400.0, 'volume': 26210588}]


def test_시가나_종가가_없는_날은_버린다():
    """0으로 채우면 '측정 불가'가 '값이 0'이 된다 — 프로젝트 금지사항."""
    rows = yd.parse(_payload([
        ('20261203', 195500, 202000, 194500, 201000, 14065306),
        ('20261204', None, 210500, 188400, None, 0),
    ]))
    assert [r['date'] for r in rows] == ['20261203']


def test_고저거래량_결손은_0이_아니라_None():
    rows = yd.parse(_payload([('20261204', 100, None, None, 110, None)]))
    assert rows[0]['high'] is None and rows[0]['low'] is None
    assert rows[0]['volume'] is None
    assert rows[0]['open'] == 100.0 and rows[0]['close'] == 110.0


def test_빈_결과와_깨진_응답은_다르다():
    """`[]`는 '정상 응답인데 그 창에 봉이 없다'(신규상장·거래정지)이고
    `None`은 실패다. 섞으면 성공률 집계가 거짓말을 한다."""
    assert yd.parse(_payload([])) == []
    assert yd.parse('{"chart": {"result": []}}') is None
    assert yd.parse('not json') is None
    assert yd.parse('{"chart": {}}') is None


def test_quote에_필수_키가_없으면_실패로_본다():
    assert yd.parse(_payload([('20261204', 1, 2, 3, 4, 5)], drop=('close',))) is None


def test_날짜는_KST로_찍는다():
    """UTC로 찍으면 한국장 09:00(=UTC 00:00)은 안 밀리지만 장 마감 뒤 수집·
    서머타임 추론에 의존하게 된다. 명시해 두고 그 추론을 끊는다."""
    assert 'KST' in yd.__doc__ or yd.KST.utcoffset(None) == timedelta(hours=9)
    rows = yd.parse(_payload([('20261204', 1, 1, 1, 1, 1)]))
    assert rows[0]['date'] == '20261204'


def test_adjclose를_쓰지_않는다():
    """분할 조정값과 미조정값을 섞으면 갭이 생긴다(야후 시간봉에서 +2400% 갭을
    낸 이력). raw OHLC만 쓴다는 결정을 소스에 고정한다."""
    src = open(yd.__file__, encoding='utf-8').read()
    body = src.split('def parse', 1)[1]
    assert 'adjclose' not in body, 'parse가 adjclose를 읽으면 안 된다'


def test_네이버_siseJson은_원천이_아니다():
    """2026-12-08 실측: `siseJson` 종가는 야후·`ohlcv_top100`과 35~41%만
    일치한다(정본은 야후와 425/425). 되살리려면 이 테스트를 먼저 지워야 한다."""
    src = open(yd.__file__, encoding='utf-8').read()
    code = ''.join(ln for ln in src.splitlines(True)
                   if not ln.lstrip().startswith('#'))
    code = code.split('"""', 2)[-1]          # 모듈 독스트링 뒤만 본다
    assert 'siseJson' not in code
    assert 'query1.finance.yahoo.com' in code
