import json
import os
import sys
import traceback
from datetime import datetime

from src import alerts
from src.trade import secret_store

# ─── 경로 설정 ───────────────────────────────────────────────────────────────
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
_TRADE_DIR = os.path.join(_REPO_ROOT, 'trade')

if _TRADE_DIR not in sys.path:
    sys.path.insert(0, _TRADE_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ─── place_order 임포트 ───────────────────────────────────────────────────────

# ─── place_order 대규모 수정 (Vercel Proxy 위임) ──────────────────────────

import requests

def place_order_via_vercel(side, code, qty, price, ord_type='market'):
    # 그림자 운전(이관 3단계): HTTP 이전에 막는다. 층2는 폰에 WEBHOOK_SECRET을
    # 주지 않는 것이지만, 그것만 믿으면 서버 인증 경로가 바뀔 때 뚫린다.
    from src.trade.shadow import is_shadow, refused, blocked_order_result
    if is_shadow():
        refused('주문', f'{side} {code} {qty}주 @{price}')
        return blocked_order_result(side, code)

    webhook_secret = os.environ.get("WEBHOOK_SECRET")
    dashboard_url = os.environ.get("DASHBOARD_URL", "https://stockbot-phi.vercel.app").rstrip("/")
    # [V8.9.9.25 Structural Fix] API 주소 교정 (trade -> trade/order)
    url = f"{dashboard_url}/api/trade/order"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {webhook_secret}"
    }
    payload = {
        "side": side,
        "code": code,
        "qty": qty,
        "price": price,
        "ordType": ord_type
    }
    if side == 'buy':
        # 미수 없이 살 수 있는 만큼으로 줄여도 된다. 실제 수량은 data.orderedQty로 온다.
        payload["allowReduce"] = True
    
    print(f"[TradeExecutor] Sending Webhook to Vercel: {url} | payload: {payload}")
    # 타임아웃 15초(Vercel Severless 특성 고려)
    res = requests.post(url, headers=headers, json=payload, timeout=15)
    
    if res.status_code != 200:
        print(f"[TradeExecutor] ❌ Vercel API Error: {res.status_code} - {res.text}")
        raise RuntimeError(f"Vercel API failed with {res.status_code}")
    
    data = res.json()
    if not data.get('success'):
        # [V8.9.9.28 Robustness Fix] 시장 사유로 인한 거부 시 특수 로깅.
        # 2026-09-10부터 `rejected`는 **실제로 시장 사유일 때만** 온다 —
        # 그전까지는 라우트가 모든 예외에 이 플래그를 달아서 KIS 네트워크 실패도
        # 여기로 왔다(그래서 경고 한 줄로 지나갔다). src/lib/order-error.ts 참고.
        if data.get('rejected'):
            print(f"[TradeExecutor] ⚠️ 시장 사유로 주문 거부됨: {data.get('error')}")
            return data # 실패가 아닌 '거부됨' 데이터를 반환
        raise RuntimeError(f"API success false: {data.get('error')}")
        
    print(f"[TradeExecutor] ✅ Vercel API 응답: {res.text}")
    return data


# ─── 파일 경로 상수 ───────────────────────────────────────────────────────────

ORDER_HISTORY_FILE = os.path.join(_REPO_ROOT, 'data', 'order_history.json')


# ─── 유틸리티 ────────────────────────────────────────────────────────────────

def _load_json_file(filepath: str, default):
    if not os.path.exists(filepath):
        return default
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        print(f"[TradeExecutor] ❌ JSON 읽기 실패: {filepath}")
        traceback.print_exc()
        return default


def _save_json_file(filepath: str, data) -> bool:
    try:
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        print(f"[TradeExecutor] ❌ JSON 저장 실패: {filepath}")
        traceback.print_exc()
        return False

import csv
import io

# `status`는 마지막 컬럼이다 — 기존 파일의 8칸 행이 그대로 유효하게 읽히도록.
# pending(주문 접수) / filled(체결 확인) 두 값을 쓴다. 예전에는 이 구분이 없어
# 미체결 주문이 체결과 똑같이 한 줄로 남았다(2026-08-12: 001210이 7번 주문
# 0체결인데 CSV엔 매수 7건). 지우지 않고 filled 행을 덧붙인다 — 이 파일은
# writer가 둘(trading.yml·scraper.yml)이라 read-modify-write를 하면 lost update가
# 난다(alert_dedup.json에서 이미 겪었다).
TRADE_HISTORY_HEADER = ["timestamp", "symbol", "action", "price", "quantity",
                        "total_amount", "roi", "reason", "status"]


def _csv_line(values: list) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator='').writerow(values)
    return buf.getvalue()


def append_trade_history_csv(side, code, qty, price, name="Unknown", reason="[실전] KIS 체정 후 수동 기록", roi=None, status="filled"):
    filepath = os.path.join(_REPO_ROOT, 'data', 'trade_history_real.csv')
    file_exists = os.path.exists(filepath)
    now_kst = datetime.now() # KST 기준 (로컬 실행 시)
    total_amount = qty * price
    # ROI 문자열 처리 (없으면 '-')
    roi_str = f"{roi:+.2f}%" if roi is not None else "-"
    row = [
        now_kst.strftime('%Y-%m-%d %H:%M:%S'),
        f"{name}({code})",
        side.upper(),
        f"{price:,.0f}",
        qty,
        f"{total_amount:,.0f}",
        roi_str,
        reason,
        status,
    ]

    with open(filepath, 'a', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(TRADE_HISTORY_HEADER)
        writer.writerow(row)

    # 비공개 레포에도 직접 덧붙인다. 로컬 파일은 이 런 안에서만 살아 있고,
    # git 배포로 올리면 다른 워크플로의 사본이 이 기록을 덮어쓸 수 있다.
    _mirror_to_secret_repo(
        lambda: secret_store.append_csv_row(
            'trade_history_real.csv', _csv_line(row), _csv_line(TRADE_HISTORY_HEADER),
            f'chore: trade {side.upper()} {code} {now_kst:%Y-%m-%d %H:%M}'),
        'trade_history_real.csv')


def _mirror_to_secret_repo(fn, label: str) -> None:
    """실거래 기록을 비공개 레포에 반영. 실패해도 주문 처리를 멈추지 않는다.

    다만 조용히 넘어가지는 않는다 — 기록 없는 체결은 수익률 집계에서 빠지고,
    그게 2026-07-08에 179만원어치 청산이 통째로 누락된 방식이었다.

    print만으로는 부족하다는 게 2026-08-08 점검에서 드러났다. 이 줄은 Actions
    로그에만 남아 아무도 보지 않는다 — 사람에게 직접 보낸다.
    """
    try:
        if not fn():
            msg = (f"{label} 비공개 레포 기록 실패 — "
                   f"이 체결이 수익률 집계에서 누락될 수 있습니다. 수동 확인 필요.")
            print(f"[TradeExecutor] ⚠ {msg}")
            alerts.send_alert(f'실거래 기록 실패\n\n{msg}')
    except Exception as e:
        print(f"[TradeExecutor] ⚠ {label} 비공개 레포 기록 예외: {e}")
        alerts.send_alert(f'실거래 기록 예외\n\n{label}: {e}')


# ─── 유틸리티: 종목명 자동 매칭 ─────────────────────────

def _lookup_stock_name(code: str) -> str:
    """코드를 기반으로 로컬 DB에서 종목명을 찾습니다."""
    try:
        stocks_db_path = os.path.join(_REPO_ROOT, 'data', 'all_stocks.json')
        if os.path.exists(stocks_db_path):
            with open(stocks_db_path, 'r', encoding='utf-8') as f:
                stocks = json.load(f)
                for s in stocks:
                    if s.get('code') == code:
                        return s.get('name', 'Unknown')
    except Exception:
        pass
    return "Unknown"


def append_order_history(record: dict) -> None:
    history = _load_json_file(ORDER_HISTORY_FILE, [])
    if not isinstance(history, list): history = []
    
    # [V8.9.9.45 Robustness] 종목명 자동 복구 (Unknown 방지)
    code = record.get('code', '')
    name = record.get('name', 'Unknown')
    if (not name or name == 'Unknown') and code:
        record['name'] = _lookup_stock_name(code)
    
    # [V8.9.9.45 Robustness] 가격 보정 (0원 방지)
    price = float(record.get('price', 0))
    if price <= 0:
        # 시장가로 주문된 경우 portfolio.json의 현재가(prpr)라도 가져오기 시도
        try:
            p_path = os.path.join(_REPO_ROOT, 'data', 'portfolio.json')
            p_data = _load_json_file(p_path, {})
            for h in p_data.get('output1', []):
                if h.get('pdno') == code:
                    record['price'] = float(h.get('prpr', 0))
                    break
        except: pass

    # [V8.9.9.41 ROI Calculation] 매도 시 수익률 계산
    roi = None
    side = record.get('side', 'buy').lower()
    if side == 'sell':
        try:
            portfolio_path = os.path.join(_REPO_ROOT, 'data', 'portfolio.json')
            portfolio_data = _load_json_file(portfolio_path, {})
            # output1에서 해당 종목 찾기
            holdings = portfolio_data.get('output1', [])
            for h in holdings:
                if h.get('pdno') == record.get('code'):
                    avg_price = float(h.get('pchs_avg_pric', 0))
                    sell_price = float(record.get('price', 0))
                    if avg_price > 0:
                        roi = ((sell_price - avg_price) / avg_price) * 100
                    break
        except Exception as e:
            print(f"[TradeExecutor] ROI 계산 실패: {e}")

    history.insert(0, record)
    _save_json_file(ORDER_HISTORY_FILE, history)
    # 비공개 레포에 직접 덧붙인다(git 배포가 아니라) — 위 append_trade_history_csv의
    # 주석 참고. 두 워크플로가 각자 사본을 밀면 나중 것이 먼저 기록을 지운다.
    _mirror_to_secret_repo(
        lambda: secret_store.append_json_list(
            'order_history.json', record,
            f"chore: order {record.get('side', '')} {record.get('code', '')}"),
        'order_history.json')
    # CSV에도 동시 기록 (ROI 포함)
    # status를 그대로 넘긴다. 매수는 주문 접수 시 pending으로 들어오고,
    # 체결이 확인되면 settle_pending_orders가 filled 행을 따로 덧붙인다.
    append_trade_history_csv(
        side=side,
        code=record.get('code', ''),
        qty=record.get('qty', 0),
        price=record.get('price', 0),
        name=record.get('name', 'Unknown'),
        roi=roi,
        reason=record.get('reason', '[실전] KIS 체결 기록'),
        status=record.get('status', 'filled'),
    )
