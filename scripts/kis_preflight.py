# -*- coding: utf-8 -*-
"""이 러너가 KIS에 닿는지 먼저 보고, 못 닿으면 새 런(=새 러너)에 넘긴다.

    python3 scripts/kis_preflight.py | tee -a "$GITHUB_OUTPUT"

2026-12-15부터 일부 러너가 KIS에 TCP 연결조차 못 한다(12-15~24 AWS 39/132,
Azure 5/646). 같은 순간 다른 러너는 정상이라 KIS 장애가 아니고, 실패한 런에서는
재시도가 회복된 적이 없다. 그런 런은 잔고 조회에서 막혀 **손절·매도까지** 그
사이클을 통째로 건너뛰므로, 기다리지 않고 러너를 바꾼다.

토큰 갱신(token_refresh.yml)과 장중 수집(premarket_data.yml)도 쓴다. 어느
워크플로를 다시 깨울지는 env WORKFLOW_FILE이 정한다(없으면 trading.yml).

넘기지 못하면(상한 도달·dispatch 실패·횟수 불명) **예전 동작 그대로** 매매 루프로
간다. 이 점검이 매매를 멈추는 새 이유가 되면 안 된다.

pip install 앞에서 돌므로 표준 라이브러리만 쓴다. stdout은 GITHUB_OUTPUT으로 가고
사람이 읽을 로그는 stderr로 낸다.
"""
import os
import socket
import sys
import time
from urllib import request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from scripts import gh_dispatch  # noqa: E402

KIS_ADDR = ('openapi.koreainvestment.com', 9443)
ATTEMPTS = 3
TIMEOUT_SEC = 3
# 트리거 하나가 만드는 추가 런의 상한. 없으면 KIS 장애 때 런이 끝없이 꼬리를 문다.
MAX_RETRY = 2


def _log(msg):
    print(msg, file=sys.stderr, flush=True)


def kis_reachable(connect=socket.create_connection, sleep=time.sleep, log=_log) -> bool:
    for i in range(1, ATTEMPTS + 1):
        try:
            connect(KIS_ADDR, timeout=TIMEOUT_SEC).close()
            return True
        except OSError as e:
            log(f'[Preflight] KIS 연결 실패 {i}/{ATTEMPTS}: {type(e).__name__}: {e}')
            if i < ATTEMPTS:
                sleep(1)
    return False


def egress_ip(opener=request.urlopen) -> str:
    """러너의 출발 IP. 성공 런도 남겨야 IP별로 갈리는지 비교할 수 있다."""
    try:
        with opener('https://checkip.amazonaws.com', timeout=3) as res:
            return res.read(64).decode().strip()
    except Exception:
        return '확인 못 함'


def decide(retry: str, force_run: str, probe=kis_reachable,
           dispatch=gh_dispatch.dispatch, log=_log, workflow: str = 'trading.yml') -> bool:
    """새 런에 넘겼으면 True. False면 이 런이 원래 할 일을 진행한다."""
    if probe():
        log('[Preflight] KIS 연결 정상')
        return False
    retry = (retry or '0').strip()
    if not retry.isdecimal() or int(retry) >= MAX_RETRY:
        log(f'[Preflight] KIS 연결 불가, 재배정 상한(재시도={retry}/{MAX_RETRY}) — 이 런에서 진행한다')
        return False
    n = int(retry) + 1
    # 워크플로가 선언하지 않은 입력을 보내면 GitHub이 422로 거부한다.
    inputs = {'kis_retry': str(n)}
    if workflow == 'trading.yml':
        inputs['force_run'] = force_run or 'false'
    elif workflow == 'premarket_data.yml':
        inputs['intraday_only'] = 'true'   # 앞 잡(collect, 10분+)을 다시 돌리지 않는다
    if not dispatch(workflow, log=log, inputs=inputs):
        log('[Preflight] 새 런 요청 실패 — 이 런에서 진행한다')
        return False
    log(f'[Preflight] KIS 연결 불가 — 새 러너로 넘긴다({n}/{MAX_RETRY})')
    return True


if __name__ == '__main__':
    _log(f'[Preflight] 출발 IP: {egress_ip()}')
    handoff = decide(os.environ.get('KIS_RETRY', ''), os.environ.get('FORCE_RUN', ''),
                     workflow=os.environ.get('WORKFLOW_FILE') or 'trading.yml')
    print(f'handoff={"true" if handoff else "false"}')
