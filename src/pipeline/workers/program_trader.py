"""
프로그램 매매 엔진 (실전 계좌 자동 심 운용)
=======================================================
config(비공개 stockbot-secret/program_trading.json)가 ON이고 유효할 때, 선택된 심을
'실계좌 상태'로 실행해 매매 결정을 실제 주문으로 집행한다.

안전 원칙 (실계좌·실제 돈):
- fail-closed: config/원장 조회 실패, OFF, 무효 sim, budget<=0, 주말·장외 → 아무것도 안 함.
  원장은 중복매수 방지·예산 추적·손절 대상 식별·중복실행 가드의 유일한 근거이므로
  유실/조회실패 상태로는 절대 진행하지 않는다.
- config·원장 모두 실행 시점 GitHub(secret repo)에서 직접 읽고 쓴다. 워크플로우의
  clone(fetch)/deploy(push) 라운드트립에 의존하지 않는다 — 어느 한쪽만 실패해도
  다음 실행이 백지 원장으로 중복 매수하던 사고(진흥기업 5연속 매수)의 근본 차단.
- selected_sim은 tradeable 화이트리스트(active && tradeable)만 허용 → 임의 코드 실행 차단.
- 심의 실제 가상 상태 파일은 절대 건드리지 않는다(save_state/log_trade no-op).
- 매도는 프로그램 원장(program_positions.json) 종목만 → 수동 보유분 미매도.
- 매수 이중 방어: 실계좌에 이미 있는데 원장에 없는 종목은 매수 거부
  (수동 보유 물타기 방지 + 원장이 어떤 이유로든 유실돼도 중복 매수 불가).
- 심 선택 = 해당 심과 동일 동작:
  (1) 심 전용 유니버스(get_universe)를 페이퍼 경로(_run_simulators)와 동일하게 적용,
  (2) 사이징을 effective_budget 기준으로 스케일(비례 축소 복제본),
  (3) partial_sold 등 전략 플래그·손절 쿨다운을 원장에 영속화.
- 매수는 effective_budget(=budget + 누적실현손익) − 프로그램 기투자액 내(스냅샷 cash로 강제).
  실현손익이 원장에 누적되어 자동 복리 — 수익은 다음 실행부터 굴리고, 손실도 그만큼 반영.
- 중복 실행 가드(원장 last_run).

이 파일은 파이프라인(GitHub Actions)에서 trade_engine.run() 종료부에 호출된다.
"""

import os
import json
import time
import uuid
import base64
import requests
from datetime import datetime, timedelta

from src import alerts
from src.pipeline.context import MARKET_CLOSE_HHMM
from src.trade.fees import realized_pnl_after_fees, roundtrip_cost
from src.trade.executions import UNKNOWN
from src.trade import holding_history as _holding_history
from src.trade.holding_history import attach_holding_history
from src.trade.pending import register_pending
from src.trade.realized_pnl import lookup_realized_pnl as _lookup_realized_pnl
from src.pipeline.workers.program_turn import (
    REGIME_TAG, SLOT_TAG, new_turn, switch_tag, record_buy, record_sell, prune_basis,
)

# 예수금 대비 주문 상한. 1.0이면 수수료만큼 모자라 마지막 주문이 거부되고,
# 낮으면 예수금을 놀린다. 매수 수수료는 0.015%(`fees.BUY_FEE_RATE`)로 측정값이지만
# 시장가 체결의 슬리피지는 매수 쪽을 재 본 적이 없다 — 1%는 그 미측정분을 덮으려고
# 고른 값이고, 실측이 생기면 좁힐 자리다.
DEPOSIT_SAFETY_RATIO = 0.99


def floor_to_tick(price: float) -> int:
    """KRX 호가단위로 내린다. 심 판단가는 반 호가 중간값일 수 있고, 그대로 지정가로
    내면 "호가단위 오류"로 거부된다. 올리지 않는 이유: 판단가보다 비싸게 사지 않는다."""
    for limit, tick in ((2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50),
                        (200_000, 100), (500_000, 500)):
        if price < limit:
            break
    else:
        tick = 1_000
    return int(price // tick * tick)


def usable_deposit(bal: dict) -> int:
    """매수에 쓸 수 있는 예수금. D+2를 쓰고, **필드가 없을 때만** D+0으로 떨어진다.

    D+2가 0이하인 것은 결손이 아니라 "이미 다 썼다"는 값이다. 그때 D+0을 쓰면
    아직 결제 안 된 매수 대금으로 또 사게 되고 그만큼이 미수다.
    """
    d2 = bal.get('deposit_d2')
    return int(bal.get('deposit') or 0) if d2 is None else max(0, int(d2))


def accrue_realized_pnl(ledger: dict, positions: dict, code: str,
                        qty: int, price: float) -> float:
    """매도 체결분의 실현손익을 원장에 누적한다. 반환은 이번에 더한 값.

    **비용을 뺀 값을 적는다.** 2026-08-10까지는 단순 차액이었고, 그래서 대덕전자
    1주 매도에서 원장 -3,500원 / KIS 실측 -3,723원으로 223원이 벌어졌다. 매도마다
    같은 방향으로 벌어지는 편향이라 매매가 잦을수록 커진다.

    realized_pnl은 표시용이 아니라 effective_budget(복리)의 근거다 — 부풀린 채로
    두면 다음 매수의 주문 크기까지 함께 부풀어 오른다.

    원장에 없는 종목은 기준가가 없으므로 아무것도 하지 않는다. 손익을 지어내는
    대신 계상하지 않는다([[no-fabricated-financial-values]]).
    """
    pos = positions.get(code)
    if not pos:
        return 0.0
    delta = realized_pnl_after_fees(qty, pos['avg_price'], price)
    ledger['realized_pnl'] = round(ledger.get('realized_pnl', 0) + delta, 2)
    _accrue_turn_fees(ledger, roundtrip_cost(qty, pos['avg_price'], price))
    return delta


def _accrue_turn_fees(ledger: dict, delta: float) -> None:
    """턴의 실현 비용 누적. 턴이 없으면 아무것도 하지 않는다(OFF 중 잔여 정산)."""
    turn = ledger.get('turn')
    if turn is None:
        return
    turn['fees_realized'] = turn.get('fees_realized', 0.0) + delta


def stamp_fee_rates(ledger: dict) -> None:
    """요율 사본을 원장에 찍는다. **정의는 fees.py 하나뿐이다.**

    화면(TS)이 보유분 매수 수수료를 유도해야 하는데, 상수를 TS에 복사하면
    2026-08-10에 심과 실전의 비용 모델이 갈렸던 버그를 그대로 재현한다.
    복사 대신 매 사이클 원장에 실어 보낸다.
    """
    from src.trade import fees
    ledger['fee_rates'] = {'buy': fees.BUY_FEE_RATE,
                           'sell': fees.SELL_FEE_RATE,
                           'tax': fees.SELL_TAX_RATE}


def _buy_allowed(now_kst) -> bool:
    """신규 매수 허용 시각인가. 정규장 종료(15:30)부터 막는다.

    차단선을 `MARKET_CLOSE_HHMM` 하나에서 가져온다 — 심의 `allow_buy`
    (`ctx.is_buy_window()`)와 다른 시각을 쓰면 페이퍼 기록과 실전 동작이 갈린다.
    이유는 `PipelineContext.is_buy_window()` 주석에 있다.
    """
    return (now_kst.hour, now_kst.minute) < MARKET_CLOSE_HHMM


def _extract_odno(order_res: dict) -> str:
    """/api/trade/order 응답에서 KIS 주문번호를 꺼낸다(E10).

    'UNKNOWN'은 라우트가 ODNO를 못 받았을 때의 폴백값(order/route.ts) —
    나중에 TTTC8001R 체결 조회와 매칭하는 데 못 쓰므로 빈 문자열로 취급한다.
    """
    odno = ((order_res or {}).get('data') or {}).get('odno') or ''
    odno = odno.strip()
    return '' if odno == 'UNKNOWN' else odno


def _ordered_qty(order_res: dict, requested: int) -> int:
    """실제로 낸 매수 수량. 주문 라우트가 미수 방지로 줄였으면 그 수량이다.

    요청 수량을 그대로 원장에 넣으면 안 낸 주식을 미체결로 기다린다."""
    return int(((order_res or {}).get('data') or {}).get('orderedQty') or requested)


# config·원장 모두 비공개 레포에 있다. config는 프론트가 유일 writer(파이프라인은 읽기만),
# 원장은 이 모듈이 유일 writer.
_SECRET_OWNER = 'hoonnamkoong'
_SECRET_REPO = 'stockbot-secret'
_SECRET_BRANCH = 'main'
_CONFIG_PATH = 'program_trading.json'
_LEDGER_PATH = 'program_positions.json'

# 잔고 조회 시도/실패 집계(일자별)를 원장에 같이 둔다.
# 2026-12-22에 KIS 연결 타임아웃으로 198 사이클 중 18건(9.1%)이 아래 4번에서
# skip됐는데, 워크플로는 전부 초록이라 사람은 EOD 실패 알림을 따라 들어가서야
# 알았다. 실패 자체는 재시도(balance.py max_retries=3, 실측 17초)를 이미 소진한
# 뒤라 코드로 줄일 수 없다 — 줄일 수 없으면 최소한 보이게 한다(브리핑 한 줄).
BALANCE_PROBE_KEY = 'balance_probe'

_DUP_GUARD_MIN = 0.5   # 최근 N분 내 재실행 skip (중복 디스패치 방지)
# **이 값은 매매 주기를 따라와야 한다.** 같은 함정에 세 번 빠졌다:
#   - 파이프라인 10분 주기에 가드 15분 → 매 사이클이 걸려 실행이 20분마다로 반토막
#     (2026-07-29 Actions 로그 실측)
#   - 태스커 2분 주기에 가드 5분 → t=0,6,12만 통과, 실효 간격 6분
#   - 매매 루프 60초 주기에 가드 1.5분 → 두 바퀴 중 한 바퀴가 skip돼 실효 2분.
#     1분 매매를 만들어놓고 가드가 그걸 되돌리는 형태였다(2026-08-08).
# 지금 주기는 60초(scripts/trade_loop.TRADE_INTERVAL_SEC)이므로 그보다 작아야 한다.
# 막으려는 건 같은 사이클의 중복 디스패치(수초)이므로 30초면 충분하다.
#
# 주의: 이 가드는 '겹침 방지' 수단이 아니다. 런 실행시간이 가드와 비슷해서 시간
# 기반 판정만으로는 동시 실행을 막을 수 없다. 그건 아래 원장 락이 한다.

_LOCK_LEASE_MIN = 4   # 락 리스(분). 죽은 런의 락을 자동 회수하는 용도.
# 런 최대 실행시간보다 길어야 실행 중인 런의 락이 안 뺏긴다. 정상 종료한 런은
# 락을 명시적으로 비우므로(_release_payload) 리스가 길어도 다음 사이클을 막지 않는다.
# 워크플로 job의 timeout-minutes를 이 값보다 짧게 걸어, 리스 만료 전에 런이 반드시
# 죽게 만들어야 좀비 런이 생기지 않는다.

_ORDER_LOOP_DEADLINE_SEC = 150   # 주문 루프 자체 예산(초). 리스(240초)보다 짧다.
# 리스가 있다고 안심할 게 아니다 — KIS/Vercel이 느려져 이 런이 리스보다 오래
# 살아있으면, 리스 만료 후 다음 런이 "죽은 런"으로 오판해 락을 회수하고 같은
# 주문을 또 낸다(원래 런은 아직 살아서 나머지 주문을 계속 내는 중이다). 리스
# 만료를 기다리지 않고 이 런 스스로 신규 주문을 멈추게 하는 게 유일한 확실한
# 방어다. 클레임 이후 잔고 조회 등에 쓴 시간을 감안해 리스보다 여유 있게 짧게 잡는다.


def _gh_token() -> str | None:
    return os.environ.get('GH_PAT') or os.environ.get('GITHUB_PAT') or os.environ.get('GITHUB_TOKEN')


def _gh_headers(token: str) -> dict:
    return {'Authorization': f'token {token}', 'Accept': 'application/vnd.github.v3+json'}


def _read_config_fresh(log=print) -> dict | None:
    """실행 시점에 GitHub(secret repo)에서 config를 직접 조회. 실패/없음 → None(=OFF, fail-closed)."""
    token = _gh_token()
    if not token:
        log('[Program] GH 토큰 없음 → config 조회 불가, OFF 취급')
        return None
    url = f'https://api.github.com/repos/{_SECRET_OWNER}/{_SECRET_REPO}/contents/{_CONFIG_PATH}?ref={_SECRET_BRANCH}'
    try:
        res = requests.get(url, headers=_gh_headers(token), timeout=10)
        if res.status_code == 404:
            return None  # config 미설정 → OFF
        if res.status_code != 200:
            log(f'[Program] config 조회 실패 HTTP {res.status_code} → OFF 취급')
            return None
        content = base64.b64decode(res.json()['content']).decode('utf-8')
        return json.loads(content)
    except Exception as e:
        log(f'[Program] config 조회 예외: {e} → OFF 취급')
        return None


def _default_ledger() -> dict:
    return {'positions': {}, 'last_run': None, 'sim': None, 'realized_pnl': 0,
            'cooldown_codes': {}, 'turn': {}, 'pending_orders': {}}


def _read_ledger_fresh(log=print) -> tuple[dict | None, str | None]:
    """원장을 GitHub(secret repo)에서 직접 조회.

    반환: (원장 dict, sha).
    - 404(최초 실행, 원장 미생성) → (기본 원장, None) — 부트스트랩 허용.
    - 그 외 실패(토큰/네트워크/파싱) → (None, None) — 호출부는 실행 전체를 skip해야 한다
      (fail-closed). 원장 없이 진행하면 중복매수·예산초과·중복실행 가드가 전부 무력화된다.
    """
    token = _gh_token()
    if not token:
        log('[Program] GH 토큰 없음 → 원장 조회 불가 (fail-closed)')
        return None, None
    url = f'https://api.github.com/repos/{_SECRET_OWNER}/{_SECRET_REPO}/contents/{_LEDGER_PATH}?ref={_SECRET_BRANCH}'
    try:
        res = requests.get(url, headers=_gh_headers(token), timeout=10)
        if res.status_code == 404:
            return _default_ledger(), None
        if res.status_code != 200:
            log(f'[Program] 원장 조회 실패 HTTP {res.status_code} (fail-closed)')
            return None, None
        payload = res.json()
        d = json.loads(base64.b64decode(payload['content']).decode('utf-8'))
        d.setdefault('positions', {})
        d.setdefault('realized_pnl', 0)
        d.setdefault('cooldown_codes', {})
        d.setdefault('turn', {})
        d.setdefault('pending_orders', {})
        return d, payload.get('sha')
    except Exception as e:
        log(f'[Program] 원장 조회 예외: {e} (fail-closed)')
        return None, None


def _write_ledger(ledger: dict, sha: str | None, log=print, retry_on_conflict: bool = True):
    """원장을 GitHub(secret repo)에 직접 기록.

    retry_on_conflict=True(기본): sha 충돌(409/422) 시 fresh sha로 1회 재시도.
      결과 기록 단계용 — 이미 락을 쥐고 있으므로 덮어써도 된다.
    retry_on_conflict=False: 충돌이면 그대로 실패를 반환한다.
      **락 선점 단계는 반드시 이쪽을 써야 한다** — 충돌은 "다른 런이 먼저 잡았다"는
      뜻이고, 여기서 fresh sha로 재시도하면 남의 락을 덮어써 중복 주문이 난다.

    반환: (성공 여부, 새 sha | None). 새 sha는 다음 PUT에 이어 쓸 수 있다.
    """
    token = _gh_token()
    if not token:
        log('[Program] GH 토큰 없음 → 원장 기록 불가')
        return False, None
    url = f'https://api.github.com/repos/{_SECRET_OWNER}/{_SECRET_REPO}/contents/{_LEDGER_PATH}'
    body = {
        'message': f"program ledger {ledger.get('last_run') or ''}".strip(),
        'content': base64.b64encode(
            json.dumps(ledger, indent=2, ensure_ascii=False).encode('utf-8')).decode('ascii'),
        'branch': _SECRET_BRANCH,
    }
    if sha:
        body['sha'] = sha
    try:
        res = requests.put(url, headers=_gh_headers(token), json=body, timeout=10)
        if res.status_code in (409, 422):
            if not retry_on_conflict:
                return False, None
            cur = requests.get(f'{url}?ref={_SECRET_BRANCH}', headers=_gh_headers(token), timeout=10)
            if cur.status_code == 200:
                body['sha'] = cur.json().get('sha')
                res = requests.put(url, headers=_gh_headers(token), json=body, timeout=10)
        if res.status_code not in (200, 201):
            log(f'[Program] 원장 기록 실패 HTTP {res.status_code}')
            return False, None
        new_sha = ((res.json() or {}).get('content') or {}).get('sha')
        return True, new_sha
    except Exception as e:
        log(f'[Program] 원장 기록 예외: {e}')
        return False, None


def _new_run_id() -> str:
    """이번 런의 식별자. GitHub Actions 런이면 그 ID를 쓰고(로그 대조가 쉬움),
    로컬 실행이면 난수로 만든다."""
    gh = os.environ.get('GITHUB_RUN_ID')
    attempt = os.environ.get('GITHUB_RUN_ATTEMPT') or '1'
    if gh:
        return f'gh-{gh}-{attempt}'
    return f'local-{uuid.uuid4().hex[:12]}'


def _lock_is_live(ledger: dict, now_kst: datetime) -> bool:
    """다른 런이 원장 락을 쥐고 있는가.

    파싱 불가한 lock_at은 '락 없음'이 아니라 '살아있음'으로 본다 — 모르는 것을
    자유로 읽으면 중복 주문이 난다(fail-closed).
    """
    if not ledger.get('lock_run_id'):
        return False
    raw = ledger.get('lock_at')
    if not raw:
        return True
    try:
        held_since = datetime.fromisoformat(raw)
    except Exception:
        return True
    return (now_kst - held_since) < timedelta(minutes=_LOCK_LEASE_MIN)


def _lock_held_by(ledger: dict, run_id: str) -> bool:
    """이 원장의 락이 아직 내 것인가 (좀비 방어용, 결과 기록 직전 확인)."""
    return ledger.get('lock_run_id') == run_id


def _claim_payload(ledger: dict, run_id: str, now_kst: datetime) -> dict:
    """락 선점용 원장 사본.

    last_run은 건드리지 않는다 — 중복가드(_recently_ran)의 입력이고 락과 수명이
    다르다. 선점 시점에 밀어버리면 주문이 실패해도 다음 사이클이 가드에 걸린다.
    """
    out = dict(ledger)
    out['lock_run_id'] = run_id
    out['lock_at'] = now_kst.isoformat()
    return out


def _release_payload(ledger: dict) -> dict:
    """락 해제용 원장 사본. 정상 종료한 런은 리스를 기다리지 않고 바로 비운다."""
    out = dict(ledger)
    out['lock_run_id'] = None
    out['lock_at'] = None
    return out


def bump_balance_probe(ledger: dict, today_str: str, ok: bool) -> None:
    """잔고 조회 시도/실패를 원장에 일자별로 센다(제자리 변경).

    날짜가 바뀌면 0부터 다시 센다 — 어제 수치가 오늘 분모에 섞이면 비율이 거짓이 된다.
    새 I/O가 없다: 락 선점 이후의 모든 종료 경로가 이 원장을 그대로 저장한다
    (_release_payload가 전체를 복사하고, 성공 경로는 _save_ledger_or_alert가 쓴다).
    사유 문구는 싣지 않는다 — 잔고 오류 문자열에 계좌번호(CANO 8자리)가 실린 전례가
    있다(2026-12-17, src/trade/balance.py 주석).
    """
    probe = ledger.get(BALANCE_PROBE_KEY)
    if not isinstance(probe, dict) or probe.get('date') != today_str:
        probe = {'date': today_str, 'tried': 0, 'failed': 0}
    probe['tried'] = int(probe.get('tried') or 0) + 1
    if not ok:
        probe['failed'] = int(probe.get('failed') or 0) + 1
    ledger[BALANCE_PROBE_KEY] = probe


def read_balance_probe(log=print) -> dict | None:
    """원장의 잔고 조회 집계만 읽는다(브리핑용). 원장의 shape를 아는 건 이 모듈이다.

    반환: 집계 dict · 집계가 없으면 {} · **조회 실패면 None**.
    없음과 실패를 가른다 — 실패를 {}로 읽으면 화면이 '실패 0건'으로 보인다.
    """
    try:
        from src.trade import secret_store
        text, _sha = secret_store.fetch_text(_LEDGER_PATH, log=log)
        if text is None:
            return None
        if not text.strip():
            return {}
        probe = json.loads(text).get(BALANCE_PROBE_KEY)
        return probe if isinstance(probe, dict) else {}
    except Exception as e:
        log(f'[Program] 잔고 조회 집계 읽기 실패: {e}')
        return None


def _placed_summary(placed: list) -> str:
    """이번 사이클에 낸 주문 목록. 사람이 KIS 체결 내역과 대조할 최소 정보만 넣는다
    (종목·수량·방향). 가격·토큰 등 값은 넣지 않는다 — 알림은 외부로 나간다."""
    if not placed:
        return '(이번 사이클 신규 주문 없음)'
    return '\n'.join(
        f"- {'매도' if side == 'sell' else '매수'} {code} {qty}주" for code, side, qty in placed)


def _save_ledger_or_alert(ledger: dict, sha: str | None, placed: list,
                          log=print, log_error=print) -> bool:
    """결과 기록 전용 저장. 실패하면 재시도 1회, 그래도 실패면 사람에게 보낸다.

    주문은 이미 나갔는데 이 기록이 실패하면 pending_orders(odno)·positions·
    realized_pnl이 통째로 유실되고, 다음 사이클은 그 종목을 안 산 것으로 보고
    **다시 산다**(2026-07 진흥기업 5연속 매수와 같은 형태). 지금까지 이 경로만
    log 한 줄로 끝나 Actions 로그 밖으로 나가지 않았다.

    재시도는 fresh sha로 한 번만 — `_write_ledger`의 충돌 재시도는 409/422만
    덮으므로 5xx·네트워크 실패에는 걸리지 않는다.

    쿨다운은 걸지 않는다: 사람이 체결 내역을 건건이 대조해야 하는 사고다.
    """
    ok, _ = _write_ledger(_release_payload(ledger), sha, log)
    if not ok:
        fresh, fresh_sha = _read_ledger_fresh(log)
        if fresh is not None:
            ok, _ = _write_ledger(_release_payload(ledger), fresh_sha, log)
    if ok:
        return True
    if placed:
        msg = ('원장 기록이 실패했습니다(재시도 포함). 주문은 이미 나갔는데 '
               'pending·positions·실현손익이 저장되지 않아, 다음 사이클이 같은 종목을 '
               '다시 살 수 있습니다 — KIS 체결 내역과 아래 목록을 대조하세요.\n\n'
               f'{_placed_summary(placed)}')
    else:
        # 이번 사이클은 신규 주문이 없어도, settle_pending_orders가 갱신한
        # pending·positions·실현손익(정산 결과)은 이미 있었을 수 있다. 그걸
        # 저장하지 못한 것 자체가 사고다 — "주문은 이미 나갔는데"로 시작하면
        # 안 된다(이번 사이클 신규 주문 없음과 모순).
        msg = ('원장 기록이 실패했습니다(재시도 포함). 이번 사이클 신규 주문은 없지만, '
               '정산(체결 확인·미체결 처리)으로 갱신된 pending·positions·실현손익이 '
               '저장되지 않아 다음 사이클이 이전 상태로 되돌아갈 수 있습니다 — '
               'KIS 체결 내역과 원장을 직접 대조하세요.')
    log_error(f'[Program] ⚠ {msg}')
    alerts.send_alert(f'프로그램 매매 원장 기록 실패\n\n{msg}', log)
    return False


def _release_lock(ledger: dict, sha: str | None, log=print) -> None:
    """락만 비우고 나간다 (주문 없이 중단하는 경로 전용).

    실패해도 예외를 올리지 않는다 — 리스 만료로 자동 회수되므로 최악의 비용은
    다음 몇 사이클을 못 도는 것이다.
    """
    ok, _ = _write_ledger(_release_payload(ledger), sha, log)
    if not ok:
        log(f'[Program] 락 해제 실패 — 리스({_LOCK_LEASE_MIN}분) 만료로 자동 회수됩니다')


def _resolve_active_tag(sim_id: str, snapshot: dict) -> str:
    """턴 회계용 활성 전략 태그.

    Sim10은 국면에 따라 하위 전략(Sim4-1/Sim5/현금)을 갈아타므로 그 하위 전략을
    태그로 쓴다. active_slot은 Sim10이 run() 중 self.state(=스냅샷)에 써둔 값이라
    Sim10을 수정하지 않고 읽기만 하면 된다. 나머지 심은 자기 id가 곧 태그다.

    **슬롯을 먼저 읽는다.** 2026-11-24에 Sim10의 라우팅 축이 '오늘의 3단계'에서
    '전일 확정 6단계'로 바뀌었고, 그래서 active_regime만으로는 어느 슬롯이 돌았는지
    알 수 없다(6단계 하락계는 3단계 BEAR인데 그 슬롯은 눌림목이다). 그 전에 쓰인
    스냅샷에는 active_slot이 없으므로 3단계 매핑으로 폴백한다 — 원장을 거슬러
    읽을 수 있어야 한다.
    """
    if sim_id != 'sim10_orchestrator':
        return sim_id
    slot = snapshot.get('active_slot')
    if slot in SLOT_TAG:
        return SLOT_TAG[slot]
    return REGIME_TAG.get(snapshot.get('active_regime'), sim_id)


def _recently_ran(ledger: dict, now_kst: datetime) -> bool:
    last = ledger.get('last_run')
    if not last:
        return False
    try:
        prev = datetime.fromisoformat(last)
        return (now_kst - prev) < timedelta(minutes=_DUP_GUARD_MIN)
    except Exception:
        return False


def _psych_carry(paper_state) -> dict:
    """Sim1 이력 슬롯을 페이퍼 심 state에서 프로그램 스냅샷으로 승계한다.

    페이퍼가 **이번 런에 실제로 소비한** 쌍(psych_prev_day, psych_last_run)을 옮긴다.
    psych_snapshot을 옮기면 안 된다 — 그 값은 페이퍼가 방금 이번 런의 z로 덮어썼기
    때문에 프로그램의 accel이 z - 같은 z = 0이 되어 전 종목 0으로 무너진다.

    이 승계가 멱등인 근거는 "정의상 오늘 날짜"가 아니라 resolve_history 자체다 —
    페이퍼가 이번 사이클에 안 돌아 어제자 last_run이 남아 있어도, resolve_history가
    그 값을 다시 승격시켜 페이퍼가 도달했을 결론과 같은 (prev_day, last_run)을
    만든다. 그래서 프로그램 쪽 run()이 다시 resolve_history를 통과해도 재승격으로
    입력이 갈라지지 않는다.

    Sim1 외의 심은 이 슬롯이 없어 빈 dict가 나온다(현행 동작 유지).
    """
    if not isinstance(paper_state, dict):
        return {}
    prev_day = paper_state.get('psych_prev_day')
    last_run = paper_state.get('psych_last_run')
    if prev_day is None and last_run is None:
        return {}
    return {'psych_prev_day': prev_day, 'psych_snapshot': last_run}


def _make_adapter(sim, snapshot_state: dict, today: str, real_holdings: dict | None = None,
                  pending_codes: set | None = None):
    """심 인스턴스를 실계좌 스냅샷으로 운용하도록 개조하고, 의도 주문을 수집한다.
    - state를 스냅샷으로 교체, save_state/log_trade는 no-op(실제 가상 상태 파일 보호).
    - buy/sell을 오버라이드: 주문 의도를 기록 + 스냅샷을 갱신(같은 run 내 일관성).
    - 매수 이중 방어: 실계좌에 있는데 스냅샷 포트폴리오(=원장)에 없는 종목은 거부.
    - 미체결 필터: pending_codes에 걸린 종목은 거부(같은 종목 중복 주문 방지)."""
    sim.state = snapshot_state
    sim.save_state = lambda *a, **k: None
    sim.log_trade = lambda *a, **k: None
    real_holdings = real_holdings or {}
    pending_codes = pending_codes or set()
    orders: list[dict] = []

    def _buy(code, name, price, quantity, reason=""):
        try:
            # 호가 내림은 수량 계산보다 먼저 — 실제로 낼 단가로 현금을 센다
            price = floor_to_tick(float(price)); quantity = int(quantity)
        except (TypeError, ValueError, OverflowError):
            return False
        if quantity <= 0 or price <= 0:
            return False
        if code in pending_codes:
            # 미체결 주문이 걸린 종목 → 매수하면 안 된다(중복 주문 방지).
            return False
        if code in real_holdings and code not in snapshot_state['portfolio']:
            # 실계좌 보유 중인데 프로그램 원장엔 없음 → 수동 보유 종목이거나 원장 유실.
            # 어느 쪽이든 매수하면 안 된다(물타기/중복매수 이중 방어).
            return False
        cost = quantity * price
        if snapshot_state['cash'] < cost:
            # 페이퍼 `base.buy()`와 **같은 동작**: 통째로 거부하지 않고 살 수 있는
            # 만큼으로 줄인다. 거부하면 그 칸이 통째로 비어 예수금이 논다.
            #
            # 여기 `cost`는 수수료를 안 더한다(페이퍼는 더한다). 그래서 주수가 페이퍼와
            # 1주 어긋날 수 있는데, `snapshot_cash`가 `DEPOSIT_SAFETY_RATIO`(0.99)로
            # 이미 1%를 떼어 두므로 수수료 0.015%는 그 안에 들어간다. 시장가 체결가가
            # 애초에 심 가격과 다르므로 1주 차이는 이 경로의 고유 오차가 아니다.
            affordable = int(snapshot_state['cash'] / price)
            if affordable <= 0:
                return False  # 1주도 못 산다
            print(f"[Program] 매수 축소 {code} {quantity}주 → {affordable}주 "
                  f"@{price:,.0f} (현금 {snapshot_state['cash']:,.0f})")
            quantity = affordable
            cost = quantity * price
        orders.append({'side': 'buy', 'code': code, 'name': name, 'price': price, 'qty': quantity, 'reason': reason})
        snapshot_state['cash'] -= cost
        pf = snapshot_state['portfolio']
        if code in pf:
            o = pf[code]; oq = o['quantity']; op = o.get('avg_price', price); nq = oq + quantity
            o['quantity'] = nq
            o['avg_price'] = ((oq * op) + cost) / nq
        else:
            pf[code] = {'name': name, 'quantity': quantity, 'avg_price': price,
                        'peak_price': price, 'entry_date': today, 'is_scaled_out': False}
        return True

    def _sell(code, price, quantity=None, reason=""):
        pf = snapshot_state['portfolio']
        if code not in pf:
            return False  # 프로그램 미소유 → 매도 불가(수동 보유분 보호)
        try:
            price = float(price)
        except (TypeError, ValueError):
            return False
        held = pf[code]['quantity']
        q = held if quantity is None else min(int(quantity), held)
        if q <= 0:
            return False
        orders.append({'side': 'sell', 'code': code, 'name': pf[code].get('name', code),
                       'price': price, 'qty': q, 'reason': reason})
        snapshot_state['cash'] += q * price
        if q >= held:
            del pf[code]
        else:
            pf[code]['quantity'] -= q
            pf[code]['is_scaled_out'] = True
        return True

    sim.buy = _buy
    sim.sell = _sell
    return orders


def _resolve_candidates(sim, candidates: list[dict], enrich, log=print, log_error=print,
                        now_kst=None) -> list[dict]:
    """심 전용 유니버스를 적용한 최종 후보를 반환.

    페이퍼 경로(trade_engine._run_simulators)와 동일 의미론:
    get_universe()가 truthy면 enrich해서 교체, 없거나 실패하면 파이프라인 candidates 유지.
    """
    try:
        own_universe = sim.get_universe()
    except Exception as e:
        log_error(f'[Program] get_universe 예외: {e} — 파이프라인 후보 사용')
        own_universe = None
    if not own_universe:
        return candidates
    if enrich:
        try:
            enriched = enrich(own_universe)
            if enriched:
                # 체결강도 충족률을 함께 찍는다. 0/N이면 게이트가 전 종목을 막는데,
                # 그 상태가 로그에는 "주문 없음"으로만 보인다 — 2026-08-13에
                # 실전 계좌가 하루 종일 매수 0건이던 걸 아무도 모른 이유다.
                tp = sum(1 for s in enriched if s.get('tick_power'))
                log(f'[Program] 심 전용 유니버스 적용: {len(enriched)}종목'
                    f' (체결강도 확보 {tp}/{len(enriched)})')
                if not tp:
                    # log_error는 print다. 08-13에 하루치 매수가 통째로 사라진 걸
                    # 아무도 모른 이유가 정확히 그것이므로, 그 감지기를 다시
                    # Actions 로그 줄로 두지 않는다. 스크래퍼 쪽 전량 결손과 같은
                    # 사람 경로를 쓴다(data_fetcher의 field_outage와 같은 계열).
                    log_error('[Program] 체결강도 전량 결손 — validate_tick_power '
                              '게이트가 신규 매수를 전부 막습니다.')
                    alerts.send_alert_once(
                        'program_tick_power_outage',
                        f'<b>프로그램 매매 정지 — 체결강도 전량 결손</b>\n\n'
                        f'유니버스 {len(enriched)}종목 전부에서 체결강도를 얻지 '
                        f'못했습니다. validate_tick_power 게이트가 신규 매수를 '
                        f'전부 막으므로 이 상태로는 한 주도 사지 않습니다.\n'
                        f'로그에는 "주문 없음"으로만 보입니다.',
                        now=now_kst, cooldown_min=180, log=log)
                return enriched
        except Exception as e:
            log_error(f'[Program] 유니버스 보강 실패: {e} — 원본 유니버스 사용')
    log(f'[Program] 심 전용 유니버스 적용(미보강): {len(own_universe)}종목')
    return own_universe


def _merge_strategy_flags(positions: dict, snapshot_portfolio: dict, failed_codes: set) -> None:
    """심이 run 중 스냅샷 포지션에 기록한 전략 플래그(partial_sold, partial_sold_date,
    peak_price 등)를 원장에 머지한다. 수량/평단은 체결 기준(_apply_order_to_positions)이
    진실이므로 덮어쓰지 않는다. 주문이 거부/실패한 종목은 의도-체결 불일치 상태이므로
    플래그를 머지하지 않는다(다음 실행에서 심이 같은 판단을 다시 내리면 됨)."""
    for code, p in positions.items():
        snap_p = snapshot_portfolio.get(code)
        if not snap_p or code in failed_codes:
            continue
        for k, v in snap_p.items():
            if k not in ('quantity', 'avg_price', 'tag'):
                p[k] = v


def _finalize_ledger(ledger: dict, positions: dict, snapshot: dict, sim_id: str,
                     turn: dict | None, now_kst, failed_codes=frozenset(),
                     log_error=print) -> None:
    """심 실행 뒤 원장을 마감한다. **주문이 있었는지와 무관하게 이 함수만 쓴다.**

    2026-12-01까지 마감이 두 벌로 복제돼 있었고, 플래그 머지는 주문이 **있는**
    쪽에만 붙어 있었다. 만석이거나 예수금이 없으면 주문이 안 나가므로, 그런
    사이클에서 심이 스냅샷 포지션에 쓴 전략 플래그가 통째로 버려졌다.

    ⚠ `peak_price`는 이 결함의 피해자가 **아니다** — 7절의 `:1297`이 원장
    positions의 고점을 매 런 직접 올린다(KIS 잔고조회 `prpr` 기준). 그래서
    트레일링이 죽어 있던 것은 아니다. 처음 이 함수를 넣을 때 그 writer를 못 찾고
    "실전 트레일링은 구조적으로 발동 불가"라고 판단했는데 틀렸다. 고치는 값이
    `peak_price`라고 적지 않는 이유가 그것이다.

    이 함수가 실제로 지키는 것은 둘이다:
      ① 심이 run 중에 쓴 per-position 플래그가 주문 없는 사이클에서 살아남는다
      ② 원장 고점이 심이 본 현재가(후보 피드 우선)도 반영한다 — `:1297`은 잔고
         조회 가격만 보므로, 둘이 어긋나면 페이퍼와 청산 시점이 갈린다

    교훈은 "머지를 한 줄 더 부른다"가 아니라 **마감 경로가 하나여야 한다**는
    것이다. 복제된 저장 지점은 둘 중 하나에만 단계가 붙는 사고를 반복한다.
    """
    _merge_strategy_flags(positions, snapshot['portfolio'], set(failed_codes))
    ledger['positions'] = positions
    ledger['cooldown_codes'] = snapshot.get('cooldown_codes', {})
    ledger['last_run'] = now_kst.isoformat()
    stamp_fee_rates(ledger)
    ledger['sim'] = sim_id
    try:
        if turn:
            prune_basis(turn, positions)
    except Exception as e:
        log_error(f'[Program] 턴 기준가 정리 실패(무시): {e}')
    ledger['turn'] = turn


def peek_selected_sim(log=print) -> str | None:
    """프로그램 매매가 켜져 있고 유효하면 선택된 심 id, 아니면 None.

    E3(순서 가변 분기)이 스크래핑 전에 '버즈가 필요한 심을 골랐는가'만 미리
    알기 위해 쓴다. run_program_trading()의 본 게이트(예산·원장·실계좌 조회 등)를
    앞질러 판단하지 않는다 — 이 함수가 True를 준 뒤에도 실제 실행 여부는
    run_program_trading()이 다시 처음부터 fail-closed로 판정한다. 이 함수는
    그 어떤 안전장치도 대체하지 않는다.
    """
    cfg = _read_config_fresh(log)
    if not cfg or not cfg.get('enabled'):
        return None
    sim_id = cfg.get('selected_sim')
    from src.strategy.registry import get_tradeable_simulator_ids
    if sim_id not in get_tradeable_simulator_ids():
        return None
    return sim_id


def _kis_date(s: str | None) -> str:
    """'YYYY-MM-DD...'(대시 포함) 또는 ISO 타임스탬프에서 KIS 조회 형식(YYYYMMDD)을 뽑는다."""
    return (s or '')[:10].replace('-', '')


def _lookup_by_pending_date(pending_orders: dict, today: str, lookup_fn=None):
    """odno별 조회에 그 pending 항목의 ordered_at을 조회 시작일로 넘기는 lookup을 만든다.

    `settle_pending_orders`의 `lookup` 인자(odno 하나만 받는 콜백)와 호환되도록
    클로저로 감싼다 — `settle_pending_orders` 자체의 시그니처는 바꾸지 않는다
    (approved 테스트가 1-인자 콜백을 전제한다).

    날짜를 안 넘기면 `lookup_execution`은 오늘 하루로만 조회한다. 장 마감
    직전에 낸 주문이 다음 거래일까지 안 걸리면, 다음 거래일 조회는 어제 체결을
    못 찾아 UNFILLED로 오판한다 — 이미 체결된(혹은 이미 취소된) 주문을 또
    취소하려다 실패하고, 그 pending이 영구히 남아 해당 종목의 신규 매수를
    막는다(실계좌엔 포지션이 있는데 원장엔 없는 고착 상태).
    """
    if lookup_fn is None:
        from src.trade.executions import lookup_execution as lookup_fn

    today_kis = _kis_date(today)

    def _lookup(odno):
        from_date = today_kis
        for p in pending_orders.values():
            if p.get('odno') == odno:
                from_date = _kis_date(p.get('ordered_at')) or today_kis
                break
        return lookup_fn(odno, from_date=from_date, to_date=today_kis)

    return _lookup


def _pending_buy_cost(pending_orders: dict | None) -> float:
    """미체결 매수 주문이 묶어 둔 예상 현금(수량 × 지정가) 합계.

    매수는 체결 확인 전까지 `positions`에 안 들어가므로(Task 6), 그 값만으로
    `invested_cost`를 계산하면 이미 낸 지정가 매수의 현금이 아직 안 쓴 것처럼
    보인다 — 그러면 다음 사이클이 같은 예산으로 다른 종목을 또 산다(이중 지출).
    확정 전이라도 주문을 낸 순간부터 그 돈은 묶어 둔다.
    """
    return sum(
        p['qty'] * p['price'] for p in (pending_orders or {}).values()
        if p.get('side') == 'buy'
    )


def snapshot_cash(effective_budget: float, invested_cost: float,
                  real_deposit: float, pending_cost: float) -> float:
    """심에게 넘길 가용 현금. **예산 기준과 실제 예수금 기준 중 작은 쪽.**

    예산 클램프만으로는 주문이 예수금 안에 들어온다고 보장되지 않는다. 클램프가
    더하는 보유원가는 계좌 **전체**(수동 보유 포함)인데 여기서 빼는 `invested_cost`는
    프로그램 원장분뿐이라, 손으로 산 종목의 원가만큼 예수금을 넘어설 수 있다.

    신용은 구조적으로 불가능하지만(현금 매수 TR만 쓴다) 미수는 다르다 — 국내 주식은
    현금 주문이라도 종목별 증거금률에 따라 예수금 몇 배가 체결되고 부족분이 D+2에
    미수금으로 남는다. 증권사 계좌의 미수 설정은 코드가 알 수 없으므로 주문 금액 쪽에서
    막는다. 이건 1차 방어선이고, 최종 판정은 주문 직전에 KIS 매수가능금액을 묻는
    `src/lib/kis-api.ts`의 `placeRealOrder`가 한다 — 실제 한도가 D+2의 87~91%였던
    날이 있어(2026-12-14~23 거부 111건) 이 상한만으로는 거부를 못 피한다.

    미체결 매수는 양쪽에서 뺀다. `prvs_rcdl_excc_amt`(D+2 예상 예수금)가 아직 안
    나간 주문을 반영한다는 보장이 없고, 반영 안 된 값에 상한을 걸면 이미 낸 주문의
    돈을 두 번 쓰게 된다.
    """
    by_budget = effective_budget - invested_cost
    by_deposit = real_deposit * DEPOSIT_SAFETY_RATIO - pending_cost
    return max(0.0, min(by_budget, by_deposit))


def _seed_turn_basis_for_settled_buys(turn, pending_buy_codes, pre_settle_positions,
                                      positions, log_error=print):
    """정산으로 방금 확정된 매수를 turn.basis에 반영한다(표시 전용).

    settle_pending_orders는 turn을 모른다(시그니처에 없다) — 매수가 이 사이클
    안에서 곧바로 positions에 들어가던 옛 시장가 시절엔 record_buy가 그 자리에서
    바로 불렸지만, 지정가+정산 구조에서는 여기서 대신 해줘야 한다. 안 하면
    이후 매도가 이 종목의 turn PnL을 조용히 못 잡고(program_turn.record_sell은
    code가 basis에 없으면 no-op), 옛 프론트의 턴 표시 계산은 기준가 없는 종목의
    미실현 손익을 "모른다"가 아니라 0으로 표시했다 — 확정처럼 보이는 거짓 0이다.

    `pre_settle_positions`: 정산 **전** `positions.get(code)`의 사본(코드별).
    `positions`: 정산 **후** positions(이 함수 호출 시점의 `ledger['positions']`).
    두 스냅샷의 avg_price·quantity 차이로 "이번에 새로 들어온 체결분의 가격"을
    역산한다 — `_enter_position`이 가중평균으로 합친 값이라 별도 조회 없이
    정확히 복원된다.

    반환: 이번 사이클에 수량이 늘어 "체결 확정"으로 잡힌 종목 수. 완료 로그가
    주문 접수 건수와 실제 체결 건수를 구분해 찍는 데 쓴다(finding 3 — 지정가
    전환 후 "접수 = 체결"로 세면 체결률이 실제보다 항상 좋아 보인다).
    """
    settled = 0
    for code in pending_buy_codes:
        prev = pre_settle_positions.get(code) or {}
        prev_qty = int(prev.get('quantity', 0))
        cur = positions.get(code)
        new_qty = int(cur.get('quantity', 0)) if cur else 0
        delta = new_qty - prev_qty
        if delta <= 0:
            continue  # 이번 사이클에 새로 확정된 체결이 없음
        settled += 1
        if not turn:
            continue  # 체결 확정 집계는 turn 유무와 무관하다 — 기준가 반영만 turn이 필요
        prev_avg = float(prev.get('avg_price', 0) or 0)
        new_avg = float(cur.get('avg_price', 0) or 0)
        fill_price = ((new_avg * new_qty) - (prev_avg * prev_qty)) / delta
        try:
            record_buy(turn, code, delta, fill_price, prev_qty)
        except Exception as e:
            log_error(f'[Program] 턴 기준가 반영 실패(무시): {e}')
    return settled


# 같은 가격으로 이만큼 안 체결되면 사람에게 올린다(분).
# 2026-08-04 설계의 Success Criteria 2번은 "연속 3런"이었는데, 그때는 트리거가
# 10분 주기라 3런이 30분이었다. 지금은 2분 주기라 런 수로 재면 6분이 되고,
# 지정가가 6분 안 체결되지 않는 건 정상이라 경보가 무의미해진다. 의도였던
# 시간으로 직접 잰다.
STUCK_ORDER_MIN = 30


def _warn_if_stuck(entry: dict, code: str, now_kst, alert, log) -> None:
    """판단가가 얼어붙은 채 오래 남은 미체결 주문을 드러낸다.

    설계 아홉 항목 중 이것만 구현이 빠졌고, 8일 뒤 001210이 판단가 5,300원으로
    수백 런 고착된 채 돌았는데 아무 경보도 없었다. PR #28이 피해(대기열 리셋)는
    막았지만 감지는 없었다 — 오히려 주문이 대기열에 남게 되면서, 심이 더는
    원하지 않는 주문이 조용히 예산을 묶을 수 있다.

    시각을 못 읽으면 조용히 넘어간다. 모르는 것을 장애로 부르지 않는다.
    """
    if not now_kst or not alert:
        return
    try:
        waited = (now_kst - datetime.fromisoformat(entry['ordered_at'])).total_seconds() / 60
    except Exception:
        return
    if waited < STUCK_ORDER_MIN:
        return
    price = int(float(entry.get('price') or 0))
    alert(
        f'stuck_order_{code}',
        f'<b>미체결 주문 고착</b>\n\n'
        f'{code} {entry.get("qty")}주 @ {price:,} — {int(waited)}분째 같은 가격으로 '
        f'체결되지 않고 있습니다(odno={entry.get("odno")}).\n'
        f'상한가처럼 대기열이 두꺼운 자리이거나, 판단가가 시세를 따라가지 못하고 '
        f'있을 수 있습니다. 그동안 이 종목의 예산은 묶여 있습니다.',
        now_kst,
        log=log,
    )


# 주문 직후 이 시간 동안은 가격이 올라가도 유지한다(분).
# 태스커가 2분 주기라 매 사이클 재평가하면 어떤 주문도 대기열에서 살아남지
# 못한다 — 재주문은 가격-시간 우선에서 그 가격대 맨 뒤로 간다.
RESTING_MIN_MIN = 6

# 이만큼 못 붙으면 시장가로 올린다(분). 지정가 이하인데도 안 붙는 자리는
# 대기열이 두꺼운 것이고, 계속 재주문해봐야 예산만 묶인다(001210이 그랬다).
MARKET_ESCALATE_MIN = 15


def _rested_min(entry: dict, now_kst) -> float | None:
    """주문 후 경과 분. 못 읽으면 None — 모르는 것을 0분으로 적지 않는다."""
    if not now_kst:
        return None
    try:
        return (now_kst - datetime.fromisoformat(entry['ordered_at'])).total_seconds() / 60
    except Exception:
        return None


def resting_action(entry: dict, live, now_kst) -> str:
    """미체결 매수를 어떻게 할지: 'keep' | 'escalate' | 'reorder'.

    취소·재주문은 같은 가격대 대기열의 **맨 뒤**로 보낸다(가격-시간 우선).
    2026-08-12: 001210이 상한가(5,300)에 고정돼 판단가가 하루 종일 같았는데,
    봇이 매 사이클 취소→동일가 재주문을 반복해 순번을 스스로 리셋했다 — 체결
    0건. 같은 날 002990은 재주문을 겪지 않은 첫 주문이 그대로 체결됐다.

    그 수정(PR #28)은 "현재가 == 지정가"만 살렸다. 상한가 전용이었던 셈이라,
    주가가 1원만 움직여도 2분마다 취소가 나갔다 — 한투 앱 이력이 취소로 덮인
    이유다. 특히 **유리하게 움직인 경우를 구분하지 않았다**: 매수 지정가
    5,300에 현재가 5,250은 체결 직전인데 그걸 취소하고 맨 뒤로 갔다.
    `check_buy_drift`는 "상승 괴리만 막는다. 판단가보다 싸진 것은 불리하지
    않다"고 명시하는데 이쪽엔 그 대칭이 없었다.

    시세를 모르면 'reorder'(=기존 동작인 취소)로 떨어진다 — 모르는 상태에서
    주문을 시장에 남겨두지 않는다.
    """
    if entry.get('side') != 'buy':
        return 'reorder'          # 매도는 시장가라 여기 오지 않는다
    try:
        live_px = float(live or 0)
    except (TypeError, ValueError):
        return 'reorder'
    if live_px <= 0:
        return 'reorder'
    limit = float(entry.get('price') or 0)
    if limit <= 0:
        return 'reorder'

    waited = _rested_min(entry, now_kst)
    if waited is not None:
        if waited >= MARKET_ESCALATE_MIN:
            return 'escalate'
        if waited < RESTING_MIN_MIN:
            return 'keep'
    return 'keep' if live_px <= limit else 'reorder'


def _resting_decision(entry: dict, code: str, quote, now_kst, log) -> str:
    """resting_action에 시세 조회를 붙인 얇은 껍데기."""
    if quote is None:
        return 'reorder'
    try:
        live = float((quote(code) or {}).get('price') or 0)
    except Exception:
        return 'reorder'
    action = resting_action(entry, live, now_kst)
    if action == 'keep':
        log(f"[Program] 미체결 유지: {code} 지정가 {int(float(entry.get('price') or 0)):,} "
            f"/ 현재가 {int(live):,} — 취소하면 대기열 순번을 잃습니다")
    elif action == 'escalate':
        log(f"[Program] 미체결 {MARKET_ESCALATE_MIN}분 초과: {code} — 시장가로 올립니다")
    return action


def settle_pending_orders(ledger, today, lookup, cancel, log, log_error,
                          now_kst=None, alert=None, quote=None, realized=None,
                          escalate=None):
    """pending을 정산하고 미체결 잔량을 취소한다. I/O는 주입받는다(테스트 가능).

    취소가 실패하면 그 종목의 pending을 되살린다 — 다음 사이클에 새 주문을
    막기 위해서다. 중복 주문보다 한 사이클 기회손실이 싸다.

    **단, 그 pending이 어제(또는 그 전) 낸 주문이면 되살리지 않는다.** KRX
    정규 주문은 장 마감에 소멸한다 — 날짜 경계를 넘긴 지정가는 KIS가 더는
    인식하지 못해 취소가 영원히 실패하고, 되살리기를 반복하면 그 종목은
    영구히 매수가 막히고(`pending_codes`) 예산도 영구히 묶인다
    (`_pending_buy_cost`). 이런 상태는 스스로 회복되지 않으므로 pending에서
    제거하고 사람에게 알린다(부분체결분은 이미 positions에 반영돼 있다 —
    건드리지 않는다).
    """
    from src.trade.pending import reconcile_pending
    if alert is None:
        alert = alerts.send_alert_once

    pend = ledger.get('pending_orders') or {}
    if not pend:
        return
    lookups = {p['odno']: lookup(p['odno']) for p in pend.values()}
    snapshot = {c: dict(p) for c, p in pend.items()}

    def _record_fill(code, qty, price, entry):
        """체결이 확정된 순간에만 실거래 이력에 filled 행을 남긴다.

        주문 접수 시점에는 pending 행이 이미 들어가 있다(append_order_history).
        지우지 않고 덧붙인다 — 이 파일은 writer가 둘이라 read-modify-write를
        하면 lost update가 난다.
        """
        try:
            from src.trade_executor import append_trade_history_csv
            append_trade_history_csv(
                side='buy', code=code, qty=qty, price=price,
                name=(entry or {}).get('name', '') or code,
                reason=f"[프로그램:{(entry or {}).get('tag') or ''}] 체결 확인",
                status='filled')
        except Exception as e:
            log_error(f'[Program] 체결 이력 기록 실패(무시): {code} {e}')

    for req in reconcile_pending(ledger, lookups, today, on_fill=_record_fill):
        code = req['code']
        action = _resting_decision(snapshot[code], code, quote, now_kst, log)
        if action == 'escalate':
            # 취소가 먼저다. 취소 없이 시장가를 얹으면 둘 다 체결될 수 있다
            # (이중 매수). 취소에 실패하면 아무것도 하지 않고 유지한다.
            if not cancel(req['odno'], code, req['qty']):
                log_error(f'[Program] {code} 시장가 전환 보류 — 기존 주문 취소 실패')
                # 전환이 반복 실패하면 그 주문은 계속 예산을 묶는다. 그 상태는
                # 30분 고착 경보가 잡는다(이 경로가 그 경보의 유일한 도달점이다 —
                # 정상 경로는 15분에 전환되므로 30분까지 남지 않는다).
                _warn_if_stuck(snapshot[code], code, now_kst, alert, log_error)
                restored = dict(snapshot[code])
                restored['applied_qty'] = req['applied_qty']
                ledger.setdefault('pending_orders', {})[code] = restored
                continue
            if escalate and escalate(code, req['qty'], snapshot[code]):
                # 시장가 전환은 돈이 움직이는 사건이다(슬리피지를 산다).
                # 조용히 하면 안 된다.
                if alert:
                    alert(f'escalated_{code}',
                          f'[Program] 미체결 {MARKET_ESCALATE_MIN}분 초과 — '
                          f'시장가 전환\n\n'
                          f'{code} {req["qty"]}주 지정가 '
                          f'{int(float(snapshot[code].get("price") or 0)):,}원이 '
                          f'{MARKET_ESCALATE_MIN}분 동안 체결되지 않아 시장가로 다시 '
                          f'냈습니다. 슬리피지가 발생할 수 있습니다.',
                          now_kst or datetime.strptime(today, '%Y-%m-%d'),
                          log=log_error)
                continue          # escalate가 새 pending을 등록했다
            # 전환에 실패해도 기존 주문은 이미 취소됐다. 되살리지 않는다 —
            # 없는 주문을 원장에 남기면 그 종목의 다음 매수가 영구히 막힌다.
            log_error(f'[Program] {code} 시장가 전환 실패 — 이번 사이클은 주문 없음')
            continue
        if action == 'keep':
            _warn_if_stuck(snapshot[code], code, now_kst, alert, log_error)
            # 취소 실패 복원과 같은 방식으로 되돌린다 — applied_qty를 이어 붙이지
            # 않으면 다음 사이클에 같은 누적 체결이 또 반영된다.
            restored = dict(snapshot[code])
            restored['applied_qty'] = req['applied_qty']
            ledger.setdefault('pending_orders', {})[code] = restored
            continue
        if cancel(req['odno'], code, req['qty']):
            log(f"[Program] 미체결 취소: {code} {req['qty']}주 (odno={req['odno']})")
            continue

        entry = snapshot[code]
        ordered_date = (entry.get('ordered_at') or '')[:10]
        if ordered_date and ordered_date < today:
            log_error(f"[Program] 취소 실패 — {code}는 어제 이전 주문"
                      f"(ordered_at={entry.get('ordered_at')})이라 재시도를 멈추고 "
                      f"pending에서 제거합니다. KIS가 더 이상 인식하지 않는 주문입니다.")
            alert(
                f'pending_stale_{code}',
                f'[Program] 날짜 경계 미체결 종결\n\n{code} — 어제 이전에 낸 지정가 주문'
                f'(odno={entry.get("odno")})의 취소가 실패했습니다. 주문일이 오늘 이전이라 '
                f'더 이상 재시도하지 않고 pending에서 제거합니다. KIS 체결 내역을 직접 '
                f'확인하세요(미체결로 소멸했을 가능성이 큽니다).',
                now_kst or datetime.strptime(today, '%Y-%m-%d'),
                log=log_error,
            )
            continue  # 복원하지 않음 — 부분체결분은 이미 positions에 반영돼 있다.

        log_error(f"[Program] 취소 실패 — {code} pending 유지, 재주문 안 함")
        # applied_qty를 이번 조회의 누적 체결량으로 갱신해 이어 붙인다 —
        # 원본 스냅샷을 그대로 복원하면(applied_qty가 옛 값에 머물면) 다음
        # 사이클에 같은 누적 체결이 또 반영된다(2주 체결이 4주, 6주로 불어남).
        restored = dict(entry)
        restored['applied_qty'] = req['applied_qty']
        ledger.setdefault('pending_orders', {})[code] = restored

    _sweep_stale_pending(ledger, today, lookups, now_kst, alert, log_error,
                         realized=realized)


# 조회가 UNKNOWN인 채로 이만큼 연속돼야 pending을 걷어낸다.
#
# 1런으로 판정하면 안 된다. `lookup_execution`이 UNKNOWN을 돌려주는 경우는
# 사실상 **요청 실패 하나뿐**이다 — 미체결은 rows==[] → UNFILLED로 온다. 즉
# UNKNOWN은 일시적일 수 있고(2026-08-13에 러너 egress가 4분간 죽어 KIS 호출
# 60건이 전부 connect timeout이었다), 그때 지우면 다음 사이클이면 정상 반영됐을
# 체결을 원장에서 영구히 잃는다. `reconcile_positions`는 실보유를 원장으로
# 들여오지 않고 빼기만 하므로 스스로 회복되지 않는다.
#
# 같은 논리를 알림에는 이미 적용했다(data_fetcher의 OUTAGE_ALERT_RUNS=3).
# 돈이 걸린 이쪽이 더 느슨할 이유가 없다.
UNKNOWN_SWEEP_RUNS = 3


def _sweep_stale_pending(ledger, today, lookups, now_kst, alert, log_error,
                         realized=None) -> None:
    """조회가 계속 안 되는 채로 날짜 경계를 넘긴 pending을 걷어낸다.

    위 루프의 날짜 경계 탈출구는 **취소 실패 경로에만** 있다. 그런데
    `reconcile_pending`은 조회 결과가 UNKNOWN이면 `continue`로 빠지므로 취소
    목록에 오르지 않고, 따라서 그 탈출구에 닿지 못한다 — UNKNOWN이 한 번
    굳으면 그 pending은 불멸이 된다. 2026-08-13에 001210(34주 @ 5,300,
    08-12T15:29 주문)이 정확히 그렇게 다음 거래일까지 남아 180,200원을 묶었고,
    그동안 그 종목은 `pending_codes`에 걸려 신규 매수도 막혔다.

    KRX 정규 주문은 장 마감에 소멸한다. 어제 낸 지정가가 오늘도 pending인 건
    원장이 현실과 어긋났다는 뜻이다. 다만 **연속 UNKNOWN**일 때만 그렇게 본다
    (UNKNOWN_SWEEP_RUNS 주석 참고).

    매수는 지우기만 한다 — 부분체결분은 이미 positions에 있다.

    매도는 다르다. 매도는 주문 시점에 **추정 실현손익을 원장에 이미 더했고**
    (`accrue_realized_pnl`), 그 값은 표시용이 아니라 effective_budget을 통해
    다음 실주문 크기에 들어간다. 그냥 지우면 추정치가 영구히 굳는다. 그래서
    KIS 확정 실현손익(TTTC8715R)으로 갈아끼운 뒤에만 지운다. **못 가져오면
    지우지 않는다** — 모르는 채로 돈 숫자를 확정하지 않는다.
    """
    from src.trade.pending import apply_confirmed_sell
    pend = ledger.get('pending_orders') or {}
    for code in list(pend):
        entry = pend[code]
        status = (lookups.get(entry.get('odno')) or (UNKNOWN, None))[0]
        if status != UNKNOWN:
            # 조회가 됐다 = 위 루프가 정상 경로로 처리한다. 연속 카운터를 되돌린다.
            if entry.get('unknown_streak'):
                entry['unknown_streak'] = 0
            continue

        streak = int(entry.get('unknown_streak') or 0) + 1
        entry['unknown_streak'] = streak

        # 시각을 못 읽는 것과 '어제 주문이다'는 다르다. 모르는 것을 근거로
        # 원장을 지우지 않는다. 문자열 비교로 때우면 안 된다 — '(없음)' 같은
        # 값은 어떤 날짜보다도 작아서 조용히 '어제 주문'이 된다.
        try:
            ordered_date = datetime.strptime(
                (entry.get('ordered_at') or '')[:10], '%Y-%m-%d').date()
            today_date = datetime.strptime(today, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            continue
        if ordered_date >= today_date:
            continue
        if streak < UNKNOWN_SWEEP_RUNS:
            log_error(f"[Program] {code} 조회 불가 {streak}/{UNKNOWN_SWEEP_RUNS}런 "
                      f"— 날짜 경계를 넘겼지만 아직 정리하지 않습니다.")
            continue

        if entry.get('side') == 'sell':
            lookup_fn = realized or _lookup_realized_pnl
            ok, got = lookup_fn(code, entry.get('ordered_at') or '')
            if not ok:
                log_error(f"[Program] {code} 매도 확정 실현손익을 조회하지 못해 "
                          f"pending을 유지합니다 — 추정치를 확정으로 굳히지 않습니다.")
                continue
            apply_confirmed_sell(ledger, ledger.setdefault('positions', {}), code,
                                 entry, got['qty'] if got else 0,
                                 got['amount'] if got else 0.0)

        del pend[code]
        log_error(f"[Program] 날짜 경계 pending 정리 — {code}"
                  f"(odno={entry.get('odno')}, ordered_at={entry.get('ordered_at')}) "
                  f"제거. 조회 불가가 {streak}런 이어진 채 거래일이 바뀌었습니다.")
        if alert:
            alert(f'pending_stale_{code}',
                  _stale_pending_alert_text(code, entry, streak),
                  now_kst or datetime.strptime(today, '%Y-%m-%d'),
                  log=log_error)


def _stale_pending_alert_text(code: str, entry: dict, streak: int) -> str:
    """매수와 매도는 사람이 확인할 것이 정반대다.

    매수: 체결됐는데 못 봤다면 실계좌에 포지션이 있고 원장엔 없다.
    매도: **안** 팔렸는데 못 봤다면 실계좌에 포지션이 있고 원장엔 없다 —
    다만 이쪽은 실현손익을 KIS 확정값으로 이미 갈아끼운 뒤라 회계는 맞다.
    """
    head = (f'[Program] 날짜 경계 미체결 정리\n\n{code} — 어제 이전에 낸 '
            f'{"매도" if entry.get("side") == "sell" else "매수"} 주문'
            f'(odno={entry.get("odno")}, {entry.get("qty")}주 @ '
            f'{int(float(entry.get("price") or 0)):,})의 체결 상태를 {streak}런 연속 '
            f'조회하지 못한 채 거래일이 바뀌었습니다. pending에서 제거해 묶여 있던 '
            f'예산을 풉니다.\n\n')
    if entry.get('side') == 'sell':
        return head + ('실현손익은 KIS 확정값(기간별매매손익)으로 갈아끼운 뒤 '
                       '정리했으므로 원장 회계는 맞습니다.\n'
                       '다만 그 매도가 실제로는 체결되지 않았다면 실계좌에 포지션이 '
                       '남아 있습니다 — KIS 잔고를 확인하세요.')
    return ('' + head + 'KIS 체결 내역을 직접 확인하세요 — 실제로 체결됐다면 '
            '실계좌에는 포지션이 있는데 원장에는 없는 상태입니다.')


def run_program_trading(candidates: list[dict], is_market_hours: bool, now_kst: datetime,
                        log=print, log_error=print, enrich=None,
                        fetch_prices=None) -> tuple[list[dict], dict] | None:
    """프로그램 매매 1회 실행. 모든 게이트 통과 시에만 실주문.

    반환: (이번 실행이 심에게 실제로 넘긴 후보 목록, 심이 본 현재가 맵).
    후보는 심 전용 유니버스를 적용·보강한 최종본이다. 게이트에 막혀 심을 돌리지
    못했으면 None.

    fetch_prices: 보유 종목이 그날 유니버스에서 밀려나 후보 가격이 없을 때 쓰는
    현재가 보강 콜백(코드 목록 → {코드: 가격}). 페이퍼 경로의 블라인드 보강과
    **같은 함수**를 받는다 — 아래 현재가 맵 주석에 그 이유가 있다.

    왜 돌려주는가: 오프틱 사이클에서 페이퍼 쌍둥이가 같은 유니버스를 써야 한다.
    페이퍼 쪽이 get_universe()를 다시 부르면 수십 초 뒤의 라이브 랭킹이라 다른
    종목 집합이 나올 수 있고, 그러면 실전과 페이퍼가 다른 입력으로 판단한다 —
    "심 선택 = 실전 정확히 동일 동작"이 무너지는 방식이다. 조회 비용(네이버 30
    페이지)이 절반으로 주는 건 부수 효과다.
    """
    # 1. config fresh 조회 (fail-closed)
    cfg = _read_config_fresh(log)
    if not cfg or not cfg.get('enabled'):
        return
    sim_id = cfg.get('selected_sim')
    try:
        budget = int(cfg.get('budget') or 0)
    except (TypeError, ValueError):
        budget = 0

    # 2. 게이트 (fail-closed)
    if now_kst.weekday() >= 5 or not is_market_hours:
        log('[Program] 장 외 시간 — skip')
        return
    if budget <= 0:
        log('[Program] budget<=0 — skip')
        return
    from src.strategy.registry import get_tradeable_simulator_ids, get_simulator_by_id
    if sim_id not in get_tradeable_simulator_ids():
        log(f"[Program] selected_sim '{sim_id}' 무효(화이트리스트 밖) — skip (fail-safe OFF)")
        return

    # 3. 원장 fresh 조회 (fail-closed) + 중복 실행 가드 + 락 선점
    ledger, ledger_sha = _read_ledger_fresh(log)
    if ledger is None:
        log_error('[Program] 원장 조회 실패 — skip (fail-closed: 원장 없이 진행 금지)')
        return
    if _recently_ran(ledger, now_kst):
        log('[Program] 최근 실행됨 — 중복 방지 skip')
        return

    # 3-b. 원장 락 — 주문을 내기 전에 배타권을 잡는다.
    # 시간 기반 가드만으로는 겹침을 못 막는다(런 실행시간 ≈ 주기). 두 런이 같은 원장을
    # 읽고 둘 다 가드를 통과해 같은 주문을 두 번 내는 창을 여기서 닫는다.
    if _lock_is_live(ledger, now_kst):
        log(f"[Program] 다른 런이 실행 중(lock={ledger.get('lock_run_id')}) — skip")
        return
    run_id = _new_run_id()
    claimed, ledger_sha = _write_ledger(
        _claim_payload(ledger, run_id, now_kst), ledger_sha, log, retry_on_conflict=False)
    if not claimed:
        # 충돌 = 다른 런이 방금 잡았다. 여기서 fresh sha로 재시도하면 남의 락을
        # 덮어써 중복 주문이 난다. 이번 사이클은 포기한다(fail-closed).
        log('[Program] 락 선점 실패(다른 런이 선점) — skip')
        return
    ledger['lock_run_id'] = run_id
    ledger['lock_at'] = now_kst.isoformat()
    _lock_claimed_at = time.monotonic()  # 주문 루프 자체 데드라인 계산용(벽시계 아님)
    log(f'[Program] 락 선점 (run_id={run_id})')
    # ⚠ 여기부터는 주문 없이 나가는 모든 경로에서 _release_lock()을 불러야 한다.
    #   빠뜨리면 리스({_LOCK_LEASE_MIN}분)가 만료될 때까지 다음 사이클이 전부 막힌다.

    # 4. 실계좌 잔고
    # 시도·실패를 원장에 센다(bump_balance_probe). 여기서 세는 이유: 이 자리의 실패는
    # 곧 '이번 매매 사이클이 통째로 skip'이고, 그게 분자로서 뜻이 있는 유일한 수치다.
    # 브리핑(daily_brief)이 이 집계를 읽어 사람에게 보여 준다.
    probe_day = now_kst.strftime('%Y-%m-%d')
    try:
        from src.trade.balance import get_balance
        bal = get_balance()
    except Exception as e:
        bump_balance_probe(ledger, probe_day, False)
        log_error(f'[Program] 잔고 조회 실패: {e} — skip')
        _release_lock(ledger, ledger_sha, log)
        return
    if bal.get('error'):
        bump_balance_probe(ledger, probe_day, False)
        log_error(f"[Program] 잔고 오류: {bal.get('error')} — skip")
        _release_lock(ledger, ledger_sha, log)
        return
    bump_balance_probe(ledger, probe_day, True)
    real_holdings = {h['code']: h for h in bal.get('holdings', []) if h.get('code')}

    # 미정산 청산분을 KIS 확정 실현손익으로 닫는다. **예산 계산보다 먼저** 한다 —
    # 정산 결과가 realized_pnl에 들어가고 그게 곧 effective_budget이다. 뒤에 두면
    # 이번 사이클이 빠진 금액으로 주문 크기를 정한다. 미정산이 없으면 즉시 반환하므로
    # 평소 경로에 비용이 없다. 여기서 바꾼 원장은 이 아래 어느 경로로 빠져나가도
    # 저장된다(_release_payload가 원장 전체를 복사한다).
    settle_and_notify(ledger, budget, now_kst, log=log, log_error=log_error)

    # [복리 반영] 프로그램 자체 실현손익(realized_pnl, 원장 누적)을 설정 budget에 더해
    # '이번 실행에서 실제 쓸 수 있는 예산(effective_budget)'을 만든다. 수익이 나면 다음
    # 실행부터 그 수익까지 포함해 굴리고(복리), 손실이 나면 그만큼 줄어든다(사용자 확정 설계).
    realized_pnl = ledger.get('realized_pnl', 0)
    effective_budget = budget + realized_pnl
    if realized_pnl:
        log(f"[Program] budget({budget:,}) + 누적실현손익({realized_pnl:+,.0f}) = "
            f"effective_budget({effective_budget:,.0f})")

    # [보안/안전 교정] effective_budget이 잘못 커지거나(계산 drift) 사용자가 계좌에서
    # 다른 용도로 현금을 소진한 경우 실제 살 수 없는 주문을 낼 위험이 있다.
    # 증권사 거부에만 기대지 않고, 여기서 실제 예수금으로 상한을 강제한다.
    # 예수금은 **D+2를 쓴다**. dnca_tot_amt(D+0)는 매도대금이 아직 안 들어온
    # 금액이라, 파는 심일수록 계좌가치가 실제보다 작게 잡히고 그만큼 사이징이
    # 깎인다 — 2026-08-12에 계좌가치가 1,235,198로 잡혀 종목당 목표가 185,280
    # (의도한 300,000의 62%)이 됐다. 매도대금은 이미 내 돈이고 D+2에 예수금으로
    # 확정 편입된다.
    #
    # 근거: 2026-08-14 실측 로그에서 보유가 없을 때
    #   D+2(2,020,888) == KIS총평가(tot_evlu_amt) 였다.
    # 즉 D+2 예수금 + 유가증권 평가액이 계좌가치이고, 여기서는 보유분을
    # 취득원가로 더한다(평가액이 아니라 원가 — 미실현이익까지 사이징 근거로
    # 삼으면 오르는 날 과투입된다).
    #
    # 필드가 없으면(모의계좌·구버전 응답) D+0으로 떨어진다. 보수적인 쪽이다.
    real_deposit_d0 = int(bal.get('deposit') or 0)
    real_deposit = usable_deposit(bal)
    real_invested = sum(h['avg_price'] * h['qty'] for h in real_holdings.values())
    real_account_value = real_deposit + real_invested
    if effective_budget > real_account_value:
        log(f"[Program] effective_budget({effective_budget:,.0f})이 실제 계좌가치"
            f"({real_account_value:,.0f})를 초과 — 클램프")
        # 클램프가 걸릴 때만 현금 내역을 편다. 상한이 어디서 오는지 이 한 줄이
        # 없으면 알 수 없다 — deposit은 D+0라, 매도대금이 D+2에 묶여 있으면
        # 계좌에 돈이 있어도 예산이 깎인다(2026-08-13: 설정 200만 → 123만).
        # KIS가 준 총평가금액(total_asset)과 나란히 찍어 차이를 드러낸다.
        def _cash(v):
            # 필드가 없으면 '—'다. 0으로 찍으면 '이 응답엔 없다'와 '예수금 0'이
            # 합쳐지는데, 이 줄의 용도가 예산 상한 판단이라 그 혼동이 곧 오판이다.
            return f'{v:,}' if isinstance(v, int) else '—'
        # 어느 값을 실제로 썼는지 함께 찍는다 — 라벨과 사용값이 어긋나면
        # 로그를 보고도 사이징 근거를 잘못 짚는다.
        log(f"[Program] 현금 내역: D+0={_cash(real_deposit_d0)} / "
            f"D+1={_cash(bal.get('deposit_d1'))} / "
            f"D+2={_cash(bal.get('deposit_d2'))} / "
            f"보유원가={real_invested:,.0f} / "
            f"KIS총평가={_cash(bal.get('total_asset'))} "
            f"→ 사용 예수금={real_deposit:,}")
        effective_budget = real_account_value
    if effective_budget <= 0:
        log('[Program] 클램프 후 effective_budget<=0 — skip')
        _release_lock(ledger, ledger_sha, log)
        return

    # 5~9. 정합 → 심 인스턴스화 → 유니버스 → 스냅샷 → 어댑터 → 심 실행.
    # 이 블록 전체를 하나의 try로 묶는다 — 락 선점 이후 주문 없이 나가는 경로가
    # 여럿인데(reconcile_positions, get_simulator_by_id, snapshot 구성 등) 하나씩
    # 개별 가드를 달면 새로 추가되는 단계가 빠지기 쉽다. 여기서 예외가 나면
    # 주문은 절대 못 나간 상태이므로, 무조건 락을 놓고 다음 사이클에 넘긴다.
    try:
        # 5. 원장 ↔ 실보유 정합: 프로그램 포지션이 실제로 남아있는 것만 유지(수동 매도분 제거).
        #    dict 전체 복사 — 심이 붙인 전략 플래그(partial_sold 등)를 그대로 보존.
        #    사라진 포지션은 손익을 알 수 없으므로 지어내지 않되 미정산으로 기록한다.
        today = now_kst.strftime('%Y-%m-%d')
        positions = reconcile_positions(ledger, real_holdings, today, log_error)
        ledger['positions'] = positions

        # 5-b. pending 정산은 심 판단보다 먼저다. 정산 전에 판단하면 심이 낡은
        #      보유 상태를 본다 — 방금 체결된 매수를 못 보고 또 사려 들 수 있다.
        # 정산 전 미체결 매수 코드/수량을 찍어 둔다 — 정산 후 turn.basis 반영에 쓴다.
        pending_before = dict(ledger.get('pending_orders') or {})
        pending_buy_codes = {c for c, p in pending_before.items() if p.get('side') == 'buy'}
        pre_settle_positions = {c: dict(positions.get(c) or {}) for c in pending_buy_codes}

        from src.trade.order_cancel import cancel_order

        def _escalate_to_market(code, qty, entry) -> bool:
            """지정가로 오래 못 붙은 매수를 시장가로 다시 낸다.

            호출부가 기존 주문을 **이미 취소한 뒤에만** 부른다. 여기서 실패하면
            그 종목은 이번 사이클에 주문이 없는 상태로 끝난다(원장에도 안 남는다).

            가드는 신규 매수와 같은 것을 쓴다 — 시장가라고 느슨해지면 안 된다:
              - 정규장 종료 후에는 신규 매수를 내지 않는다.
              - 판단가 대비 +2%를 넘게 뛰었으면 포기한다(check_buy_drift).
                시장가는 호가를 그대로 받으므로 이 가드가 더 중요하다.
            """
            if not _buy_allowed(now_kst):
                log(f'[Program] {code} 시장가 전환 취소 — 정규장 종료 후 신규 매수 금지')
                return False
            # 바깥 함수의 import는 정산보다 뒤에 있어 여기선 아직 묶이지 않았다(NameError).
            from src.trade_executor import place_order_via_vercel
            decided = float(entry.get('price') or 0)
            allowed, live_px, why = check_buy_drift(code, decided, _price_quote)
            if not allowed:
                log(f'[Program] {code} 시장가 전환 취소 — {why}')
                return False
            try:
                res = place_order_via_vercel('buy', code, qty, live_px or decided,
                                             ord_type='market')
            except Exception as e:
                # 여기로 오는 것은 **시스템 고장뿐이다**(증권사 거절은 예외가 아니라
                # success=False로 온다 — src/lib/order-error.ts). log_error는 print라
                # 아무도 안 본다. 돈 경로의 고장은 사람에게 가야 한다.
                alerts.send_alert_once(
                    f'order_failed_{code}',
                    f'[Program] 주문 집행 실패(시스템) — 시장가 전환 {code} {qty}주: {e}',
                    now_kst)
                log_error(f'[Program] {code} 시장가 전환 주문 실패: {e}')
                return False
            if not res.get('success'):
                log_error(f'[Program] {code} 시장가 전환 거부: {res.get("error")}')
                return False
            ordered = _ordered_qty(res, qty)
            if ordered != qty:
                log(f'[Program] 시장가 전환 수량 축소 {code} {qty}주 → {ordered}주 (미수 방지)')
            qty = ordered
            odno = _extract_odno(res)
            if not odno:
                # 주문은 나갔는데 번호가 없다 = 추적 불가. 원장에 못 넣으므로
                # 사람 경로로 올린다(신규 매수 경로와 같은 처리).
                alerts.send_alert_once(
                    f'odno_missing_{code}',
                    f'[Program] 주문번호 없음 — 시장가 전환 {code} {qty}주 추적 불가',
                    now_kst)
                log_error(f'[Program] odno 없음: 시장가 전환 {code} — pending 등록 불가')
                return True       # 주문 자체는 나갔다. 되살리면 이중 매수가 된다.
            register_pending(ledger, code, odno, 'buy', qty, live_px or decided,
                             now_kst.isoformat(), tag=(ledger.get('turn') or {}).get('active_tag'),
                             log_error=log_error, name=entry.get('name'))
            return True

        settle_pending_orders(
            ledger, today, _lookup_by_pending_date(pending_before, today),
            cancel_order, log, log_error, now_kst=now_kst, quote=_price_quote,
            escalate=_escalate_to_market)
        positions = ledger['positions']

        # [턴 회계] 정산으로 방금 확정된 매수를 기준가(turn.basis)에 반영한다.
        settled_buy_count = _seed_turn_basis_for_settled_buys(
            ledger.get('turn') or {}, pending_buy_codes, pre_settle_positions, positions,
            log_error)
        if pending_buy_codes:
            # "체결"을 주장할 수 있는 유일한 지점 — 주문 접수와 다르다(finding 3).
            log(f'[Program] 미체결 정산: 매수 체결 확정 {settled_buy_count}/'
                f'{len(pending_buy_codes)}건')

        # 6. 심 인스턴스화(화이트리스트). 사이징을 effective_budget 기준으로 스케일
        #    → 시뮬(initial_cash/N 사이징)의 비례 축소 복제본으로 동작.
        sim = get_simulator_by_id(sim_id, initial_cash=int(effective_budget))
        if sim is None:
            log(f"[Program] 심 인스턴스 생성 실패: {sim_id} — skip")
            _release_lock(ledger, ledger_sha, log)
            return

        # 주의: sim.state는 _make_adapter가 스냅샷으로 갈아끼우기 전까지만 페이퍼 상태다.
        paper_state = getattr(sim, 'state', None)

        # 7. 심 전용 유니버스 적용 (페이퍼 경로 _run_simulators와 동일 의미론)
        sim_candidates = _resolve_candidates(sim, candidates, enrich, log, log_error,
                                            now_kst=now_kst)

        # 현재가 맵: 최종 후보 + 프로그램 보유 종목
        current_prices = {}
        for s in sim_candidates:
            code = s.get('code')
            px = s.get('price', s.get('current_price', 0))
            if code and px:
                current_prices[code] = float(px)

        # 보유 종목이 그날 유니버스(등락률·수급 상위 30)에서 밀려나면 후보 가격이
        # 없다. 그 종목만 KIS 단건 시세로 보강한다 — 페이퍼 경로의 블라인드 보강
        # (_run_simulators)과 **같은 엔드포인트·같은 함수**다.
        #
        # 왜 같아야 하나: 트레일링 고점은 running max라 **경로 의존적**이다. 두
        # 경로가 같은 수학을 쓰고 같은 주기로 돌아도 가격을 다른 순간에 다른
        # 엔드포인트로 표본하면 고점이 영구히 갈린다 — 한 번 놓친 스파이크는
        # 복구되지 않는다. 2026-12-01 실측: 페이퍼는 get_price_quote, 실전은
        # 잔고조회 prpr을 써서 같은 종목 청산이 약 4시간 갈렸다. 평단과 사이클
        # 커버리지는 측정으로 동일함을 확인했고 남은 차이가 이 피드였다.
        #
        # 여기서 받은 맵을 호출부가 페이퍼 쌍둥이에게 넘겨 재사용하므로, 조회는
        # 종목당 사이클당 한 번뿐이다(순 비용 ≈ 0).
        if fetch_prices:
            blind = [c for c in positions if not current_prices.get(c)]
            if blind:
                try:
                    for c, px in (fetch_prices(blind) or {}).items():
                        if px:
                            current_prices[c] = float(px)
                except Exception as e:
                    log_error(f'[Program] 보유 종목 현재가 보강 실패: {e}')

        for c, p in positions.items():
            # real_holdings는 사이클 앞에서 찍은 잔고 스냅샷이고, positions는 그 뒤
            # settle_pending_orders가 갱신한 값이다. 그 사이에 체결된 매수는
            # positions에만 있다 — real_holdings[c]로 읽으면 KeyError가 나고
            # 이 블록이 try 안이라 손절을 포함한 사이클 전체가 죽는다.
            cp = float((real_holdings.get(c) or {}).get('current_price') or 0)
            if cp > 0:
                # 보강이 실패했거나 fetch_prices가 없을 때의 폴백. 0을 현재가로
                # 넘기면 심이 -100%로 읽고 허위 손절을 내므로 값은 있어야 한다.
                current_prices.setdefault(c, cp)
            # 고점은 **심이 실제로 보는 그 한 값**으로만 올린다. 잔고조회 가격으로
            # 따로 올리면 페이퍼가 본 적 없는 스트림이 원장 고점에 섞인다.
            px = float(current_prices.get(c) or 0)
            if px > p.get('peak_price', 0):
                p['peak_price'] = px  # 트레일링용 고점 갱신

        # 7-b. [턴 회계] config가 연 턴을 원장에 반영. 표시 전용 — 실패해도 매매는 계속한다.
        turn = ledger.get('turn') or {}
        try:
            cfg_turn = cfg.get('turn') or {}
            if cfg_turn.get('id') and turn.get('id') != cfg_turn['id']:
                turn = new_turn(
                    cfg_turn['id'],
                    cfg_turn.get('capital') or effective_budget,
                    positions,
                    cfg_turn.get('opening_basis'),
                    current_prices,
                )
                log(f"[Program] 새 턴 시작: {cfg_turn['id']} (자본 {turn['capital']:,.0f})")
        except Exception as e:
            log_error(f'[Program] 턴 열기 실패(무시): {e}')
            turn = ledger.get('turn') or {}  # 기존 턴 레코드를 날리지 않는다(다음 실행이 재시도)

        # 8. 실계좌 스냅샷 state 구성 (cash = effective_budget − 프로그램 기투자 원가)
        # 미체결 매수도 현금을 미리 묶어 둔다 — positions엔 아직 안 들어가 있지만
        # (Task 6, 체결 확인 전) 이미 낸 주문이라 그 돈은 실제로 못 쓴다. 안 묶으면
        # 이번 사이클의 미확정 매수와 다음 사이클의 새 매수가 같은 예산을 두 번 쓴다.
        invested_cost = sum(p['avg_price'] * p['quantity'] for p in positions.values())
        pending_cost = _pending_buy_cost(ledger.get('pending_orders'))
        invested_cost += pending_cost
        snapshot_portfolio = {c: dict(p) for c, p in positions.items()}
        for c, p in snapshot_portfolio.items():
            p.setdefault('name', c)
            p.setdefault('peak_price', p.get('avg_price', 0))
            p.setdefault('entry_date', today)
            p.setdefault('is_scaled_out', False)
        snapshot = {
            'cash': snapshot_cash(effective_budget, invested_cost,
                                  real_deposit, pending_cost),
            'invested': invested_cost,
            'portfolio': snapshot_portfolio,
            'total_fees': 0, 'history': [effective_budget], 'daily_trades': [], 'peak_nav': effective_budget,
            'cooldown_codes': dict(ledger.get('cooldown_codes', {})),  # 손절 쿨다운 영속화
            'exec_path': 'program',  # 심이 진단 로그를 페이퍼와 분리하도록 알린다
        }
        # 예수금 상한이 실제로 깎았을 때만 남긴다 — 걸리지 않은 가드까지 매 사이클
        # 찍으면 로그에서 이 줄의 의미가 사라진다. 반대로 조용히 깎으면 "왜 덜 샀나"를
        # 사후에 알 수 없다(2026-09-01 심4-1이 그랬다).
        _by_budget = effective_budget - invested_cost
        if snapshot['cash'] < _by_budget:
            log(f"[Program] 예수금 상한 적용: 예산기준 {_by_budget:,.0f} → "
                f"{snapshot['cash']:,.0f} (D+2 {real_deposit:,} × {DEPOSIT_SAFETY_RATIO}"
                f"{f' − 미체결 {pending_cost:,.0f}' if pending_cost else ''})")
        # 이력 승계(현재 Sim1만 해당). 없으면 아무것도 안 넣는다 = 현행 동작.
        snapshot.update(_psych_carry(paper_state))

        # 9. 어댑터(실잔고 이중 방어 + 미체결 필터 포함) + 실행
        pending_codes = set(ledger.get('pending_orders') or {})
        orders = _make_adapter(sim, snapshot, today, real_holdings, pending_codes)
        # 반드시 _make_adapter 뒤: 어댑터가 sim.state를 실계좌 스냅샷으로 바꾼다.
        # 앞에 두면 페이퍼 포트폴리오 종목의 이력을 받아 실계좌 보유분이 빠진다(파리티 위반).
        # 보유가 없으면 공급할 것도, 공급자를 만들 이유도 없다.
        # 이력 공급 실패 정책은 페이퍼와 같은 함수 안에 있다(파리티).
        attach_holding_history(sim, sim_candidates, _holding_history.make_kis_provider,
                               log=log, log_error=log_error)
        sim.run(sim_candidates, current_prices=current_prices)
    except Exception as e:
        log_error(f'[Program] 주문 준비/심 실행 실패(무시하고 락 해제): {e}')
        _release_lock(ledger, ledger_sha, log)
        return

    # [턴 회계] 활성 전략 확정. Sim10이면 이번 run의 국면(하위 전략)이 스냅샷에 들어있다.
    # 전략이 바뀌었으면 직전 전략의 평가손익을 락인하고 기준가를 리셋한다(MTM).
    active_tag = sim_id
    try:
        active_tag = _resolve_active_tag(sim_id, snapshot)
        if turn:
            switch_tag(turn, positions, active_tag, current_prices)
    except Exception as e:
        log_error(f'[Program] 턴 태그 전환 실패(무시): {e}')

    if not orders:
        log(f'[Program] {sim_id}: 주문 없음')
        # 주문이 없어도 심은 고점·전략 플래그를 올렸다. 마감은 한 경로로만 한다.
        _finalize_ledger(ledger, positions, snapshot, sim_id, turn, now_kst,
                         log_error=log_error)
        # 주문은 없었어도 정산 결과(realized_pnl·pending 정리)가 이 기록에 실려 있다.
        _save_ledger_or_alert(ledger, ledger_sha, [], log, log_error)
        return sim_candidates, current_prices

    # 10. 안전 필터 + 집행
    from src.trade_executor import place_order_via_vercel, append_order_history
    executed = 0
    sell_filled = 0   # 매도는 시장가라 이 자리에서 즉시 체결로 본다(설계상 진실)
    buy_placed = 0    # 매수는 지정가라 여기선 접수일 뿐 — 체결은 settle_pending_orders가 확정
    failed_codes: set = set()
    placed: list = []  # 실제로 나간 주문 (code, side, qty) — 원장 기록 실패 알림의 대조 목록

    # 준비 단계(잔고 조회 → 정합 → 유니버스 보강 → 심 실행)에 쓴 시간. 정상은
    # 10초대지만(2026-08-07 실측 Stage 0.5 = 12.4초), KIS나 네이버가 느려지면
    # 이것만으로 주문 예산을 다 먹을 수 있다. 그러면 아래 루프가 첫 바퀴에서
    # 곧바로 끊겨 **매 사이클 체결 0건인데 로그는 정상으로 보이는** 상태가 된다.
    # 그건 조용한 정지이므로 따로 구분해 알린다.
    prep_sec = time.monotonic() - _lock_claimed_at
    log(f'[Program] 주문 준비 {prep_sec:.1f}초 / 예산 {_ORDER_LOOP_DEADLINE_SEC}초')
    if prep_sec > _ORDER_LOOP_DEADLINE_SEC:
        msg = (f'주문 준비에만 {prep_sec:.0f}초가 걸려 예산'
               f'({_ORDER_LOOP_DEADLINE_SEC}초)을 넘겼습니다. 이번 사이클은 주문을 '
               f'내지 않습니다({len(orders)}건 보류). 계속되면 매매가 사실상 멈춥니다 — '
               f'KIS/네이버 응답 지연을 확인하세요.')
        log_error(f'[Program] ⚠ {msg}')
        alerts.send_alert_once('program_prep_over_budget', msg, now_kst,
                               cooldown_min=60, log=log)

    for i, o in enumerate(orders):
        # 락 리스 데드라인 재확인 — KIS/Vercel이 느려져 이 런이 예상보다 오래 걸리면,
        # 리스 만료를 기다리지 않고 스스로 신규 주문을 멈춘다. 안 그러면 리스가
        # 만료된 줄 알고 들어온 다음 런과 동시에 주문을 내게 된다.
        if time.monotonic() - _lock_claimed_at > _ORDER_LOOP_DEADLINE_SEC:
            log(f"[Program] 주문 루프 데드라인 초과({_ORDER_LOOP_DEADLINE_SEC}초) — "
                f"신규 주문 중단, 나머지 {len(orders) - i}건 다음 사이클로")
            failed_codes.update(x['code'] for x in orders[i:])
            break
        # 주문 직전 kill-switch 재확인 (실행 중 OFF/심 변경 감지)
        cfg2 = _read_config_fresh(log)
        if not cfg2 or not cfg2.get('enabled') or cfg2.get('selected_sim') != sim_id:
            log('[Program] 실행 중 OFF/변경 감지 — 신규 주문 중단(kill-switch)')
            failed_codes.update(x['code'] for x in orders[i:])  # 미집행 주문은 의도-체결 불일치
            break
        code = o['code']; side = o['side']; qty = int(o['qty'])
        price = int(o['price'] or current_prices.get(code, 0) or 0)
        if qty <= 0:
            continue
        # 매도는 프로그램 원장 종목만(이중 방어)
        if side == 'sell' and code not in positions:
            log(f'[Program] SKIP sell {code} — 프로그램 미소유')
            continue
        # 정규장이 닫힌 뒤에는 신규 매수를 내지 않는다. 매도는 그대로 둔다.
        if side == 'buy' and not _buy_allowed(now_kst):
            log(f'[Program] SKIP buy {code} — 정규장 종료({MARKET_CLOSE_HHMM[0]}:'
                f'{MARKET_CLOSE_HHMM[1]:02d}) 이후 신규 매수 금지')
            continue

        # 판단가와 체결 시점 가격이 벌어졌으면 그 진입은 포기한다(매수 한정).
        # 후보 가격은 스크래퍼 스냅샷이라 주문 시점엔 10분 이상 묵어 있을 수 있다.
        # 지정가는 심 판단가로 건다 — 여기서 조회하는 live_px는 괴리 판정에만 쓰고
        # 주문가를 덮어쓰지 않는다. 덮어쓰면 "원하는 가격에만 산다"는 지정가의
        # 취지가 시장가와 다를 바 없어진다. 그래도 괴리가 너무 크면 체결 가능성이
        # 낮은 pending만 쌓여 그 종목의 다음 매수 기회를 막으므로 미리 포기한다.
        limit_price = price
        if side == 'buy':
            allowed, live_px, why = check_buy_drift(code, price, _price_quote)
            if not allowed:
                log(f'[Program] SKIP buy {code} — {why}')
                failed_codes.add(code)
                continue
        try:
            res = place_order_via_vercel(
                side, code, qty, limit_price if side == 'buy' else price,
                ord_type='limit' if side == 'buy' else 'market')
            if res.get('success'):
                if side == 'buy':
                    ordered = _ordered_qty(res, qty)
                    if ordered != qty:
                        log(f'[Program] 매수 수량 축소 {code} {qty}주 → {ordered}주 (미수 방지)')
                    qty = ordered
                placed.append((code, side, qty))
                odno = _extract_odno(res)
                if not odno:
                    # 추적 불가 = 정산도 취소도 못 한다. 사람 경로로 올린다.
                    # 반복될 수 있는 조건이라 쿨다운 있는 쪽을 쓴다.
                    alerts.send_alert_once(
                        f'odno_missing_{code}',
                        f'[Program] 주문번호 없음 — {side} {code} {qty}주 추적 불가',
                        now_kst,
                    )
                    log_error(f'[Program] odno 없음: {side} {code} — pending 등록 불가')
                if side == 'sell':
                    # 시장가라 즉시 반영한다. 반영하지 않으면 다음 사이클에 또 판다.
                    # price는 KIS 확정 체결가가 아닌 주문가 추정치 — 다음 사이클
                    # settle_pending_orders가 실측가로 차액을 정정한다.
                    pre_sell_snapshot = dict(positions[code]) if code in positions else {}
                    avg = pre_sell_snapshot.get('avg_price')
                    accrue_realized_pnl(ledger, positions, code, qty, price)
                    try:
                        if turn:
                            record_sell(turn, positions, code, qty, price)
                    except Exception as e:
                        log_error(f'[Program] 턴 체결 기록 실패(무시): {e}')
                    _apply_order_to_positions(positions, o, today)
                    if odno:
                        register_pending(ledger, code, odno, 'sell', qty, price,
                                         now_kst.isoformat(), avg_price=avg, tag=active_tag,
                                         snapshot=pre_sell_snapshot, log_error=log_error,
                                         name=o.get('name'))
                else:
                    # 매수는 원장에 넣지 않는다 — 체결 확인 후 다음 사이클
                    # (settle_pending_orders)에 들어간다. 여기서 넣으면 "주문 접수 =
                    # 체결"로 간주하던 옛 버그가 지정가에서 재발한다.
                    if odno:
                        register_pending(ledger, code, odno, 'buy', qty, limit_price,
                                         now_kst.isoformat(), tag=active_tag, log_error=log_error,
                                         name=o.get('name'))
                append_order_history({
                    'executed_at': now_kst.isoformat(), 'side': side, 'code': code,
                    'name': o.get('name', ''), 'qty': qty, 'price': price,
                    'status': 'executed' if side == 'sell' else 'pending',
                    'reason': f"[프로그램:{sim_id}] {o.get('reason', '')}",
                    'odno': odno,
                })
                executed += 1
                if side == 'sell':
                    sell_filled += 1
                    log(f"[Program] 체결: SELL {code} {qty}주 @ {price}"
                        f"{f' (odno={odno})' if odno else ''}")
                else:
                    buy_placed += 1
                    log(f"[Program] 지정가 주문 접수: BUY {code} {qty}주 @ {price}"
                        f"{f' (odno={odno})' if odno else ''} — 체결 확인 대기")
            else:
                failed_codes.add(code)
                log(f"[Program] 주문 거부 {code}: {res.get('error')}")
        except Exception as e:
            # 증권사 거절은 위 else 가지로 간다. 여기는 시스템 고장 전용이고,
            # 그동안 print 하나로 끝나 조용히 지나갔다(2026-09-10 감사).
            failed_codes.add(code)
            alerts.send_alert_once(
                f'order_failed_{code}',
                f'[Program] 주문 집행 실패(시스템) — {side} {code} {qty}주: {e}',
                now_kst)
            log_error(f'[Program] 주문 집행 실패 {code}: {e}')

    # 11. 원장 마감(플래그 머지는 체결 성공 종목만) + 저장 + 락 해제
    _finalize_ledger(ledger, positions, snapshot, sim_id, turn, now_kst,
                     failed_codes=failed_codes, log_error=log_error)

    # 좀비 방어: 기록 직전에 락이 아직 내 것인지 확인한다. 리스가 만료될 만큼 오래
    # 걸린 런은 그 사이 다른 런이 락을 회수해 같은 주문을 냈을 수 있다. 조용히
    # 넘어가면 중복 체결을 모른 채 지나가므로, 덮어쓰지 않고 크게 남긴다.
    current, current_sha = _read_ledger_fresh(log)
    if current is not None and not _lock_held_by(current, run_id):
        msg = (f"락을 빼앗겼습니다(내 run_id={run_id}, "
               f"현재={current.get('lock_run_id')}). 이 런의 결과를 덮어쓰지 않습니다 — "
               f"중복 체결 가능성이 있으니 KIS 체결 내역을 확인하세요. "
               f"주문 처리 {executed}/{len(orders)}건(매도체결 {sell_filled}·매수접수 {buy_placed}).")
        log_error(f'[Program] ⚠ {msg}')
        # 실제 돈이 두 번 나갔을 수 있는 유일한 신호다. log_error는 print라
        # Actions 로그에만 남는다 — 사람에게 직접 보낸다. 반복 억제는 걸지
        # 않는다: 체결 건마다 확인해야 할 사고다.
        alerts.send_alert(f'프로그램 매매 원장 락 상실\n\n{msg}', log)
        return sim_candidates, current_prices
    if current_sha:
        ledger_sha = current_sha
    _save_ledger_or_alert(ledger, ledger_sha, placed, log, log_error)
    # "체결"이라 부를 수 있는 건 매도(시장가, 이 자리에서 즉시)뿐이다. 매수는
    # 지정가라 여기선 접수일 뿐 — 체결 확정은 다음 사이클 settle_pending_orders가
    # 한다. 여기서 buy_placed까지 "체결"로 합쳐 세면(finding 3), 배포 후 관찰
    # 체크리스트가 보는 체결률이 실제 체결 실패를 가린 채 항상 건강해 보인다.
    log(f'[Program] 완료: 매도체결 {sell_filled}건, 매수주문접수 {buy_placed}건 '
        f'(전체 {executed}/{len(orders)}건 처리, sim={sim_id})')
    return sim_candidates, current_prices


# 매수 판단가 대비 허용 괴리(%). 초과하면 그 진입은 포기한다.
# 심의 진입 조건(모멘텀·ADX·기간수익률)은 판단 시점 가격으로 계산된 것이라,
# 그보다 크게 오른 가격에서는 근거가 성립하지 않는다. 2026-07-30 LG생활건강이
# 263,000 판단 → 303,000 체결(+15.2%)로 이 구멍을 드러냈다.
BUY_DRIFT_MAX_PCT = 2.0


def _price_quote(code: str) -> dict:
    """주문 직전 현재가 조회. 매번 새 인스턴스를 쓴다 — KISDataProvider의 캐시는
    인스턴스 단위(TTL 5분)라, 재사용하면 가드가 5분 묵은 값을 볼 수 있다."""
    from src.trade.kis_data_provider import KISDataProvider
    return KISDataProvider().get_price_quote(code)


def check_buy_drift(code: str, decided_price: float, quote_fn) -> tuple[bool, float | None, str]:
    """매수 직전 현재가를 재조회해 판단가와의 괴리를 검사한다.

    반환: (주문해도 되는가, 조회된 현재가 또는 None, 차단 사유)

    - 상승 괴리만 막는다. 판단가보다 싸진 것은 불리하지 않다.
    - 현재가를 못 받으면 막는다(fail-closed). 매수는 건너뛰어도 원금 손실이 없고
      다음 사이클에 기회가 다시 온다 — 괴리를 모르는 채 시장가로 던지는 쪽이 위험하다.
    - 매도에는 쓰지 않는다. 청산은 무조건 나가야 한다.
    """
    if not decided_price or decided_price <= 0:
        return True, None, ''          # 비교 기준이 없으면 가드를 걸지 않는다
    try:
        quote = quote_fn(code) or {}
        live = float(quote.get('price') or 0)
    except Exception as e:
        return False, None, f'현재가 조회 실패({e})'
    if live <= 0:
        return False, None, '현재가 조회 실패(값 없음)'

    drift_pct = (live - decided_price) / decided_price * 100
    if drift_pct > BUY_DRIFT_MAX_PCT:
        return False, live, (f'판단가 {decided_price:,.0f} → 현재가 {live:,.0f} '
                             f'괴리 +{drift_pct:.1f}% (상한 {BUY_DRIFT_MAX_PCT:.0f}%)')
    return True, live, ''


def reconcile_positions(ledger: dict, real_holdings: dict, today: str, log_error) -> dict:
    """원장 ↔ 실보유 정합. 실계좌에 없는 프로그램 포지션은 빼되, 뺐다는 사실을 남긴다.

    조용히 지우면 그 청산 손익이 realized_pnl에서 통째로 빠진다. realized_pnl은
    프로그램이 낸 매도가 체결될 때만 누적되기 때문이다. 2026-07-08에 진흥기업
    1,230주(매입원가 1,495,680원)와 비엘팜텍 72주(295,920원)가 그렇게 빠졌고,
    수동 매도가 대개 손절이라 손실만 빠지고 이익은 남아 수익률이 실제보다
    좋아 보였다.

    체결가는 우리 기록에 없으므로 손익을 만들어 채우지 않는다. 매입원가만 적고
    '미정산'으로 남긴 뒤, `settle_unreconciled_exits`가 KIS 확정 실현손익으로 닫는다.

    **`today`는 매도일이 아니라 발견일이다.** 둘은 프로그램이 멈춘 만큼 벌어진다
    — 태스커가 멈춰 있으면 수동 매도를 며칠 뒤에야 알아챈다.
    발견일 하나로 KIS에 물으면 0건이 나오므로, 정산이 쓸 **구간**을 함께 적는다:
    `since`(마지막으로 완주한 날) ~ `detected_on`. `last_run`은 런 끝에서야
    갱신되므로 여기서 읽는 값이 곧 직전 완주일이다. 없으면 적지 않는다 —
    모르는 값을 지어내면 정산이 엉뚱한 구간을 뒤진다.
    """
    prev = ledger.get('positions', {}) or {}
    kept = {c: dict(p) for c, p in prev.items() if c in real_holdings}
    since = str(ledger.get('last_run') or '')[:10]

    for code in prev:
        if code in kept:
            continue
        p = prev[code]
        qty = p.get('quantity', 0)
        avg = p.get('avg_price', 0)
        cost = round(float(avg) * float(qty), 2)
        rec = {
            'date': today, 'code': code, 'name': p.get('name', code),
            'quantity': qty, 'avg_price': avg, 'cost_basis': cost,
            'detected_on': today,
        }
        if _ymd(since):
            rec['since'] = since
        ledger.setdefault('unreconciled_exits', []).append(rec)
        log_error(f"[Program] 원장에서 사라진 포지션 {code}({p.get('name', '?')}) "
                  f"{qty}주 매입원가 {cost:,.0f}원 — 실계좌에 없음. 손익 미계상(수동 매도 추정)")
    return kept


def _ymd(value) -> str:
    """'2026-01-02' / '2026-01-02T09:05:00' / '20260102' → '20260102'. 못 읽으면 ''."""
    s = str(value or '')[:10].replace('-', '')
    return s if len(s) == 8 and s.isdigit() else ''


def _shift_ymd(ymd: str, days: int) -> str:
    return (datetime.strptime(ymd, '%Y%m%d') + timedelta(days=days)).strftime('%Y%m%d')


# `since`가 없는 옛 항목을 닫기 위한 되돌아보기 폭. 실제로 나흘 늦게 알아챈
# 사례가 있고, 태스커가 멈추면 그보다 길어질 수 있다.
EXIT_LOOKBACK_DAYS = 30


def settle_unreconciled_exits(ledger: dict, lookup_range=None, log=print,
                              log_error=print,
                              lookback_days: int = EXIT_LOOKBACK_DAYS,
                              orders=None) -> int:
    """미정산 청산분을 KIS 확정 실현손익으로 닫는다. 반환은 닫은 건수.

    `reconcile_positions`는 사라진 포지션을 **적기만** 했다. 체결가가 우리 기록에
    없다는 이유였는데(시장가 수동 매도는 history.json에 `price: 0`으로 박힌다),
    한투에는 있다 — TTTC8715R이 종목·매매일별 확정 실현손익을 준다. 같은 조회를
    `_sweep_stale_pending`이 이미 쓰고 있었고 여기만 연결이 없었다. 그래서
    그래서 수동 청산분이 `realized_pnl`에서 통째로 빠진 채 화면에 경고만 떠
    있었다.

    **날짜 하나로 묻지 않는다.** 원장이 적는 날짜는 매도일이 아니라 사라진 걸
    알아챈 날이다. 프로그램이 멈춰 있으면 둘이 벌어진다.
    `since`(직전 완주일)부터 발견일까지의 **구간**을 묻고, 옛 항목처럼 `since`가
    없으면 `lookback_days`만큼 되돌아본다.

    수량으로 맞춘다. 딱 맞는 한 건이면 그것이고, 아니면 구간 합이 맞을 때만
    받는다. 어느 쪽도 아니면 **고르지 않는다** — 틀린 정산은 미정산보다 나쁘다.
    조회 실패도, '그 구간에 매도 없음'도 닫지 않는다. 후자는 다른 이유로 사라진
    것(대체출고·합병 등)이라 0원으로 닫으면 없는 사실을 만든다.

    실현손익만 더한다. 턴 비용(`fees_realized`)은 건드리지 않는다 — 턴 회계는
    프로그램이 낸 주문의 것이고 이건 사람이 손으로 낸 매도다.
    """
    exits = ledger.get('unreconciled_exits') or []
    if not exits:
        return 0
    if lookup_range is None:
        from src.trade.realized_pnl import lookup_realized_pnl_range as lookup_range

    kept, settled = [], 0
    for e in exits:
        code = str(e.get('code') or '')
        try:
            want = int(e.get('quantity') or 0)
        except (TypeError, ValueError):
            want = 0
        to_d = _ymd(e.get('detected_on') or e.get('date'))
        if not code or want <= 0 or not to_d:
            kept.append(e)
            log_error(f"[Program] 미정산 항목을 읽을 수 없습니다 — 그대로 둡니다: {e}")
            continue
        from_d = _ymd(e.get('since')) or _shift_ymd(to_d, -lookback_days)

        # 우리 주문 기록이 매도일을 알고 있으면 그 하루만 묻는다. 계좌 전체를
        # 보는 조회에서 프로그램 매도까지 섞여 들어오는 것을 막는 유일한 방법이다.
        on = exit_date_from_orders(orders, code, want, from_d, to_d)
        if on:
            log(f"[Program] {code} 매도일을 주문 기록에서 특정했습니다: {on} "
                f"(구간 {from_d}~{to_d} 대신 그 하루만 조회)")
            from_d = to_d = on

        ok, rows = lookup_range(code, from_d, to_d)
        if not ok:
            kept.append(e)
            log_error(f"[Program] {code} 확정 실현손익 조회 실패({from_d}~{to_d}) "
                      f"— 미정산으로 둡니다(모르는 채로 확정하지 않습니다).")
            continue
        if not rows:
            kept.append(e)
            log_error(f"[Program] {code} {from_d}~{to_d} 구간에 매도 기록이 없습니다 "
                      f"— 매도가 아닌 사유로 사라졌을 수 있습니다. 사람이 봐야 합니다.")
            continue

        exact = [r for r in rows if r['qty'] == want]
        if len(exact) == 1:
            picked, amount = [exact[0]], exact[0]['amount']
        elif sum(r['qty'] for r in rows) == want:
            picked, amount = rows, sum(r['amount'] for r in rows)
        else:
            kept.append(e)
            log_error(
                f"[Program] {code} 수량이 맞는 매도를 특정하지 못했습니다 "
                f"(원장 {want}주 vs 조회 {[(r['date'], r['qty']) for r in rows]}) "
                f"— 미정산으로 둡니다.")
            continue

        ledger['realized_pnl'] = round(float(ledger.get('realized_pnl', 0)) + amount, 2)
        settled += 1
        when = '·'.join(r['date'] for r in picked)
        log(f"[Program] 미정산 청산 정산 완료 — {code}({e.get('name', code)}) "
            f"{want}주, 매도일 {when}, 확정 실현손익 {amount:,.0f}원 "
            f"(누적 {ledger['realized_pnl']:,.0f}원)")

    if kept:
        ledger['unreconciled_exits'] = kept
    else:
        ledger.pop('unreconciled_exits', None)
    return settled


_ORDER_HISTORY_PATH = 'history.json'


def load_order_history(log_error=print):
    """비공개 레포의 주문 기록(history.json). 못 읽으면 None.

    None이면 호출부는 구간 조회로 돌아간다 — 지금까지의 동작과 같으므로
    더 나빠지지 않는다. 다만 '기록이 없다'와 '못 읽었다'를 로그에서 가른다.
    """
    try:
        from src.trade import secret_store
        text, _sha = secret_store.fetch_text(_ORDER_HISTORY_PATH, log=log_error)
        if not text:
            return None
        data = json.loads(text)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get('data')
        return None
    except Exception as e:
        log_error(f'[Program] 주문 기록 조회 실패({type(e).__name__}: {e}) '
                  f'— 구간 조회로 진행합니다')
        return None


def exit_date_from_orders(orders, code: str, qty: int,
                          from_d: str, to_d: str) -> str:
    """우리 주문 기록에서 그 포지션을 뺀 매도의 날짜(YYYYMMDD). 못 찾으면 ''.

    한투 조회는 **계좌 전체**를 본다. 2026-11-23 첫 정산에서 세 건이 막힌 이유가
    이것이다 — 같은 수량 매도가 구간에 세 번 있었는데 앞의 둘은 프로그램이 낸
    매도였다(sim_risk 가치페어 타임스탑·손절). 수량만 보면 구분이 안 된다.

    **그런데 우리는 그 주문을 낼 때 이미 기록했다.** 프로그램 주문도 수동 주문도
    전부 `/api/trade/order`를 지나고 라우트가 history.json에 적는다. 날짜가
    특정되면 한투에 그 하루만 물으면 되고 모호함이 사라진다.

    찾는 것은 **프로그램이 내지 않은 매도**다. 프로그램 매도는 원장이 그 자리에서
    정산하므로 미정산으로 남지 않는다 — 미정산 항목은 정의상 그 밖의 사유로
    사라진 포지션이다.

    `origin`은 2026-11-24부터 적힌다. 없는 옛 기록은 창 안의 **마지막** 매도를
    쓴다. 원장이 발견 직전까지 들고 있었으므로 앞선 동일 수량 매도는 되산 뒤의
    다른 왕복이다.

    판단하지 못하면 ''를 준다 — 호출부는 그때 구간 조회로 돌아가고 fail-closed를
    유지한다. 여기서 틀린 날짜를 고르면 틀린 금액이 실주문 크기가 된다.
    """
    best = ''
    for r in (orders or []):
        if not isinstance(r, dict):
            continue
        if str(r.get('symbol') or '') != str(code):
            continue
        if str(r.get('action') or '').upper() != 'SELL':
            continue
        try:
            if int(r.get('qty') or 0) != int(qty):
                continue
        except (TypeError, ValueError):
            continue
        d = _ymd(r.get('time'))
        if not d or not (from_d <= d <= to_d):
            continue
        origin = r.get('origin')
        if origin == 'program':
            continue            # 원장이 이미 정산했다. 고르면 두 번 계상된다.
        if d > best:
            best = d
    return best


def settle_and_notify(ledger: dict, budget, now_kst, log=print, log_error=print,
                      settle=None, alerts_mod=None) -> int:
    """정산을 돌리고 **그 결과를 사람에게 보낸다.** 반환은 닫은 건수.

    정산은 `realized_pnl`을 바꾸고 그게 곧 `effective_budget`, 즉 다음 실주문
    크기다. 그런데 결과가 `print`로만 남았다 — 확인하려면 Actions 로그를 열거나
    대시보드를 봐야 하고, 09:00에 사람이 거기 없을 수 있다. 돈 관련 신호는
    src/alerts.py로 보낸다는 게 이 레포의 규칙이고 정산이 거기서 빠져 있었다.

    사유는 `log_error`를 가로채서 모은다 — 정산 함수의 반환형을 건드리지 않기
    위해서다(돈 계산 쪽은 손대지 않는다).

    여기서 예외를 올리지 않는다. 알림이 터져서 주문 경로가 죽으면 원래
    알리려던 문제보다 나쁘다.
    """
    _settle = settle or settle_unreconciled_exits
    _alerts = alerts_mod or alerts
    before = ledger.get('realized_pnl', 0)
    reasons = []
    orders = load_order_history(log_error)

    def _capture(msg):
        log_error(msg)
        reasons.append(msg)

    settled = 0
    try:
        settled = _settle(ledger, log=log, log_error=_capture, orders=orders)
    except Exception as e:
        log_error(f'[Program] 미정산 청산 정산 실패(무시하고 계속): {e}')

    try:
        if settled:
            _alerts.notify_program_settled(settled, before,
                                           ledger.get('realized_pnl', 0),
                                           budget, now_kst, log=log)
        left = len(ledger.get('unreconciled_exits') or [])
        if left:
            _alerts.notify_program_settle_failed(left, reasons, now_kst, log=log)
    except Exception as e:
        log_error(f'[Program] 정산 알림 발송 실패(무시하고 계속): {e}')

    return settled


def _apply_order_to_positions(positions: dict, o: dict, today: str) -> None:
    """체결된 주문을 프로그램 원장에 반영."""
    code = o['code']; qty = int(o['qty']); price = float(o['price'] or 0)
    if o['side'] == 'buy':
        if code in positions:
            p = positions[code]; oq = p['quantity']; op = p.get('avg_price', price); nq = oq + qty
            p['quantity'] = nq
            p['avg_price'] = ((oq * op) + qty * price) / nq if nq else price
            p['peak_price'] = max(p.get('peak_price', price), price)
        else:
            positions[code] = {'name': o.get('name', code), 'quantity': qty, 'avg_price': price,
                               'peak_price': price, 'entry_date': today, 'is_scaled_out': False}
    else:  # sell
        if code in positions:
            p = positions[code]
            p['quantity'] -= qty
            if p['quantity'] <= 0:
                del positions[code]
            else:
                p['is_scaled_out'] = True
