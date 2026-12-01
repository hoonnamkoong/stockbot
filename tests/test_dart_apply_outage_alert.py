# -*- coding: utf-8 -*-
"""대체 경로가 비면 사람에게 알린다 — 노이즈를 침묵으로 바꾸지 않기 위해.

KIS 종목분석 7종이 2026-11-11 16:00에 404가 됐고, EOD 수집이 종목마다 그 TR을
계속 때렸다. 290종목이면 290번 전부 거부라 거부율 100%가 되어
`notify_kis_refusals`가 **매일** 울렸다. 알림은 참이었지만 낡았다 — 경로는 실제로
죽었고 성장률은 이미 DART로 옮겼으므로, 고칠 자리는 알림이 아니라 호출부였다.

그런데 호출부만 지우면 그 tr_id의 거부율 알림도 같이 사라진다. 2026-12-01 실측에서
DART 적용은 `0/289`였다 — 성장률은 **여전히 전량 결손**이다. 지우고 끝내면 시끄럽지만
참인 신호를 **침묵**으로 바꾸는 것이고, 그게 바로 종목분석 차단이 13일 조용했던
방식이다(계측은 있고 발화가 없었다).

그래서 같은 꼴의 기제를 대체 경로에도 둔다: **분모를 가진 전량 결손**.
부분 결손은 세지 않는다 — 적자 종목은 PER을 일부러 비우므로 정상 동작이다.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src import alerts

NOW = datetime.datetime(2026, 12, 1, 16, 10)


def _fired(monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, 'send_alert_once',
                        lambda key, text, now, **kw: sent.append((key, text)) or True)
    return sent


def test_전량_결손이면_알린다(monkeypatch):
    """2026-12-01 실측 그 값(0/289)이 발화해야 한다."""
    sent = _fired(monkeypatch)
    assert alerts.notify_dart_apply_outage(0, 289, now=NOW) is True
    assert len(sent) == 1
    key, text = sent[0]
    assert key == 'dart_apply_zero'
    assert '289' in text
    # 복구 방향을 본문에 적는다 — 죽은 KIS 경로로 되돌리는 것은 복구가 아니다.
    assert 'dart_fundamentals.json' in text
    assert 'FHKST66430300' in text


def test_한_건이라도_붙었으면_침묵한다(monkeypatch):
    """부분 결손은 정상이다. 적자 종목은 PER을 일부러 비운다."""
    sent = _fired(monkeypatch)
    assert alerts.notify_dart_apply_outage(1, 289, now=NOW) is False
    assert sent == []


def test_표본이_작으면_침묵한다(monkeypatch):
    """후보 3개 중 0건으로는 캐시 사망을 말할 수 없다 — 분모가 없으면
    지어내지 않는다(금융 수치와 같은 원칙을 알림에도 적용한다)."""
    sent = _fired(monkeypatch)
    assert alerts.notify_dart_apply_outage(0, 3, now=NOW) is False
    assert sent == []


def test_후보가_아예_없으면_침묵한다(monkeypatch):
    """수집이 0종목인 날(휴장·예산 소진)은 캐시 문제가 아니다."""
    sent = _fired(monkeypatch)
    assert alerts.notify_dart_apply_outage(0, 0, now=NOW) is False
    assert sent == []


def test_경계값(monkeypatch):
    """임계 바로 아래는 침묵, 임계에서는 발화 — 경계를 코드가 아니라
    테스트가 고정한다."""
    n = alerts.DART_APPLY_MIN_CANDIDATES
    sent = _fired(monkeypatch)
    assert alerts.notify_dart_apply_outage(0, n - 1, now=NOW) is False
    assert alerts.notify_dart_apply_outage(0, n, now=NOW) is True
    assert len(sent) == 1

# --- EOD 배선 --------------------------------------------------------------

def test_eod_수집이_이_알림을_실제로_부른다(monkeypatch):
    """함수만 있고 아무도 안 부르면 침묵과 같다 — 2026-11-11 사고의 형태다.

    `notify_kis_refusals`도 계측은 있었고 발화 배선이 없어서 13일 조용했다.
    그래서 배선 자체를 고정한다.
    """
    import time as _t
    from scripts.run_eod_sims import candidates_from_kis_live
    from src.data import dart_fundamentals

    today = _t.strftime('%Y%m%d')
    hist = [{'date': f'2020{i:05d}', 'close': 100.0 + i, 'amount': 1_000_000_000}
            for i in range(230)]
    hist[-1] = dict(hist[-1], date=today)

    class _Kis:
        def get_daily_history(self, code, days=230):
            return hist

        def get_price_quote(self, code):
            return {'price': 500.0, 'amount': 2_000_000_000,
                    'w52_hgpr': 600, 'w52_lwpr': 300}

    # 캐시가 비어 전량 결손인 상태를 흉내낸다(2026-12-01 실측은 0/289였다).
    monkeypatch.setattr(dart_fundamentals, 'apply', lambda *a, **k: (0, 289))
    seen = []
    monkeypatch.setattr(alerts, 'notify_dart_apply_outage',
                        lambda applied, total, **kw: seen.append((applied, total)))

    candidates_from_kis_live([('005930', '삼성전자')], _Kis(), pace_interval=0)

    assert seen == [(0, 289)], f'EOD가 결손 알림을 부르지 않았다: {seen}'
