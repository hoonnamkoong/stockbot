import requests
import json
import os
import sys
import time
import traceback
from src.config_validator import mask_account
from src.trade.auth import get_access_token, load_env

# [Rule 4.3] KIS API를 통한 계좌 잔고 및 보유 종목 조회를 담당하는 모듈입니다.
# 실전 및 모의 투자 계좌를 지원하며, 에러 7(조회이후 자료변경) 발생 시의 자동 재시도 로직을 포함합니다.

def _opt_int(v):
    """값이 없으면 None. '측정 못 했다'를 0으로 적지 않는다."""
    if v in (None, ''):
        return None
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _parse_holding(item: dict) -> dict:
    """KIS inquire-balance output1 한 행을 내부 holdings 형식으로 변환."""
    return {
        "code": item.get('pdno'),
        "name": item.get('prdt_name'),
        "qty": int(item.get('hldg_qty', 0)),
        "avg_price": float(item.get('pchs_avg_pric', 0)),   # 매입 평균가
        "current_price": float(item.get('prpr', 0)),        # 현재가
        "profit_rate": float(item.get('evlu_pfls_rt', 0)),  # 수익률
        "pl_amount": int(float(item.get('evlu_pfls_amt', 0) or 0)),  # 평가손익(원)
    }

def get_balance():
    """
    현재 계좌의 잔고 현황과 보유 종목 리스트를 반환합니다.
    [Why] 실시간 매매 알고리즘이 현재 보유량과 매수 여력을 정확히 파악하기 위해 필수적인 함수입니다.
    """
    access_token = get_access_token()
    if not access_token:
        # [Rule 4.2] 인증 실패 시 명확한 오류 로그 남김 및 상위 전달
        return {"error": "KIS API 토큰 발급 실패", "holdings": []}

    load_env()
    # 환경 변수에서 계좌 정보 및 키 정보 로드
    app_key = os.environ.get("KIS_APP_KEY", "").strip().replace("\n", "")
    app_secret = os.environ.get("KIS_APP_SECRET", "").strip().replace("\n", "")
    account_no_full = os.environ.get("KIS_ACCOUNT_NO", "").strip().replace("\n", "")
    is_virtual = os.environ.get("KIS_IS_VIRTUAL", "false").lower() == "true"
    
    # 실전/모의 엔드포인트 구분
    default_url = "https://openapi.koreainvestment.com:9443" if not is_virtual else "https://openapivts.koreainvestment.com:29443"
    base_url = os.environ.get("KIS_BASE_URL", default_url)
    
    if not account_no_full:
        return {"error": "계좌 번호가 설정되지 않았습니다.", "holdings": []}

    # 계좌번호 분석 (8자리 계좌번호 + 2자리 상품코드)
    clean_acc = account_no_full.replace('-', '').replace(' ', '')
    if len(clean_acc) < 10:
        # 값을 되돌려주지 않는다 — 이 문자열은 텔레그램으로도 나가고, 거기엔
        # GitHub의 시크릿 마스킹이 없다. 길이만으로 "무엇이 잘못됐나"는 충분하다.
        return {"error": f"유효하지 않은 계좌번호 형식: {len(clean_acc)}자리", "holdings": []}
        
    cano = clean_acc[:8]
    acnt_prdt_cd = clean_acc[8:10]

    # 실전: TTTC8434R, 모의: VTTC8434R (주식 잔고 조회용 TR ID)
    tr_id = "VTTC8434R" if is_virtual else "TTTC8434R"
    url = f"{base_url}/uapi/domestic-stock/v1/trading/inquire-balance"

    headers = {
        "content-type": "application/json; charset=utf-8",
        "authorization": f"Bearer {access_token}",
        "appkey": app_key,
        "appsecret": app_secret,
        "tr_id": tr_id,
        "custtype": "P",
    }
    
    # KIS API 필수 파라미터 (주식 잔고 조회용)
    params = {
        "CANO": cano,
        "ACNT_PRDT_CD": acnt_prdt_cd,
        "AFHR_FLG": "N", # 시간외 단일가 구분
        "OCCN_TX_FOR_YN": "N", # 외국인 거래 여부
        "PRDT_TYPE_CD": "01", # 종목 구분 (01: 주식)
        "INQR_DVSN": "01", # Changed from '02' to '01' (Account-based)
        "UNPR_DVSN": "01", # 단가 구분 (01: 평균단가)
        "FUND_STTL_ICLD_YN": "N", # 펀드 결제 포함 여부
        "FNCG_AMT_AUTO_RDPT_YN": "N", # 융자 금액 자동 상환 여부
        "PRCS_DVSN": "01", # Changed from '00' to '01' (Standard for '01' INQR_DVSN)
        "CTX_AREA_FK100": "",
        "CTX_AREA_NK100": "",
    }

    # [Rule 4.4] 문제 발생 시 능동적 해결: 에러 7(조회이후 자료변경) 대응 재시도 로직
    max_retries = 3
    for i in range(max_retries):
        try:
            # 텔레그램 알림 성능을 위해 타임아웃 5초 설정
            res = requests.get(url, headers=headers, params=params, timeout=5)
            if res.status_code != 200:
                if i < max_retries - 1:
                    time.sleep(1 + i)
                    continue
                return {"error": f"HTTP {res.status_code}: {res.text}", "holdings": []}
                
            data = res.json()
            rt_cd = data.get('rt_cd')
            
            # [What] KIS 서버 데이터 갱신 중 호출 시 발생하는 '에러 7' 대응
            if rt_cd == '7' and i < max_retries - 1:
                delay = 1.5 + (i * 1.5)
                print(f"[Balance] ⚠️ '자료변경(7)' 에러 발생. 파라미터 초기화 후 {i+1}차 재시도 중 ({delay}초 대기)...")
                # [Standard] 에러 7 발생 시 연속조회 키를 초기화하고 처음부터 다시 요청해야 함
                params["CTX_AREA_FK100"] = ""
                params["CTX_AREA_NK100"] = ""
                time.sleep(delay)
                continue

            if rt_cd != '0':
                return {"error": f"KIS API 오류: {data.get('msg1')} ({data.get('msg_cd')})", "holdings": []}

            output1 = data.get('output1', []) # 종목 리스트
            output2 = data.get('output2', [{}])[0] # 계좌 요약 (예수금 등)
            
            holdings = []
            for item in output1:
                # 보유 수량이 있는 종목만 필터링
                if int(item.get('hldg_qty', 0)) > 0:
                    holdings.append(_parse_holding(item))
            
            return {
                "deposit": int(output2.get('dnca_tot_amt', 0)), # 예수금(D+0)
                # D+1/D+2 예수금. 매도대금은 D+2에 편입되므로, 매일 파는 단타
                # 심에서는 판 돈이 이틀간 dnca_tot_amt에 안 잡힌다 — 프로그램
                # 매매 예산 클램프가 그만큼 계속 깎인다(2026-08-13: 설정 200만이
                # 123만으로 클램프됐다). 대시보드(src/lib/kis-api.ts)는 이미
                # prvs_rcdl_excc_amt를 읽고 있어 같은 계좌를 둘이 다르게 봤다.
                # 지금은 **드러내기만** 한다 — 클램프 상한을 올리는 건 "없는 돈으로
                # 주문한다"는 방향의 실패라, 실계좌 raw로 관계를 확인한 뒤에 한다.
                # 없으면 None이다. 0으로 채우면 '이 응답에 필드가 없다'와
                # '예수금이 0이다'가 합쳐지는데, 이 값들의 용도가 "예산 상한을
                # 올려도 되나"를 사람이 판단하는 것이라 그 혼동이 곧 오판이 된다.
                "deposit_d1": _opt_int(output2.get('nxdy_excc_amt')),
                "deposit_d2": _opt_int(output2.get('prvs_rcdl_excc_amt')),
                "total_asset": int(output2.get('tot_evlu_amt', 0)), # 총 평가 자산
                "total_profit": int(output2.get('evlu_pfls_smtl_amt', 0)), # 총 평가 손익
                "holdings": holdings,
                "raw": data
            }
        except Exception as e:
            # 예외 발생 시 재시도 시도
            if i < max_retries - 1:
                time.sleep(1)
                continue
            # Rule 4.2: 예외 트래킹을 위한 상세 정보 제공
            # 예외 문자열은 요청 URL을 통째로 싣는다 — 그 URL에 CANO(계좌번호
            # 앞 8자리)가 들어 있다. 2026-12-17 09:10에 이 줄이 공개 레포의
            # Actions 로그와 텔레그램에 계좌번호를 남겼다. 시크릿 마스킹은
            # 10자리 전체만 가려서 8자리를 통과시킨다(mask_account 주석 참고).
            return {"error": f"밸런스 조회 예외: {mask_account(str(e))}", "holdings": []}

if __name__ == "__main__":
    # 독립 실행 시 결과 확인
    result = get_balance()
    if "error" in result:
        print(f"❌ 오류: {result['error']}")
    else:
        print(f"=== [KIS] 실시간 계좌 요약 ===")
        print(f"총자산: {result['total_asset']:,}원")
        print(f"예수금: {result['deposit']:,}원")
        print(f"보유종목수: {len(result['holdings'])}개")
        for h in result['holdings']:
            print(f"- {h['name']} ({h['code']}): {h['qty']}주 | 수익: {h['profit_rate']}%")
