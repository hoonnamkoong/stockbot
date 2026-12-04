# -*- coding: utf-8 -*-
"""차단 계측이 **실제로 실패를 만드는지** 확인하기 위한 미끼 파일.

이름이 `test_*.py`도 `*_test.py`도 아니라 보통 수집에 걸리지 않는다. 일부러
`tests/test_network_blocked_in_tests.py`가 서브프로세스로 **직접 경로를 줘서**
돌린다(pytest는 인자로 받은 파일은 패턴과 무관하게 수집한다).

여기 있는 테스트는 **실패해야 정상이다.** 표식(`expects_blocked_net`) 없이
차단되는 호출을 내므로, `tests/conftest.py`의 계측이 teardown에서 이 테스트를
실패시킨다. 실패하지 않으면 계측이 죽은 것이다.

가드가 자기 입을 열어 "나 돌고 있다"고 말하게 하는 방법이 이것뿐이다 —
fixture가 존재한다는 선언만 검사하면 내용이 비어도 통과한다.
"""
from src.core import net


def test_차단이_먹혀도_보고된다():
    """`net.get`은 차단을 흡수해 `None`을 준다(평범한 조회 실패로 보인다).

    즉 이 함수 본문은 **통과한다** — 폴백을 타고 조용히 끝난다. 그게 바로 막으려는
    상태다. 실패는 teardown의 계측에서 나와야 한다.
    """
    res = net.get('https://example.invalid', policy=net.FAST, target='probe')
    assert res is None
