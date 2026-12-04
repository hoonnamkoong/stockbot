"""테스트에서 외부 HTTP가 실제로 막히는지 **행동으로** 확인한다.

`tests/conftest.py`의 `_no_real_http_get`이 2026-12-04에 들어왔다. 그 전까지
차단은 반쪽이었다 — 텔레그램 관문(`notify._post`) 하나만 막고 **조회(GET)는 열려
있었다.** 그래서 `test_eod_sim11.py`의 한 테스트가 실제 네이버를 불러 **시각에
따라 깨졌다**(개장 직전 창에 네이버가 `volume`·`amount`를 None으로 비운다).

이 파일이 지키는 것: fixture가 **있다**는 선언이 아니라 **실제로 막는다**는 행동.
선언만 검사하면 이름만 남고 내용이 비어도 통과한다 — 이 레포가 반복해 당한
"조용히 안 도는 검사"가 그 모양이다.
"""

import pytest
import requests


def test_실제_HTTP_시도가_차단된다():
    """진짜로 호출해 본다. 막혀 있으면 AssertionError가 올라온다.

    `example.com`을 쓰는 이유: 차단이 **풀렸을 때**도 이 테스트가 외부에 부담을
    주지 않아야 한다. 막혀 있으면 연결 자체가 일어나지 않는다.
    """
    with pytest.raises(Exception) as e:
        requests.get('https://example.com', timeout=1)
    assert '외부 HTTP 차단' in str(e.value), (
        f'차단은 됐지만 메시지가 다르다 — 다른 이유로 실패한 것일 수 있다: {e.value}'
    )


def test_Session을_직접_만든_경로도_차단된다():
    """`requests.get`만 패치하면 이 경로가 빠져나간다.

    이 레포는 `naver_api`가 세션을 직접 만들어 재사용한다(`_session()`).
    그래서 차단은 `Session.request` 층에 있어야 한다.
    """
    s = requests.Session()
    with pytest.raises(Exception):
        s.get('https://example.com', timeout=1)


def test_net_get은_네트워크에_닿지_않는다():
    """`src.core.net.get`은 이 레포의 조회 관문이다.

    여기서는 **예외가 올라오지 않는다** — `net.request`의 `except Exception`이
    차단을 흡수해 `None`을 돌려준다(실패 계약). 그래서 검사하는 것은 "막혔다"가
    아니라 **"응답을 못 받았다"**다. 200을 받아 오면 차단이 샌 것이다.

    ⚠ 이 통과가 뜻하는 것을 과장하지 않는다: 네트워크는 안 나가지만, `net`을 쓰는
    테스트는 차단을 평범한 실패로 보고 **폴백 경로를 탄다.** 그 공백은
    `conftest.py`의 `_NetBlocked` docstring과 `CONTEXT.md` 항목에 적어 뒀다.
    """
    from src.core import net
    res = net.get('https://example.com', policy=net.FAST, target='test')
    assert res is None, (
        f'net.get이 응답을 받아 왔다 — 외부 차단이 샜다: {res!r}'
    )


def test_net_get이_required면_예외를_올린다():
    """`required=True` 계약에서는 차단이 `NetError`로 올라온다 — 조용하지 않다."""
    from src.core import net
    with pytest.raises(net.NetError):
        net.get('https://example.com', policy=net.FAST, target='test', required=True)


@pytest.mark.allow_net
def test_allow_net_마커가_빠져나갈_문을_연다():
    """빠져나갈 문이 **실제로 열리는지** 본다.

    문이 막혀 있으면, 정말 네트워크가 필요한 테스트를 쓸 때 사람이 차단
    fixture를 지우는 쪽으로 간다 — 그게 더 나쁘다. 그래서 문은 열려 있어야 하고,
    열려 있다는 것도 검사해야 한다.

    여기서 실제로 나가지는 않는다 — 패치가 **안 걸렸다는 것**만 확인한다.
    (마커가 동작하는지는 `Session.request`가 원래 함수인지로 충분히 드러난다.)
    """
    assert requests.sessions.Session.request.__qualname__ == 'Session.request', (
        '`allow_net` 마커를 붙였는데도 `Session.request`가 패치돼 있다 — '
        '빠져나갈 문이 닫혔다'
    )


def test_마커가_pytest_ini에_등록돼_있다():
    """등록 안 하면 `--strict-markers`에서 오타가 조용히 통과한다.

    마커 이름을 잘못 쓰면 "차단을 풀었다고 생각했는데 안 풀린" 상태가 되고,
    그건 디버깅하기 나쁜 쪽의 실패다.
    """
    import os
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    with open(os.path.join(root, 'pytest.ini'), encoding='utf-8') as f:
        assert 'allow_net:' in f.read(), 'pytest.ini에 allow_net 마커가 등록돼 있지 않다'
