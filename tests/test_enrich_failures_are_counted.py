# -*- coding: utf-8 -*-
"""`_enrich_universe`의 KIS 조회 실패가 **보고되는지** 확인한다.

2026-12-04까지 안 됐다. 세 블록이 모두 `except Exception: pass`였고 로그가 없어
**몇 종목이 왜 결손인지 아무 데도 남지 않았다.** 값을 0으로 지어내지는 않았으니
(세 블록 모두 "값이 있을 때만 붙인다") 거짓 수치는 안 생겼지만, 하류 심이
'측정 불가'로 거르는 이유를 사람이 못 봤다 — 2026-08-19에 종목당 0~3.4%가
quote 전체 결손이던 것도 별도 조사로만 알아냈다.

**예외만 세면 절반이다.** KIS는 `rt_cd≠0`에 빈 dict를 주고 `_get`이 재시도하지
않으므로 가장 흔한 결손이 예외가 아니라 **빈 응답**이다(08-19의 '가짜 실패').
그래서 둘을 따로 센다.

행동으로 검사한다 — "print 문이 소스에 있다"가 아니라 **실제로 그 줄이 나오는지**
본다. 소스스캔이면 문자열만 넣어 두고 호출을 안 해도 통과한다.
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.pipeline.workers import trade_engine


def _worker():
    """ctx 없이 보강만 쓰는 호출부를 흉내낸다 — 이 함수는 그렇게도 불린다."""
    w = trade_engine.TradeEngineWorker.__new__(trade_engine.TradeEngineWorker)
    w.log = lambda *a, **k: None
    w.log_error = lambda *a, **k: None
    return w


class _Kis:
    """조회가 전부 비어서 돌아오는 공급자 — 08-19의 '가짜 실패' 모양."""

    def __init__(self, raise_on=()):
        self.raise_on = raise_on

    def _maybe(self, name):
        if name in self.raise_on:
            raise RuntimeError('boom')

    def get_price_quote(self, code):
        self._maybe('quote')
        return {}

    def get_tick_power(self, code, timeout=None):
        self._maybe('tick')
        return 0.0

    def get_investor_trend_estimate(self, code):
        self._maybe('trend')
        return {}


@pytest.fixture
def _no_naver(monkeypatch):
    """네이버 단계는 이 파일의 관심이 아니다 — 빈 결과로 고정한다."""
    monkeypatch.setattr('src.data.naver_api.investor_trend',
                        lambda code, **kw: [])
    monkeypatch.setattr('src.data.dart_fundamentals.apply',
                        lambda rows: (0, 0))


def _run(monkeypatch, capsys, kis):
    monkeypatch.setattr('src.trade.kis_data_provider.KISDataProvider',
                        lambda *a, **kw: kis)
    out = _worker()._enrich_universe([{'code': '005930', 'price': 70000},
                                      {'code': '000660', 'price': 200000}])
    return out, capsys.readouterr().out


def test_빈_응답도_결손으로_세어_찍는다(monkeypatch, capsys, _no_naver):
    """예외 없이 빈 dict가 오는 경우 — 가장 흔한 결손이고 전에는 완전히 조용했다."""
    out, printed = _run(monkeypatch, capsys, _Kis())

    assert '[Enrich] KIS 결손' in printed, (
        f'결손이 났는데 보고 줄이 없다 — 조용한 실패 그대로다:\n{printed}')
    assert 'quote:빈응답' in printed, f'quote 빈응답을 안 센다:\n{printed}'
    assert 'tick_power:빈응답' in printed, f'체결강도 빈응답을 안 센다:\n{printed}'
    assert 'investor_trend:빈응답' in printed, f'수급 빈응답을 안 센다:\n{printed}'
    # 2종목 × 3콜 = 6건
    assert '6건/2종목' in printed, f'건수·분모가 틀렸다:\n{printed}'
    # 값을 지어내지 않았다는 것도 같이 본다 — 보고만 하고 0을 넣으면 더 나쁘다
    assert all('per' not in s and 'tick_power' not in s for s in out), (
        f'결손인데 필드가 채워졌다 — 0이나 지어낸 값이 들어갔다: {out}')


def test_예외도_사유별로_센다(monkeypatch, capsys, _no_naver):
    out, printed = _run(monkeypatch, capsys,
                        _Kis(raise_on=('quote', 'tick', 'trend')))

    assert 'quote:RuntimeError' in printed, f'예외 사유를 안 남긴다:\n{printed}'
    assert 'tick_power:RuntimeError' in printed, printed
    assert 'investor_trend:RuntimeError' in printed, printed


def test_결손이_없으면_조용하다(monkeypatch, capsys, _no_naver):
    """매 런 찍히면 사람이 읽기를 그만둔다 — 신호가 소음이 되면 가드가 죽는다."""
    class _Ok(_Kis):
        def get_price_quote(self, code):
            return {'per': 10.0, 'pbr': 1.0, 'price': 70000, 'amount': 1,
                    'change_rate_pct': 1.0, 'w52_hgpr': 1, 'w52_lwpr': 1,
                    'open_price': 1, 'day_high': 1, 'day_low': 1, 'prev_close': 1}

        def get_tick_power(self, code, timeout=None):
            return 120.0

        def get_investor_trend_estimate(self, code):
            return {'frgn_fake_ntby_qty': 1, 'orgn_fake_ntby_qty': 1}

    _, printed = _run(monkeypatch, capsys, _Ok())
    assert 'KIS 결손' not in printed, f'결손이 0인데 찍었다:\n{printed}'


def test_보강이_통째로_죽으면_그걸_말한다(monkeypatch, capsys, _no_naver):
    """공급자 생성 실패는 **전 종목**이 per·체결강도 없이 내려간다는 뜻이다.

    조용히 넘기면 하류 게이트가 '전량 결손'으로 읽어 매수를 전부 막는다 —
    2026-08-13 실전 0체결이 그 모양이었다.
    """
    def _boom(*a, **kw):
        raise RuntimeError('provider down')

    monkeypatch.setattr('src.trade.kis_data_provider.KISDataProvider', _boom)
    _worker()._enrich_universe([{'code': '005930', 'price': 70000}])
    printed = capsys.readouterr().out

    assert 'KIS 보강 전체 실패' in printed, (
        f'보강이 통째로 죽었는데 조용하다:\n{printed}')
    assert 'provider down' in printed, f'이유를 안 남긴다:\n{printed}'
