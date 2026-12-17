# -*- coding: utf-8 -*-
"""계좌번호가 로그·알림으로 새지 않게 막는다.

2026-12-17 09:10, KIS 연결이 끊기면서 나온 예외 문자열이 요청 URL을 통째로 싣고
**공개 레포의 Actions 로그와 텔레그램에 계좌번호를 그대로 남겼다.**

`KIS_ACCOUNT_NO`는 GitHub 시크릿이다. 그런데도 샌 이유가 핵심이다 — GitHub은
**시크릿과 정확히 일치하는 문자열만** 가린다. 시크릿은 10자리 전체(CANO 8자리 +
상품코드 2자리)인데 URL에 실리는 건 앞 8자리뿐이라 마스크를 그대로 통과했다.
부분 문자열은 안 가려진다.

여기서 고정하는 것:
  1. URL 쿼리스트링의 `CANO=`는 **환경변수를 못 읽어도** 패턴만으로 막힌다.
  2. 설정된 계좌번호는 전체값도, 앞 8자리(CANO)도 막힌다.
  3. 실제로 샜던 세 지점이 마스킹을 **거쳐서** 문자열을 만든다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.config_validator import mask_account  # noqa: E402

# 오늘 실제로 공개 로그에 남은 모양(계좌번호는 가짜로 바꿨다 — 픽스처에 실계좌를
# 넣으면 그 자체가 유출이다).
LEAKED = (
    "밸런스 조회 예외: HTTPSConnectionPool(host='openapi.koreainvestment.com', "
    "port=9443): Max retries exceeded with url: "
    "/uapi/domestic-stock/v1/trading/inquire-balance?CANO=12345678&ACNT_PRDT_CD=01"
    "&AFHR_FLG=N (Caused by ConnectTimeoutError('timed out'))"
)


def test_cano_in_a_url_is_masked_without_any_env():
    """환경변수에 기대면 러너 설정이 다를 때 조용히 안 막힌다."""
    os.environ.pop('KIS_ACCOUNT_NO', None)
    out = mask_account(LEAKED)
    assert '12345678' not in out
    assert 'CANO=***' in out
    # 진단에 필요한 나머지는 남아야 한다 — 가려서 원인을 못 보면 안 된다
    assert 'ConnectTimeoutError' in out
    assert 'inquire-balance' in out


def test_configured_account_is_masked_in_full_and_as_cano(monkeypatch):
    monkeypatch.setenv('KIS_ACCOUNT_NO', '1234567801')
    out = mask_account('계좌 1234567801 / 앞자리 12345678 확인')
    assert '1234567801' not in out
    assert '12345678' not in out


def test_hyphenated_account_setting_still_masks(monkeypatch):
    """설정값에 하이픈이 섞여 있어도 URL에는 하이픈 없이 실린다."""
    monkeypatch.setenv('KIS_ACCOUNT_NO', '12345678-01')
    out = mask_account(LEAKED)
    assert '12345678' not in out


def test_text_without_an_account_is_untouched():
    os.environ.pop('KIS_ACCOUNT_NO', None)
    text = '예수금 6,155,253원 / 보유원가 1,215,500'
    assert mask_account(text) == text


def test_none_and_empty_do_not_explode():
    assert mask_account('') == ''
    assert '12345678' not in mask_account(str(LEAKED))


# ── 실제로 샜던 세 지점이 마스킹을 거치는가 ──────────────────────────

def test_balance_exception_path_is_masked(monkeypatch):
    """balance.py의 예외 문자열 — 오늘 공개 로그와 텔레그램에 남은 바로 그 자리."""
    from src.trade import balance

    monkeypatch.setenv('KIS_ACCOUNT_NO', '1234567801')
    monkeypatch.setattr(balance, 'get_access_token', lambda: 'tok')

    class _Boom:
        def get(self, *a, **k):
            raise RuntimeError('url: /inquire-balance?CANO=12345678&X=1')

    monkeypatch.setattr(balance, 'requests', _Boom())
    out = balance.get_balance()
    assert '12345678' not in out['error'], out['error']


def test_malformed_account_is_not_echoed(monkeypatch):
    """형식 오류 분기는 계좌번호 **전체**를 찍었다. 공개 로그에서는 시크릿
    마스킹이 가려주지만 텔레그램은 안 가린다."""
    from src.trade import balance

    monkeypatch.setenv('KIS_ACCOUNT_NO', '123456')
    monkeypatch.setattr(balance, 'get_access_token', lambda: 'tok')
    out = balance.get_balance()
    assert '123456' not in out['error'], out['error']


def test_executions_failure_reason_is_masked(capsys, monkeypatch):
    """executions는 print로 공개 로그에 남긴다(_fail)."""
    from src.trade import executions

    executions._fail('0022794600', '20261217', '20261217',
                     repr(RuntimeError('url: /inquire-daily-ccld?CANO=12345678')))
    assert '12345678' not in capsys.readouterr().out
