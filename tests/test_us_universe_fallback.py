# -*- coding: utf-8 -*-
"""스크리너가 죽어도 직전 유니버스로 워치리스트는 만든다.

2026-08-24·25에 나스닥 스크리너 소프트 차단으로 us_eod_watchlist가 예외로 죽었고,
미국 심 3개가 그 세션에 워치리스트 없이 들어갔다 — 매매도 손절도 0건.

유니버스는 **상장 종목 목록**이라 하루 이틀 낡아도 거의 안 변한다. 워치리스트가
아예 없는 것보다 하루 묵은 유니버스로 만드는 쪽이 낫다. 다만 조용히 넘어가면
안 된다 — 알림을 보내고, 파일 자체는 config/data_freshness.yaml이 계속 지적한다.

**폴백도 비면 실패다.** 빈 유니버스로 "정상 종료"하면 워치리스트 0종목이
정상처럼 보인다([[no-fabricated-financial-values]]).
"""
from unittest import mock

import pytest

from scripts import run_eod_sim_us as r


def test_스크리너가_죽으면_직전_유니버스를_쓴다():
    prev = [{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]
    alerts = []
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('소프트 차단')), \
         mock.patch.object(r, 'load_universe', return_value=prev), \
         mock.patch.object(r.alerts, 'send_alert', side_effect=lambda t, **k: alerts.append(t)):
        rows, stale = r.resolve_universe('data/us_universe.json')
    assert rows == prev and stale is True
    assert alerts == [], '폴백은 이제 정상 상태다 — 매 런 알리면 도배가 된다'


def test_스크리너가_살아있으면_그걸_쓴다():
    fresh = [{'symbol': 'NVDA', 'name': 'NVIDIA', 'market_cap': 2.0}]
    with mock.patch.object(r, 'fetch_us_universe', return_value=fresh), \
         mock.patch.object(r, 'filter_universe', side_effect=lambda x: x), \
         mock.patch.object(r, 'load_universe') as lu:
        rows, stale = r.resolve_universe('data/us_universe.json')
    assert rows == fresh and stale is False
    lu.assert_not_called()


def test_폴백도_비면_실패다():
    """빈 유니버스로 정상 종료하면 워치리스트 0종목이 정상처럼 보인다."""
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('소프트 차단')), \
         mock.patch.object(r, 'load_universe', return_value=[]), \
         mock.patch.object(r.alerts, 'send_alert'):
        with pytest.raises(RuntimeError):
            r.resolve_universe('data/us_universe.json')


def test_폴백을_썼으면_유니버스_파일을_덮어쓰지_않는다():
    """직전 파일을 그대로 다시 저장하면 커밋 시각이 갱신돼 신선도 감사가 속는다."""
    prev = [{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('x')), \
         mock.patch.object(r, 'load_universe', return_value=prev), \
         mock.patch.object(r.alerts, 'send_alert'), \
         mock.patch.object(r, 'save_universe') as save:
        rows, stale = r.resolve_universe('data/us_universe.json')
        if not stale:
            r.save_universe(rows, 'data/us_universe.json')
    save.assert_not_called()


def test_폴백_사유가_런_로그에도_남는다(capsys):
    """폴백 사유는 알림만이 아니라 Actions 로그에도 남아야 한다.

    2026-12-17~18에 실제로 3연속 폴백이 났는데 런 로그에 원인이 한 줄도 없었다.
    except가 send_alert만 부르고, send_alert도 성공하면 조용하며, net은 NetError를
    올릴 뿐 로그를 안 남기기 때문이다. 그래서 타임아웃인지 4xx인지 소프트 차단인지
    가를 수 없었다 — 대응이 서로 다른데도. 알림은 지나가고 로그는 남는다.
    """
    prev = [{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('소프트 차단')), \
         mock.patch.object(r, 'load_universe', return_value=prev), \
         mock.patch.object(r.alerts, 'send_alert'):
        r.resolve_universe('data/us_universe.json')
    out = capsys.readouterr().out
    assert 'RuntimeError' in out, '예외 타입이 런 로그에 없다'
    assert '소프트 차단' in out, '예외 메시지가 런 로그에 없다'


def test_폴백_중에도_워치리스트가_전부_비면_알린다():
    """폴백 알림을 걷는 것이 사고 알림까지 걷어서는 안 된다.

    폴백은 정상 상태가 됐지만 세 심이 동시에 0종목인 것은 여전히 사고다. 알림을
    줄이는 변경이 '줄여야 할 것'과 '남겨야 할 것'을 같이 지우지 않았는지 지킨다.
    """
    prev = [{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('ReadTimeout')), \
         mock.patch.object(r, 'load_universe', return_value=prev), \
         mock.patch.object(r, 'fetch_cik_map', return_value={}), \
         mock.patch.object(r, 'build_watchlists_for_universe', return_value=({}, {}, {})), \
         mock.patch.object(r, 'save_sim1_watchlist'), \
         mock.patch.object(r, 'save_sim2_watchlist'), \
         mock.patch.object(r, 'save_sim3_watchlist'), \
         mock.patch.object(r, 'refresh_sim4_watchlist'), \
         mock.patch.object(r, 'load_sim1_holdings', return_value=set()), \
         mock.patch.object(r.alerts, 'send_alert') as alert:
        r._run()
    bodies = [c.args[0] for c in alert.call_args_list]
    assert any('전부 비었' in b for b in bodies), '폴백 중 전멸을 조용히 넘겼다'
    assert not any('유니버스 조회 실패' in b for b in bodies), '폴백 알림이 아직 간다'
