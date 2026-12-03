# -*- coding: utf-8 -*-
"""보유 이력 공급 실패 알림은 **사유**를 들고 간다.

2026-12-03, 326030 한 종목의 일봉 공급이 실패해 적응형 청산이 한 사이클 퇴화했다
(런 47002682727, 09:22 KST). 알림은 "KIS가 이력을 주지 않아"라고만 말했고, 실제
사유는 같은 런의 다른 줄에 있었다 — `[KIS 거부] FHKST03010100 HTTP 500`.

그 줄에는 종목코드도 '공급'도 '실패'도 없다. 그래서 진단하던 사람(나)이 틀린
표현으로 두 번 찾고 "사유를 버린다"고 잘못 결론 내렸다. 사유는 버려진 적이 없고
**알림에 실려 있지 않았을 뿐**이다. 알림이 사유를 들고 가면 그 길을 다시 걷지 않는다.

같은 날 확인한 사실 둘(둘 다 고칠 것이 없다):
- 재시도는 `KISDataProvider._get`에 이미 있다. 단 **연결 계열에만** 하고
  HTTP 500·rt_cd!=0에는 일부러 안 한다("서버가 대답한 것이고, 그걸 다시 던지면
  유량제한만 키운다"). 326030은 HTTP 500이라 재시도 대상이 아니었다.
- HTTP 4xx 1건은 **모든 런**에 있다 — 2026-11에 죽은 종목분석 엔드포인트고 별건이다.
  그래서 이 요약은 일봉 TR만 걸러야 한다.
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.trade.kis_data_provider import KISDataProvider
import src.trade.holding_history as hh


def _fresh():
    """거부 집계와 '이미 알렸다' 플래그는 클래스·모듈 레벨이라 테스트가 샌다."""
    KISDataProvider.reject_counts.clear()
    hh._alert_attempted = False


def _capture(codes=('326030',)):
    sent = []
    with mock.patch('src.alerts.send_alert_once', lambda **kw: sent.append(kw)):
        hh._alert_supply_failed(list(codes), lambda *a, **k: None)
    assert len(sent) == 1, sent
    return sent[0]['text']


def test_사유가_알림_본문에_들어간다():
    _fresh()
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'HTTP 500')] += 1
    text = _capture()
    assert 'HTTP 500' in text, '사유가 빠지면 사람이 런 로그를 뒤져야 한다'
    assert '326030' in text


def test_다른_TR의_거부는_섞지_않는다():
    """`FHKST66430300 HTTP 404`는 모든 런에 있는 별건이다. 섞으면 매번 그게
    원인처럼 보여서, 사유를 적는 것이 오히려 오진을 만든다."""
    _fresh()
    KISDataProvider.reject_counts[('FHKST66430300', 'HTTP 404')] += 7
    text = _capture()
    assert 'HTTP 404' not in text
    assert '기록 없음' in text, '일봉 TR 기록이 없으면 "기록 없음"이어야 한다'


def test_기록이_없으면_없다고_말한다():
    """'사유 없음'과 '기록 없음'은 다르다. 연결 차단기가 걸리면 `_get`이
    네트워크에 나가지 않고 거부를 남기지 않는다 — 그때 '문제 없음'으로 읽히면
    '측정 불가'를 0으로 채우는 것과 같은 잘못이 된다."""
    _fresh()
    text = _capture()
    assert '기록 없음' in text
    assert '차단기' in text, '왜 기록이 없을 수 있는지도 같이 말해야 쓸모가 있다'


def test_여러_거부가_있으면_모두_싣는다():
    _fresh()
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'HTTP 500')] += 3
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'EGW00201')] += 2
    text = _capture()
    assert 'HTTP 500x3' in text and 'EGW00201x2' in text, text


def test_TR_상수가_한_곳에만_있다():
    """일봉 TR 문자열을 공급자와 이 요약이 각자 적으면, 한쪽이 바뀔 때 다른 쪽은
    조용히 0건을 센다. 그래서 상수 하나를 공유한다."""
    import io
    root = os.path.join(os.path.dirname(__file__), '..')
    with io.open(os.path.join(root, 'src', 'trade', 'holding_history.py'),
                 encoding='utf-8') as f:
        hh_src = f.read()
    # 주석·독스트링에는 적혀 있어도 되지만 **코드가** 리터럴을 쓰면 안 된다.
    code = '\n'.join(ln for ln in hh_src.split('\n')
                     if not ln.strip().startswith('#'))
    assert 'TR_DAILY_HISTORY' in code, '상수를 안 쓰고 있다'
    assert KISDataProvider.TR_DAILY_HISTORY == 'FHKST03010100'


def test_알림_자체가_터져도_매매를_막지_않는다():
    """알림 경로의 실패를 매매 경로로 올리면 알리려던 문제보다 나빠진다."""
    _fresh()
    def boom(**kw):
        raise RuntimeError('텔레그램 죽음')
    logged = []
    with mock.patch('src.alerts.send_alert_once', boom):
        hh._alert_supply_failed(['326030'], lambda m: logged.append(m))
    assert any('알림 자체가 실패' in m for m in logged), logged


def test_한_프로세스에서_한_번만_시도한다():
    """사이클당 심 17개가 각자 부른다. 매번 보내면 텔레그램 장애 때 심 사이에서
    잘려 주문은 나가고 심 상태가 안 올라간다."""
    _fresh()
    sent = []
    with mock.patch('src.alerts.send_alert_once', lambda **kw: sent.append(kw)):
        for _ in range(5):
            hh._alert_supply_failed(['326030'], lambda *a, **k: None)
    assert len(sent) == 1, '프로세스당 한 번이어야 한다'
