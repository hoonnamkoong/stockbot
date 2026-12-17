"""실전 매매 준비상태 — 주문을 내지 않고 "쏠 수 있는 상태인가"만 본다.

2026-09-01 장중 실전 0건의 원인을 찾는 데 오래 걸린 이유는, **"안 살 이유가
있었다"와 "살 수 없는 상태였다"가 밖에서 똑같이 생겼기** 때문이다. 전자는
전략 문제고 후자는 사고인데 둘 다 "0건"으로만 보였다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.pipeline.readiness import (  # noqa: E402
    READINESS_ALERT_RUNS, alert_text, evaluate,
)


def test_all_green_is_ready():
    ok, msg = evaluate({
        'KIS 토큰': (True, '유효'),
        '계좌 조회': (True, '예수금 1,000,000원'),
        '실전 심 유니버스': (True, '30종목'),
    })
    assert ok is True
    assert '준비 완료' in msg


def test_any_failure_blocks():
    ok, msg = evaluate({
        'KIS 토큰': (True, '유효'),
        '계좌 조회': (False, '계좌 번호가 설정되지 않았습니다.'),
        '실전 심 유니버스': (True, '30종목'),
    })
    assert ok is False
    assert '준비 실패' in msg
    assert '계좌 번호가 설정되지 않았습니다.' in msg
    # 통과한 항목도 함께 보여야 어디까지 살아 있는지 안다
    assert '✅ KIS 토큰' in msg


def test_unknown_counts_as_failure():
    """확인하지 못한 것을 통과로 치면 이 점검이 '항상 초록'이 되어 없느니만 못하다."""
    ok, msg = evaluate({
        'KIS 토큰': (True, '유효'),
        '실전 심 유니버스': (None, '조회 실패(유니버스를 못 받았다)'),
    })
    assert ok is False
    assert '❓ 실전 심 유니버스' in msg


def test_empty_universe_is_not_ready():
    """유니버스가 0종목이면 살 수 없는 상태다 — '조건 미달'이 아니다."""
    ok, _ = evaluate({'실전 심 유니버스': (False, '0종목')})
    assert ok is False


def test_message_names_what_a_zero_day_would_mean():
    """이 점검의 값어치는 그날 0건을 해석해주는 데 있다. 문구가 그걸 말해야 한다."""
    _, msg = evaluate({'계좌 조회': (False, 'X')})
    assert '전략이 아니라 배선' in msg


def test_exception_detail_is_html_escaped():
    """예외 문자열의 꺾쇠가 텔레그램 HTML 파서를 깬다.

    2026-12-17 09:11 실측: 연결 실패 메시지에 들어 있던
    `<HTTPSConnection(host=...)>`가 그대로 실려 발송이 HTTP 400으로 실패했고,
    서식을 뺀 재시도가 대신 나가 사람이 `<b>` 태그를 눈으로 봤다. 알림이
    도착하긴 했으니 조용한 실패는 아니지만, **서식이 깨지는 것은 장애 알림이
    가장 읽히기 어려워지는 순간**이다.
    """
    _, msg = evaluate({
        '계좌 조회': (False, "밸런스 조회 예외: (Caused by ConnectTimeoutError("
                          "<HTTPSConnection(host='openapi.koreainvestment.com', "
                          "port=9443) at 0x74>, 'timed out'))"),
    })
    # 상세의 꺾쇠는 실체참조로 바뀐다
    assert '<HTTPSConnection' not in msg
    assert '&lt;HTTPSConnection' in msg
    # 우리가 쓴 머리글의 태그는 살아 있어야 한다 — 통째로 이스케이프하면
    # 모든 알림의 서식이 깨진다
    assert '<b>실전 매매 준비 실패</b>' in msg


def test_escaping_does_not_double_encode_ampersand():
    """`&`를 먼저 바꾸지 않으면 `&lt;`가 `&amp;lt;`가 된다."""
    _, msg = evaluate({'계좌 조회': (False, 'a & b < c')})
    assert 'a &amp; b &lt; c' in msg


# ── 연속 실패 문턱 ───────────────────────────────────────────────────
#
# 2026-12-17 09:10 실측: KIS egress가 약 60초 끊겼다(09:10:53~09:11:57).
# 그 런에서 잔고가 connect timeout을 내고, 연결 차단기가 열려 뒤따르는 모든
# KIS 랭킹 호출이 빈 응답이 됐다 — 유니버스를 KIS에서 받는 심 5개가 동시에
# 0종목이 됐다. 준비상태 점검은 루프 **뒤**에 돌아 정확히 그 상태를 쟀다.
# 앞의 5런(09:00~09:08)과 뒤의 모든 런은 정상이었고, 매매도 멈추지 않았다.

def test_single_blip_does_not_wake_a_human():
    """한 사이클의 네트워크 blip은 아직 '배선 고장'이 아니다."""
    assert alert_text(False, '<b>실전 매매 준비 실패</b>\n...', streak=1) is None


def test_consecutive_failures_do_wake_a_human():
    text = alert_text(False, '<b>실전 매매 준비 실패</b>\n...', streak=READINESS_ALERT_RUNS)
    assert text is not None
    assert '준비 실패' in text
    # 사람이 '한 번 튄 것'과 '계속 안 된다'를 구분할 수 있어야 한다
    assert f'연속 {READINESS_ALERT_RUNS}런' in text


def test_ready_never_alerts_however_long_the_streak():
    """통과했는데 과거 카운터가 남아 알림이 나가면 '없는 장애'를 알리는 셈이다."""
    assert alert_text(True, '실전 매매 준비 완료 — ...', streak=9) is None
