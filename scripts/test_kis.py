import os
import json
import requests
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from src.config_validator import mask_sensitive  # noqa: E402

# ─── 로그 가림 ───────────────────────────────────────────────────────────────
# public 레포다. 이 스크립트는 수동 진단용이지만, 출력이 붙여지거나 CI로 옮겨지는
# 순간 appkey/appsecret/access_token이 영구히 남는다(2026-09-10 .env.production
# 6개월 노출 사고).
#
# **길이 기준으로만 가리지 않는다.** `mask_sensitive`는 40자 이상 연속 영숫자를
# 가리는데, 그보다 짧은 자격증명은 그대로 통과한다. 그래서 자유 텍스트(응답
# 본문)는 `mask_sensitive`로, **키 이름을 아는 dict는 이름으로** 가린다 —
# 이름 기준은 길이에 의존하지 않는다.
SECRET_HEADER_KEYS = {'appkey', 'appsecret', 'authorization', 'secret', 'access_token'}


def redact_dict(d: dict) -> dict:
    """시크릿으로 알려진 키의 값을 앞 4자만 남기고 가린다."""
    out = {}
    for k, v in d.items():
        if k.lower() in SECRET_HEADER_KEYS and isinstance(v, str):
            out[k] = (v[:4] + '***') if v else '(빈값)'
        else:
            out[k] = v
    return out

# [Debug] Manual .env loader (to avoid dependency on python-dotenv)
def load_env_manual(filepath):
    if not os.path.exists(filepath):
        return False
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip().strip("'").strip('"')
    return True

# try root .env first, then trade/.env
if not load_env_manual(".env"):
    if load_env_manual("trade/.env"):
        print("✅ .env loaded manually from trade/.env")
    else:
        print("⚠️ No .env file found in root or trade/ folder")
else:
    print("✅ .env loaded manually from root")

def test_kis_api():
    # 1. Prepare Credentials (strip for safety)
    base_url = os.environ.get("KIS_BASE_URL", "https://openapi.koreainvestment.com:9443").strip()
    app_key = os.environ.get("KIS_APP_KEY", "").strip()
    app_secret = os.environ.get("KIS_APP_SECRET", "").strip()
    account_no = os.environ.get("KIS_ACCOUNT_NO", "").strip()

    print("\n" + "="*50)
    print("🚀 [KIS Connection Test] Initializing...")
    print(f"📊 Target Base URL: {base_url}")
    print(f"📊 App Key (First 5): {app_key[:5]}...")
    print(f"📊 Account No: {account_no}")
    print("="*50)

    if not app_key or not app_secret:
        print("❌ [Critical] KIS_APP_KEY or KIS_APP_SECRET is empty. Check your .env file.")
        sys.exit(1)

    # 🟢 STEP 1: OAuth2 Token Issue
    token_url = f"{base_url}/oauth2/tokenP"
    token_headers = {"Content-Type": "application/json"}
    token_payload = {
        "grant_type": "client_credentials",
        "appkey": app_key,
        "appsecret": app_secret
    }

    print(f"\n[Step 1] Requesting Token...")
    print(f"👉 URL: {token_url}")
    print(f"👉 Headers: {json.dumps(token_headers, indent=2)}")
    
    try:
        res = requests.post(token_url, headers=token_headers, data=json.dumps(token_payload), timeout=10)
        print(f"📥 Response Status: {res.status_code}")
        
        # 원본 출력이지만 **40자 이상 토큰류는 가린다.** 이 응답에는
        # access_token이 전문으로 들어 있다 — public 레포에서 그대로 찍으면
        # 출력을 붙이는 순간 유출이다.
        print("-" * 30 + " [BODY] " + "-" * 30)
        print(mask_sensitive(res.text))
        print("-" * 68)

        if res.status_code != 200:
            print("❌ Token request failed. Stopping test.")
            return

        try:
            token_data = res.json()
            access_token = token_data.get("access_token")
            if not access_token:
                print("❌ 'access_token' not found in JSON response.")
                return
            print("✅ Token successfully issued.")
        except Exception:
            print("❌ Response body is not valid JSON.")
            return

    except Exception as e:
        print(f"❌ Exception during Token request: {e}")
        return

    # 🟢 STEP 2: Inquire Balance (minimal minimal headers)
    balance_url = f"{base_url}/uapi/domestic-stock/v1/trading/inquire-balance"
    
    # 3/24 버전 하드코딩식 계좌 처리
    clean_acc = account_no.replace("-", "")
    cano = clean_acc[:8]
    acnt_prdt_cd = "01"

    balance_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Bearer {access_token}",
        "appkey": app_key,
        "appsecret": app_secret,
        "tr_id": "TTTC8434R" if "vts" not in base_url.lower() else "VTTC8434R",
        "custtype": "P"
    }

    params = {
        "CANO": cano,
        "ACNT_PRDT_CD": acnt_prdt_cd,
        "AFHR_FLPR_YN": "N",
        "OFL_YN": "",
        "INQR_DVSN": "02",
        "UNPR_DVSN": "01",
        "FUND_STTL_ICLD_YN": "N",
        "FNCG_AMT_AUTO_RDPT_YN": "N",
        "PRCS_DVSN": "00",
        "CTX_AREA_FK100": "",
        "CTX_AREA_NK100": ""
    }

    print(f"\n[Step 2] Fetching Balance...")
    print(f"👉 URL: {balance_url}")
    # Authorization만 자르던 것을 **전 키 이름 기준**으로 바꿨다 —
    # appkey·appsecret이 전문으로 찍히고 있었다(2026-12-04).
    print(f"Headers (redacted): {json.dumps(redact_dict(balance_headers), ensure_ascii=False)}")
    print(f"👉 Params: {json.dumps(params, indent=2)}")

    try:
        res = requests.get(balance_url, headers=balance_headers, params=params, timeout=10)
        print(f"📥 Response Status: {res.status_code}")
        
        print("-" * 30 + " [BODY] " + "-" * 30)
        print(res.text)
        print("-" * 68)

        if res.status_code == 200:
            print("✅ Balance API successfully reachable.")
        else:
            print("❌ Balance API returned error state.")

    except Exception as e:
        print(f"❌ Exception during Balance request: {e}")

if __name__ == "__main__":
    test_kis_api()
