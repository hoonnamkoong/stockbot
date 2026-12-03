"""KIS 실시간(웹소켓)을 적재한다 — 프리마켓과 장중, 둘 다.

왜 필요한가 (2026-08-16 실측): 급등의 수익은 **전부 갭에 있다.** 개장 전 뉴스가
평소 대비 4배로 터지면 갭이 +1.30%로 벌어지고(평소 +0.17%) 시가→종가는 −0.79%다.
즉 뉴스는 급등을 예측하지만(적중 11.2% vs 기저 4.8%) **시가에 사면 이미 늦다.**

갭이 만들어지는 과정을 볼 수 있는 유일한 창이 NXT 프리마켓(08:00~08:50)이다.
그런데 **NXT는 REST 과거 조회가 없다** — `FID_COND_MRKT_DIV_CODE=NX`는 0을 준다.
웹소켓 실시간만 존재한다. **지금부터 적재하지 않으면 영원히 검증할 수 없다.**
(분봉 TR을 4개월간 몰라 심1 검증이 막혔던 것과 같은 구조다.)

## 설계 원칙

- **원본 페이로드를 그대로 남긴다.** 필드 매핑이 틀려도 나중에 복구할 수 있다.
  2026-08-16에 분봉 날짜 필드를 안 읽어 결론 4건을 폐기했다. 같은 실수를 반복하지 않는다.
- **줄마다 flush.** 중간에 죽어도 받은 만큼은 남는다.
- 구독은 KIS 한도(약 41건) 안에서. 기본 30종목 — 급증배수 상위 30이 신호의 92%를 덮는다.

사용:
    # 유니버스를 직접 주고
    PYTHONPATH=. python scripts/collect_nxt_premarket.py --universe out/univ.csv --until 0850

    # 일봉에서 전일 거래대금 급증배수 상위 30을 자동 선정
    PYTHONPATH=. python scripts/collect_nxt_premarket.py --daily output/research/daily400.csv --top 30

## 왜 호가까지 받는가 (2026-08-17 실측)

편향 없는 전수 표본(15거래일 × 394종목)에서 **거래대금·가격만으로는 "계속 갈 관심"과
"곧 식을 관심"이 구분되지 않는다.** 관심 속도 상위 N을 실시간으로 뽑아 상승 중인
것만 골라도 이후 30분이 −0.74~+0.04%로, 24개 조합 전부 수수료를 못 넘었다.
청산 규칙 13종을 붙여도 전부 음수였다.

거래대금은 **이미 체결된 것**(과거)이다. 호가 잔량은 **아직 체결 안 된 매수 의사**
(미래)이고, 체결강도는 그 체결이 매수 호가에서 났는지 매도 호가에서 났는지를 가른다.
셋 다 "이미 가격에 반영됨"의 바깥에 있는 정보다. 그리고 **전부 과거가 없다.**

TR:
    H0STCNT0  KRX 실시간 체결       H0NXCNT0  NXT 실시간 체결
    H0STASP0  KRX 실시간 호가       H0NXASP0  NXT 실시간 호가
    H0NXPGM0  NXT 실시간 프로그램매매

⚠ 구독 한도는 **TR×종목 총합**이 약 41건이다. TR 2개면 종목은 20개까지.
"""
import argparse
import asyncio
import csv
import datetime as dt
import json
import os
import statistics as st
import sys
import time

import requests
import websockets

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from src.trade.auth import get_base_url, load_env  # noqa: E402

WS_URL = 'ws://ops.koreainvestment.com:21000'
MAX_SUBSCRIBE = 40          # KIS 웹소켓 구독 한도(약 41건). 여유를 둔다.
MAX_DROPS = 10              # 연속 절단 상한. KIS가 계속 거절하면 무한재시도가 된다.
RECONNECT_WAIT_SEC = 2
# 구독 요청 간격. 0.05초(초당 20건)였던 2026-09-11에 40건 중 3건만 받아들여졌다 —
# 앱키 재발급 다음 첫 거래일이었다. 신규 앱키 유량 제한(초당 3건) 아래에서도
# 전부 들어가는 간격이고, 한도 40건을 다 보내는 데 16초다.
SUBSCRIBE_GAP_SEC = 0.4


def approval_key():
    load_env()
    r = requests.post(f'{get_base_url()}/oauth2/Approval',
                      headers={'content-type': 'application/json'},
                      data=json.dumps({'grant_type': 'client_credentials',
                                       'appkey': os.environ['KIS_APP_KEY'].strip(),
                                       'secretkey': os.environ['KIS_APP_SECRET'].strip()}),
                      timeout=10)
    r.raise_for_status()
    key = r.json().get('approval_key')
    if not key:
        raise RuntimeError(f'승인키 발급 실패: {r.text[:200]}')
    return key


def top_by_surge(daily_csv, top, lookback=20, today=None):
    """전일 종가 기준 거래대금 급증배수 상위 N. 장 마감 후에 확정되는 값이다.

    **오늘 행은 뺀다.** 이 CSV는 `fetch_kis_history.py daily --to $(date +%Y%m%d)`가
    만들어 오늘 행을 포함하는데, 그걸 분자로 쓰면 두 가지가 깨진다(2026-09-04 실측):

    - 개장 전(07:20·07:46 KST)에는 오늘 amount가 0이라 모든 종목이 아래
      `amts[-1] <= 0`에 걸린다 → 빈 유니버스 → premarket_data.yml이 exit 1.
      그 시각대 런이 매일 두 번 실패했다.
    - 개장 직후(09:00 KST)에는 0이 아니지만 **진행 중인 세션**이다. 45초치
      거래대금을 20일 평균으로 나눈 값이 순위가 된다. 실패하지 않아서 더
      오래 갔다 — 09-04 배포분에서 상위 5 중 전일 기준과 겹치는 건 1종목뿐이었다.

    시각은 이 파일의 다른 판정들과 같이 로컬시계(워크플로가 TZ=Asia/Seoul)를 쓴다.
    """
    if today is None:
        today = dt.date.today().strftime('%Y%m%d')
    by = {}
    with open(daily_csv, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            if r['date'] >= today:
                continue
            by.setdefault(r['code'], []).append(r)
    out = []
    for code, rows in by.items():
        rows.sort(key=lambda x: x['date'])
        amts = [float(x['amount'] or 0) for x in rows]
        if len(amts) < lookback + 1 or amts[-1] <= 0:
            continue
        hist = [a for a in amts[-lookback - 1:-1] if a > 0]
        if not hist:
            continue
        out.append((amts[-1] / st.mean(hist), code, rows[-1].get('name', '')))
    out.sort(reverse=True)
    return [(c, n) for _, c, n in out[:top]]


def read_universe(path):
    with open(path, encoding='utf-8-sig') as f:
        return [(r['code'], r.get('name', '')) for r in csv.DictReader(f)]


async def collect(codes, tr_ids, out_path, until_hhmm, key):
    names = dict(codes)
    fields = ['recv_at', 'tr_id', 'code', 'raw']
    exists = os.path.exists(out_path)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    f = open(out_path, 'a', encoding='utf-8-sig', newline='')
    w = csv.DictWriter(f, fieldnames=fields)
    if not exists:
        w.writeheader()

    n = 0
    drops = 0
    subs_ok = subs_ng = 0
    try:
        # 끊기면 다시 붙는다. 예전에는 `async with` 하나뿐이라 KIS가 소켓을 한 번만
        # 닫아도(ConnectionClosedError) 예외가 main까지 올라가 잡이 죽었고, 그러면
        # 뒤의 커밋 스텝이 skip돼 **그때까지 모은 데이터가 통째로 배포되지 않았다.**
        # 장중 세션은 2.5시간짜리라 한 번의 절단이 그날 전체를 날렸다
        # (2026-09-03 intraday 실패).
        while should_reconnect(dt.datetime.now().strftime('%H%M'), until_hhmm, drops):
            try:
                async with websockets.connect(WS_URL, ping_interval=None,
                                              open_timeout=15) as ws:
                    for tr_id in tr_ids:
                        for code, _ in codes:
                            await ws.send(json.dumps({
                                'header': {'approval_key': key, 'custtype': 'P',
                                           'tr_type': '1', 'content-type': 'utf-8'},
                                'body': {'input': {'tr_id': tr_id, 'tr_key': code}}}))
                            await asyncio.sleep(SUBSCRIBE_GAP_SEC)
                    print(f'{len(codes)}종목 × {len(tr_ids)}TR = '
                          f'{len(codes)*len(tr_ids)}건 구독 '
                          f'({",".join(tr_ids)}). {until_hhmm}까지 수신.', flush=True)

                    while True:
                        now = dt.datetime.now().strftime('%H%M')
                        if now >= until_hhmm:
                            print(f'{until_hhmm} 도달 — 종료', flush=True)
                            break
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=30)
                        except asyncio.TimeoutError:
                            continue

                        if msg.startswith('{'):        # 구독 응답/PINGPONG
                            d = json.loads(msg)
                            body = d.get('body') or {}
                            if body.get('msg1'):
                                # 성공만 조용히 센다. 예전 필터는 'SUBSCRIBE'가 든 응답을
                                # 전부 숨겨 "MAX SUBSCRIBE OVER"까지 삼켰다(2026-09-11).
                                if is_subscribe_success(body):
                                    subs_ok += 1
                                else:
                                    subs_ng += 1
                                    hdr = d.get('header') or {}
                                    print('  [응답]', hdr.get('tr_id', ''), hdr.get('tr_key', ''),
                                          body.get('msg1'), flush=True)
                            if (d.get('header') or {}).get('tr_id') == 'PINGPONG':
                                await ws.pong(msg)
                            continue

                        # 실시간: 암호화플래그|TR|건수|본문(^구분, 건수만큼 반복)
                        parts = msg.split('|')
                        if len(parts) < 4:
                            continue
                        body = parts[3]
                        code = body.split('^')[0] if '^' in body else ''
                        w.writerow(dict(recv_at=dt.datetime.now().isoformat(timespec='seconds'),
                                        tr_id=parts[1], code=code, raw=body))
                        n += 1
                        if n % 200 == 0:
                            f.flush()
                            print(f'  {n}건 수신', flush=True)
            except (websockets.exceptions.WebSocketException, OSError) as e:
                drops += 1
                f.flush()      # 받은 데까지는 남긴다
                print(f'  [재접속] 연결이 끊겼다({type(e).__name__}: {e}) — '
                      f'{drops}회째, 창이 남아 있으면 다시 붙는다', flush=True)
                await asyncio.sleep(RECONNECT_WAIT_SEC)
        if drops >= MAX_DROPS:
            print(f'  [재접속] 상한 {MAX_DROPS}회 도달 — 수신을 접는다', flush=True)
    finally:
        f.flush()
        f.close()
        print(f'구독 응답: 성공 {subs_ok} / 거부 {subs_ng} '
              f'(접속당 요청 {len(codes) * len(tr_ids)}건)', flush=True)
        print(f'총 {n}건 저장 → {out_path}'
              + (f' (재접속 {drops}회)' if drops else ''), flush=True)


def should_reconnect(now_hhmm: str, until_hhmm: str, drops: int,
                     max_drops: int = MAX_DROPS) -> bool:
    """끊긴 뒤 다시 붙을까. 창이 남아 있고 연속 절단이 상한 아래면 붙는다.

    창 판정과 같은 이유로 순수 함수다 — 이 판정이 async 루프 안에 묻혀 있으면
    아무도 테스트하지 않고, 그러면 도달 불가가 돼도 아무도 모른다(window_state).

    상한이 필요한 이유: KIS가 승인키 만료 등으로 계속 거절하면 창이 닫힐 때까지
    2초마다 재시도하는 바쁜 루프가 된다.
    """
    return now_hhmm < until_hhmm and drops < max_drops


def is_subscribe_success(body: dict) -> bool:
    """구독 응답이 성공인가. 문구는 실측값이다(2026-08-16, TR 3종 모두 이 문구).

    'SUBSCRIBE'가 들어 있는지로 보면 안 된다 — 거부 응답("MAX SUBSCRIBE OVER",
    "ALREADY IN SUBSCRIBE")에도 같은 단어가 들어 있다.
    """
    return body.get('msg1') == 'SUBSCRIBE SUCCESS'


# 창이 이 분(分)보다 멀면 기다리지 않는다.
#
# 2026-09-03에 창의 **지난 쪽**('past')은 막았는데 **앞선 쪽**('wait')에는 상한이
# 없었다. 2026-12-02, 12-01 22:20 UTC cron이 19시간 늦게 12-02 17:36 UTC
# (= 02:36 KST)에 배달됐고, 08:00 창까지 5시간 24분을 기다리다 잡의
# timeout-minutes: 120에 잘렸다(런 46933960778). 그 타임아웃은 `cancelled`로
# 보고되므로 실패 알림이 "실패"로 번역하고, 같은 이유로 `failure()` 조건은
# 이 고장을 못 잡는다.
#
# 60분인 이유: 정상 경로는 cron '20 22 * * 0-4'(= 07:20 KST)가 08:00을 기다리는
# **40분**이다. 60분은 거기에 20분 지터를 준다. 그보다 먼 런은 잘못 배달된
# cron이고, NXT는 제 시각에 오는 태스커 dispatch 런이 받는다.
MAX_WAIT_MIN = 60


def _minutes_until(now_hhmm: str, start_hhmm: str) -> int:
    """같은 날 기준 분 차이. 호출부에서 now < start가 보장된다."""
    def m(v):
        return int(v[:2]) * 60 + int(v[2:])
    return m(start_hhmm) - m(now_hhmm)


def window_state(now_hhmm: str, start_hhmm: str, until_hhmm: str,
                 max_wait_min: int = MAX_WAIT_MIN) -> str:
    """수집 창 판정: 'past'(이미 끝남) | 'too_early'(상한 초과) |
    'wait'(시작 전) | 'go'(창 안).

    이 판정이 대기 루프 **안**에 있던 탓에, 시작 시각을 이미 지나 깨어난 런에서는
    한 번도 실행되지 않았다. GitHub cron이 몇 시간씩 미는 이 레포에서 그건
    예외가 아니라 기본 경로였다 — 창이 닫힌 뒤 NXT 웹소켓에 붙고, KIS가 소켓을
    닫고(ConnectionClosedError), 잡이 죽고, 그때마다 사람을 불렀다
    (2026-08-17~09-02, premarket_data가 거의 매일 실패).

    순수 함수로 뺀 이유: 이 판정이 argparse와 sleep 루프 안에 섞여 있어 아무도
    테스트하지 않았다. 그래서 도달 불가가 된 것도 아무도 몰랐다.
    """
    if now_hhmm >= until_hhmm:
        return 'past'
    if start_hhmm and now_hhmm < start_hhmm:
        # 기다리는 것과 기다릴 수 없는 것은 다른 판정이다. 합치면 늦게 배달된
        # cron이 도달 불가한 창을 붙잡고 잡 타임아웃까지 간다.
        if max_wait_min is not None and _minutes_until(now_hhmm, start_hhmm) > max_wait_min:
            return 'too_early'
        return 'wait'
    return 'go'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--universe', help='code[,name] CSV. 없으면 --daily에서 자동 선정')
    ap.add_argument('--daily', default='output/research/daily400.csv')
    ap.add_argument('--top', type=int, default=30, help='급증배수 상위 N종목')
    ap.add_argument('--tr', default='H0NXCNT0', help='콤마로 여러 개. 예: H0STCNT0,H0STASP0')
    ap.add_argument('--start', default='', help='이 시각(HHMM)까지 대기 후 시작. '
                                                'GitHub cron은 발화가 밀리므로 일찍 깨워 여기서 맞춘다')
    ap.add_argument('--until', default='0850', help='이 시각(HHMM)까지 수신')
    ap.add_argument('-o', '--out', default='')
    a = ap.parse_args()

    # 창 판정이 먼저다. 유니버스 판정을 앞에 두면 창이 닫힌 뒤 깨어난 런이
    # 빈 유니버스로 exit 1을 내면서, 정작 할 일이 없는데 사람을 부른다 —
    # 창 가드(2026-09-03)가 그 경로에서 무력해진다.
    state = window_state(dt.datetime.now().strftime('%H%M'), a.start, a.until)
    if state == 'too_early':
        # 'past'와 같은 이유로 exit 0이다 — 실패가 아니라 '할 일이 없음'이고,
        # 사람이 할 수 있는 일도 없다. 판정을 로그에 남긴다(스킵과 미발화는
        # 로그가 없으면 같은 모양이다).
        print(f'{a.start} 창이 '
              f'{_minutes_until(dt.datetime.now().strftime("%H%M"), a.start)}분 뒤 — '
              f'{MAX_WAIT_MIN}분을 넘어 기다리지 않고 종료 '
              f'(현재 {dt.datetime.now().strftime("%H%M")}). '
              f'늦게 배달된 cron이다 — NXT는 제 시각 dispatch 런이 받는다', flush=True)
        return 0
    if state == 'past':
        # 실패가 아니라 '할 일이 없음'이다. exit 1로 죽이면 cron이 밀린 날마다
        # 사람을 부르는데, 정작 사람이 할 수 있는 일이 없다. 대신 판정을 로그에
        # 남기고, "데이터가 안 나왔다"는 config/data_freshness.yaml의 신선도
        # 감사가 따로 잡는다 — 실패 알림과 결손 감지는 다른 신호다.
        print(f'이미 {a.until} 이후 — 수집 없이 종료 '
              f'(현재 {dt.datetime.now().strftime("%H%M")})', flush=True)
        return 0
    if state == 'wait':
        while window_state(dt.datetime.now().strftime('%H%M'),
                           a.start, a.until) == 'wait':
            time.sleep(10)
        print(f'{a.start} 도달 — 수집 시작', flush=True)

    codes = read_universe(a.universe) if a.universe else top_by_surge(a.daily, a.top)
    if not codes:
        print('유니버스가 비었다', file=sys.stderr)
        return 1
    tr_ids = [t.strip() for t in a.tr.split(',') if t.strip()]
    # 한도는 TR×종목 총합이다. TR을 늘리면 종목을 줄여야 한다.
    codes = codes[:max(1, MAX_SUBSCRIBE // len(tr_ids))]
    print('유니버스:', ', '.join(f'{n or c}' for c, n in codes[:10]),
          f'… (총 {len(codes)})')

    out = a.out or os.path.join('data', f'rt_{tr_ids[0]}_{dt.date.today():%Y%m%d}.csv')
    asyncio.run(collect(codes, tr_ids, out, a.until, approval_key()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
