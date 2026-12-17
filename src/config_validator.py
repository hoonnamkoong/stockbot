"""
[Grand Protocol] Config Validator
==================================
환경 변수 누락 방어 모듈입니다.
- 시크릿 값 자체(토큰, 키)는 절대 로그에 출력하지 않습니다.
- 변수명(키 이름)과 누락 여부만 출력합니다.
"""
import os
import re


# ─── 마스킹 유틸리티 ─────────────────────────────────────────────────────────

def mask_sensitive(text: str) -> str:
    """
    40자 이상의 영숫자 연속 문자열(토큰/API 키)을 자동 마스킹합니다.
    앞 4자만 표시하고 나머지는 '***'으로 치환합니다.
    """
    return re.sub(
        r'([A-Za-z0-9_\-]{40,})',
        lambda m: m.group(0)[:4] + '***',
        text
    )


# `CANO=`는 KIS 계좌조회 계열의 쿼리스트링 파라미터다. 환경변수와 무관하게
# **패턴만으로** 막는 게 핵심이다 — 러너 설정에 기대면 설정이 다른 곳에서 조용히
# 안 막힌다.
_CANO_PARAM = re.compile(r'(CANO=)\d+', re.IGNORECASE)


def mask_account(text: str) -> str:
    """계좌번호를 가린다. 진단에 필요한 나머지는 그대로 둔다.

    2026-12-17 09:10: KIS 연결이 끊기며 나온 예외 문자열이 요청 URL을 통째로
    싣는 바람에 **공개 레포의 Actions 로그와 텔레그램에 계좌번호가 남았다.**

    `KIS_ACCOUNT_NO`는 GitHub 시크릿인데도 샜다. GitHub은 **시크릿과 정확히
    일치하는 문자열만** 가리는데, 시크릿은 10자리 전체(CANO 8자리 + 상품코드
    2자리)이고 URL에 실리는 건 앞 8자리뿐이라 마스크를 통과했다. 부분 문자열은
    안 가려진다 — 그래서 코드 쪽에도 층이 하나 필요하다.

    두 갈래로 막는다.
      1. `CANO=<숫자>` 패턴 — 설정을 못 읽어도 막힌다.
      2. 설정된 계좌번호의 **전체값과 앞 8자리** — URL 밖(예외 메시지 본문 등)
         경로용. 8자리 미만은 대상에서 뺀다. 무관한 짧은 숫자열까지 지우면
         로그가 못 읽을 것이 되고, 그건 가리려던 목적을 넘어선다.

    `mask_sensitive`(40자 이상 토큰)와 역할이 다르다. 계좌번호는 8~10자리라
    그 정규식에 걸리지 않는다 — 그래서 오늘까지 안 걸렸다.
    """
    if not text:
        return text
    out = _CANO_PARAM.sub(r'\1***', str(text))
    acc = os.environ.get('KIS_ACCOUNT_NO', '').strip().replace('-', '').replace(' ', '')
    if len(acc) >= 8:
        # 전체값을 먼저 — 앞 8자리를 먼저 치환하면 10자리가 `***01`로 남는다.
        out = out.replace(acc, '***').replace(acc[:8], '***')
    return out


# ─── 필수 환경 변수 정의 ──────────────────────────────────────────────────────

# scraper.py 실행에 필요한 시크릿
SCRAPER_REQUIRED = {
    'TELEGRAM_BOT_TOKEN': '텔레그램 봇 토큰',
    'TELEGRAM_CHAT_ID':   '텔레그램 채팅 ID',
    'GOOGLE_API_KEY':     'Google Gemini API 키 (GEMINI_KEY 대체)',
}

# trade_executor.py / KIS API 에 필요한 시크릿
TRADE_REQUIRED = {
    'DASHBOARD_URL': 'Vercel API Base URL (프록시 용)',
    'WEBHOOK_SECRET': 'Vercel API 매매 웹훅 통신용 시크릿',
}


# ─── 검증 함수 ───────────────────────────────────────────────────────────────

def validate(required_keys: dict, context: str = "") -> tuple:
    """
    필수 환경 변수 목록을 검증합니다.

    Args:
        required_keys (dict): { 'ENV_VAR_NAME': '설명' } 형태의 딕셔너리
        context (str): 로그 출력 시 어떤 모듈에서 검증하는지 표시

    Returns:
        (is_ok: bool, missing_descriptions: list[str])
        - is_ok: 모든 키가 존재하면 True
        - missing_descriptions: 누락된 키의 설명(이름 포함) 리스트
          [중요] 키의 실제 값(토큰 문자열)은 절대 포함되지 않습니다.
    """
    missing = []
    label = f"[ConfigValidator:{context}]" if context else "[ConfigValidator]"

    for key, desc in required_keys.items():
        val = os.environ.get(key, '').strip()
        if not val:
            missing.append(f"누락: {desc} (변수명={key})")
            print(f"{label} ⚠️  환경 변수 누락 — {desc} (변수명={key})")
            continue

        # ─── 값 유효성 검증 (Validation) ───
        is_val_ok = True
        error_detail = ""

        # 1. 텔레그램 토큰 (최소 40자 이상 예상)
        if key == 'TELEGRAM_BOT_TOKEN' and len(val) < 40:
            is_val_ok = False
            error_detail = f"토큰 길이가 너무 짧음 (현재 {len(val)}자)"

        # 2. 계좌번호 (숫자 10자리)
        elif key == 'KIS_ACCOUNT_NO':
            clean_acc = val.replace('-', '')
            if not clean_acc.isdigit():
                is_val_ok = False
                error_detail = "계좌번호에 숫자가 아닌 문자가 포함됨"
            elif len(clean_acc) < 10:
                is_val_ok = False
                error_detail = f"계좌번호 길이가 너무 짧음 (현재 {len(clean_acc)}자, 10자 필요)"

        # 3. API 키 (Gemini/Google)
        elif key in ['GOOGLE_API_KEY', 'GEMINI_KEY'] and len(val) < 30:
            is_val_ok = False
            error_detail = "API 키 형식이 올바르지 않음 (너무 짧음)"

        if not is_val_ok:
            missing.append(f"유효성 실패: {desc} ({error_detail})")
            print(f"{label} ❌ {desc} 유효성 검증 실패: {error_detail}")
        else:
            # 값이 있고 유효함 (실제 값은 마스킹하여 표시)
            print(f"{label} ✅ {desc} (변수명={key}, 길이={len(val)}자)")

    is_ok = len(missing) == 0
    if is_ok:
        print(f"{label} 모든 환경 변수 검증 통과.")
    else:
        print(f"{label} ❌ {len(missing)}개 항목 오류(누락 또는 유효성 실패).")

    return is_ok, missing


def validate_scraper() -> tuple:
    """스크래퍼 필수 환경 변수를 검증합니다."""
    # GOOGLE_API_KEY / GEMINI_KEY 둘 중 하나만 있어도 OK
    effective = dict(SCRAPER_REQUIRED)
    if os.environ.get('GEMINI_KEY', '').strip():
        # GEMINI_KEY가 있으면 GOOGLE_API_KEY 검증을 건너뜀
        effective.pop('GOOGLE_API_KEY', None)
    return validate(effective, context="Scraper")


def validate_trade() -> tuple:
    """KIS 트레이딩 필수 환경 변수를 검증합니다."""
    return validate(TRADE_REQUIRED, context="Trade")
