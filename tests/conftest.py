import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


@pytest.fixture(autouse=True)
def _isolate_alert_dedup(tmp_path, monkeypatch):
    """알림 쿨다운 상태를 테스트마다 격리한다.

    src/alerts.py는 "같은 장애로 2분마다 울리지 않는다"를 data/alert_dedup.json에
    기록해서 지킨다. 격리하지 않으면 두 가지가 깨진다.
      1. 레포의 실제 data/ 에 파일이 생겨 작업 트리를 더럽힌다.
      2. 앞 테스트가 남긴 쿨다운 때문에 뒤 테스트의 알림이 억제되어, 테스트가
         실행 순서에 따라 통과했다 실패했다 한다(2026-08-08에 실제로 겪었다).
    """
    monkeypatch.setattr('src.alerts.DEFAULT_DATA_DIR', str(tmp_path / 'alert_state'))
    # "이 런이 쿨다운을 기록했는가"도 프로세스 상태다. 안 되돌리면 앞 테스트가
    # 켜둔 플래그 때문에 뒤 테스트가 배포 목록에 알림 파일을 넣는다.
    monkeypatch.setattr('src.alerts._state_written', False)


@pytest.fixture(autouse=True)
def _reset_kis_connection_breaker(monkeypatch):
    """KIS 연결 차단기도 프로세스 상태다 — 위 쿨다운과 같은 계열의 누수다.

    KISDataProvider._conn_fail_streak는 클래스 레벨이라(program_trader가 매 호출
    새 인스턴스를 만들기 때문에 그래야 한다) 앞 테스트가 올려둔 값이 남는다.
    임계를 넘긴 채로 넘어오면 뒤 테스트의 KIS 호출이 네트워크를 아예 안 타고
    {}를 받는다 — 실행 순서에 따라 통과했다 실패했다 하게 된다.
    """
    from src.trade.kis_data_provider import KISDataProvider
    monkeypatch.setattr(KISDataProvider, '_conn_fail_streak', 0)


@pytest.fixture(autouse=True)
def _reset_net_breaker(monkeypatch):
    """src.core.net의 대상별 차단기도 프로세스 상태다 — 위 KIS 차단기와 같은 계열.

    2026-09-09에 실제로 겪었다: 네이버 실패를 만드는 테스트가 차단기를 열어 두면
    **다음 테스트의 정상 경로가 0회 호출**이 되고, 성공을 검증하는 테스트에
    `{'breaker_open': 9}`가 찍힌다. 대상 키가 테스트마다 다르므로 통째로 비우는
    것이 맞다 — 남겨서 의미가 있는 상태가 아니다.
    """
    from src.core import net
    monkeypatch.setattr(net, '_STREAKS', {})
    monkeypatch.setattr(net, '_OPENED_AT', {})


@pytest.fixture(autouse=True)
def _no_real_telegram(monkeypatch):
    """실제 텔레그램 발송을 전 테스트에서 막는다.

    attach_holding_history가 보유 종목이 있는 모든 비-EOD 심에서 돌고, 공급 실패 시
    알림을 보낸다. 이 개발 머신에는 운영 환경변수가 있을 수 있어서, 막지 않으면
    엔진 경로를 타는 테스트 하나가 진짜 메시지를 쏜다(CI는 시크릿이 없어 조용히
    통과하므로 초록이어도 안전하다는 증거가 못 된다).

    `src.alerts._telegram_manager`가 아니라 그 안에서 import하는 **클래스**를 바꾼다 —
    휴장 판정 알림 테스트들이 `src.telegram_manager.TelegramManager`를 직접 갈아끼우는데,
    `_telegram_manager`를 통째로 바꾸면 그 테스트들의 fake가 우회돼 깨진다.
    **범위**: 이 클래스 교체는 alerts 경로(함수 안 import)만 막는다. `notifier.py`처럼
    TelegramManager를 모듈 레벨로 바인딩한 곳은 못 막으므로, 모든 발송의 단일 HTTP 관문인
    `src.core.notify._post`도 같이 막는다(아래 `_no_real_http_post`).
    기본 동작은 자격증명이 없는 CI와 같다: send_message가 False를 돌려준다(True면
    "알림이 나갔다"가 기록돼 쿨다운 파일이 배포 목록에 들어간다). 개별 테스트가
    자기 fake를 setattr하면 이 기본값을 덮어쓴다.
    """
    class _NullTelegramManager:
        def __init__(self, *a, **k):
            pass

        def send_message(self, *a, **k):
            return False

    monkeypatch.setattr('src.telegram_manager.TelegramManager', _NullTelegramManager)


@pytest.fixture(autouse=True)
def _no_real_http_post(monkeypatch):
    """텔레그램 발송의 단일 HTTP 관문을 막는다. 연결 실패와 같은 OSError라 send는 False를
    돌려주고(자격증명 없는 CI와 동일), 알림은 예외를 올리지 않는다. notify 자체 테스트는
    `_post`를 스스로 덮으므로 영향이 없다."""
    def _blocked(*a, **k):
        raise OSError('테스트에서 실제 HTTP 발송 차단')
    monkeypatch.setattr('src.core.notify._post', _blocked)


@pytest.fixture(autouse=True)
def _reset_holding_alert_flag(monkeypatch):
    """보유 이력 공급 실패 알림의 '프로세스당 한 번' 플래그도 프로세스 상태다 — 앞 테스트가
    켜 두면 뒤 테스트의 알림이 억제된다."""
    monkeypatch.setattr('src.trade.holding_history._alert_attempted', False)


@pytest.fixture(autouse=True)
def _no_real_kis_provider(monkeypatch):
    """보유 이력 공급자 생성 지점에서 실제 KISDataProvider(인증·토큰 호출)를 막는다.

    엔진 경로 테스트가 보유 종목을 가진 fake 심을 돌리면 make_kis_provider가
    실제 공급자를 만들어 get_access_token까지 간다. 개별 테스트가 덮어쓸 수 있다.
    """
    class _NullProvider:
        def get_daily_history(self, code, days=25):
            return []

    monkeypatch.setattr('src.trade.holding_history.make_kis_provider',
                        lambda: _NullProvider())


class _NetBlocked(Exception):
    """차단 사유를 알아볼 수 있게 전용 예외로 올린다.

    ⚠ **한계: 이 예외는 `src/core/net.py`의 `request()`에 먹힌다.** 그 함수에는
    `except Exception`이 있어서 조회 실패를 흡수하고 `None`을 돌려준다. 그래서
    `net.get`을 쓰는 테스트는 차단을 **"평범한 조회 실패"로** 보고 폴백 경로를
    탄다 — 네트워크가 안 나가는 것(결정성)은 보장되지만, "실제 경로를 검사한다고
    믿는데 폴백만 도는" 상태는 막지 못한다. `sim11_universe`가 바로 그 구조다.

    **`BaseException`으로 파생시키면 그 구멍이 막힌다. 그런데 재 봤더니
    기존 테스트 35건이 깨진다** — 그 테스트들은 `net`이 조용히 실패를 돌려주는
    것을 전제로 성능저하 경로를 검사한다(2026-12-04 실측). 35건을 한꺼번에
    바꾸는 것이 더 위험해서 Exception 쪽을 골랐다.

    남은 공백은 `CONTEXT.md` 「다음에 볼 곳」에 항목으로 올렸다 — 조용히 두지
    않는다. 이 한계는 행동 테스트(`tests/test_network_blocked_in_tests.py`)가
    `net.get`을 실제로 불러 보고서야 드러났다. fixture가 있다는 선언만
    검사했으면 못 봤다.
    """

@pytest.fixture(autouse=True)
def _no_real_http_get(request, monkeypatch):
    """테스트에서 **나가는 모든 HTTP**를 막는다.

    2026-12-04까지 이 레포의 차단은 반쪽이었다 — 위 `_no_real_http_post`는
    텔레그램 관문(`src.core.notify._post`) 하나만 막고, **조회(GET)는 열려
    있었다.** 그래서 테스트가 실제 네이버를 부를 수 있었고, 실제로
    `test_eod_sim11.py`의 한 테스트가 `sim11_universe`(네이버 실조회)를 안 패치해
    **시각에 따라 깨졌다**(개장 직전 창에 네이버가 `volume`·`amount`를 None으로
    비운다). 테스트가 외부 상태에 걸리면 "내 변경이 깨뜨렸나"를 매번 다시
    조사하게 된다.

    막는 자리가 `requests.sessions.Session.request`인 이유: 이 레포는
    `requests.get`을 직접 쓰는 곳이 46군데이고 `src/core/net.get`도 그 위에
    있다. 둘 다 결국 이 메서드를 지나므로 **여기 하나만 막으면 전부 걸린다.**
    `requests.get`만 패치하면 `Session`을 직접 만든 경로가 빠져나간다.

    도입 전에 **세어 봤다** — 이 fixture를 켠 채 전체를 돌려 2910건이 그대로
    통과했다. 즉 지금 스위트에 실시간 네트워크 의존은 0건이고, 전면 차단이
    기존 테스트를 깨뜨리지 않는다. ("어떤 테스트가 의존하는지 모르니 위험하다"는
    걱정을 측정으로 지웠다.)

    빠져나갈 문: `@pytest.mark.allow_net`. 명시적으로 붙인 테스트만 통과한다 —
    외부에 나가는 테스트는 **눈에 보여야** 하고, 기본은 막는 쪽이다.
    """
    if request.node.get_closest_marker('allow_net'):
        return

    import requests.sessions

    def _blocked(self, method, url, *a, **kw):
        raise _NetBlocked(
            f'테스트에서 외부 HTTP 차단: {method} {url}\n'
            '테스트가 실제 네트워크에 걸리면 외부 상태에 따라 깨진다. '
            '호출하는 함수를 monkeypatch할 것 — 폴백이 아니라 **실제로 부르는 '
            '함수**를 패치해야 한다(`sim11_universe` vs 그 폴백 '
            '`codes_and_names_from_ohlcv`가 그 차이였다).\n'
            '정말 나가야 하는 테스트면 `@pytest.mark.allow_net`을 붙일 것.'
        )

    monkeypatch.setattr(requests.sessions.Session, 'request', _blocked)
