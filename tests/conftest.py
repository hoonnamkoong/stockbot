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
    """보유 이력 공급 집계도 프로세스 상태다 — 앞 테스트가 남긴 실패 종목이나 '판정했다'
    플래그가 뒤 테스트의 알림을 억제하거나 없는 실패를 만들어 낸다.

    `_supply_failed`는 리스트라 **새 리스트로 갈아끼운다** — clear()로 비우면
    monkeypatch가 테스트 끝에 되돌려 줄 원본이 이미 망가진 뒤다."""
    monkeypatch.setattr('src.trade.holding_history._supply_fetched', 0)
    monkeypatch.setattr('src.trade.holding_history._supply_failed', [])
    monkeypatch.setattr('src.trade.holding_history._finalized', False)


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

    평범한 `Exception`이다. 올라가는 길에 **먹힌다** — `src/core/net.py`의
    `request()`와 `KISDataProvider._init_auth`가 각자 `except Exception`으로
    조회 실패를 흡수한다(2026-12-04 실측: 흡수 지점이 하나가 아니었다).

    `BaseException`으로 파생시켜 그 구멍을 막아 봤고 **기각했다.** pytest의
    출력 캡처가 같이 깨진다 — `ValueError: I/O operation on closed file`이 뜨고
    실패 보고 자체를 못 만든다. 정리 코드는 `except Exception`을 잡는 것이
    정상이고, 그 위를 뚫는 예외는 테스트 러너를 망가뜨린다.

    그래서 제어흐름이 아니라 **계측**으로 막는다 — 아래 `_no_real_http_get`이
    차단된 호출을 세고, 테스트가 끝날 때 하나라도 있으면 그 테스트를 실패시킨다.
    먹히든 안 먹히든 **차단이 일어났다는 사실 자체가 보고된다.**
    """


# 이번 테스트에서 차단된 호출들. teardown에서 읽고 비운다.
_BLOCKED_CALLS: list[str] = []


@pytest.fixture(autouse=True)
def _no_real_kis_auth(request, monkeypatch):
    """`KISDataProvider()` 생성자가 실제 토큰을 받아오려는 것을 막는다.

    생성자는 `_init_auth()`를 부르고 그 안이 `get_access_token()`(실 HTTP)이다.
    실패하면 자체 `except Exception`이 먹고 print만 한다 — 그래서 토큰 없는
    공급자가 조용히 만들어졌다. 디스크 캐시·랭크 캐시 테스트 33건이 전부 이
    경로를 타고 있었다(검사 대상은 `_get`을 패치해 둬서 결과는 맞았다).

    가짜 토큰을 넣어 **차단이 아예 일어나지 않게** 한다. 실제 토큰 경로를
    검사하려는 테스트는 `@pytest.mark.allow_net`을 붙이거나 직접 덮어쓴다.
    """
    if request.node.get_closest_marker('allow_net'):
        return

    # 패치 지점은 **소비자**(`_init_auth`)다. `src.trade.auth.get_access_token`을
    # 직접 덮으면 그 함수 자체를 검사하는 `test_auth_delegates_token_issue.py`가
    # 제 가짜를 보게 된다 — 가드가 검사 대상을 가리는 꼴이다.
    def _fake_init_auth(self):
        self._token = 'TEST-TOKEN-NOT-REAL'
        self._base_url = 'https://test.invalid'
        self._app_key = os.environ.get('KIS_APP_KEY', '').strip()
        self._app_secret = os.environ.get('KIS_APP_SECRET', '').strip()

    monkeypatch.setattr(
        'src.trade.kis_data_provider.KISDataProvider._init_auth',
        _fake_init_auth, raising=False)


@pytest.fixture(autouse=True)
def _no_real_http_get(request, monkeypatch):
    """테스트에서 **나가는 모든 HTTP**를 막고, 막힌 사실을 테스트 실패로 올린다.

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

    **막는 것만으로는 부족하다.** 올린 예외가 중간에서 먹히면(위 `_NetBlocked`
    독스트링) 테스트는 폴백을 타고 초록으로 끝난다 — 네트워크가 안 나간 것은
    보장되지만 "실제 경로를 검사한다고 믿는데 폴백만 도는" 상태가 남는다.
    그래서 차단을 **세고, 하나라도 있으면 teardown에서 실패시킨다.** 흡수
    지점을 전부 찾아 고치는 것(불가능에 가깝다)이 아니라 흡수돼도 보고되게
    하는 쪽을 골랐다.

    빠져나갈 문 둘:
      - `@pytest.mark.allow_net` — 정말 외부에 나간다(차단 자체를 안 건다).
      - `@pytest.mark.expects_blocked_net` — 차단이 일어나도 된다. 조회 실패
        경로를 일부러 검사하거나, 검사 대상과 무관한 부수 호출인 경우.
        **붙일 때 이유를 독스트링에 적을 것** — 이 표식이 흔해지면 가드가
        죽는다.
    """
    if request.node.get_closest_marker('allow_net'):
        yield
        return

    import requests.sessions

    def _blocked(self, method, url, *a, **kw):
        _BLOCKED_CALLS.append(f'{method} {url}')
        raise _NetBlocked(
            f'테스트에서 외부 HTTP 차단: {method} {url}\n'
            '테스트가 실제 네트워크에 걸리면 외부 상태에 따라 깨진다. '
            '호출하는 함수를 monkeypatch할 것 — 폴백이 아니라 **실제로 부르는 '
            '함수**를 패치해야 한다(`sim11_universe` vs 그 폴백 '
            '`codes_and_names_from_ohlcv`가 그 차이였다).\n'
            '정말 나가야 하는 테스트면 `@pytest.mark.allow_net`을 붙일 것.'
        )

    monkeypatch.setattr(requests.sessions.Session, 'request', _blocked)
    _BLOCKED_CALLS.clear()
    try:
        yield
    finally:
        blocked = list(_BLOCKED_CALLS)
        _BLOCKED_CALLS.clear()

    if blocked and not request.node.get_closest_marker('expects_blocked_net'):
        shown = '\n  '.join(dict.fromkeys(blocked))
        pytest.fail(
            f'이 테스트가 외부 HTTP를 {len(blocked)}번 시도했다(차단됨):\n'
            f'  {shown}\n'
            '차단 예외는 중간의 `except Exception`에 먹혀서 테스트는 폴백 경로를 '
            '타고 초록으로 끝났다 — 검사하려던 경로가 아니다.\n'
            '고치는 법: 실제로 부르는 함수를 monkeypatch한다. 차단이 일어나도 '
            '되는 테스트면 `@pytest.mark.expects_blocked_net`을 붙이고 이유를 '
            '독스트링에 적는다.',
            pytrace=False)
