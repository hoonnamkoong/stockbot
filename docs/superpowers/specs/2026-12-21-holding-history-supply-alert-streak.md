# 보유 이력 공급 실패 알림에 연속 문턱을 단다

- 작성: 2026-12-21
- 상태: **구현됨**(2026-12-21, 사람 승인 받음). 아래 §3 설계대로 들어갔고 §5의
  테스트가 전부 붙었다. 남은 것은 **배포 후 검증 지점**(§5 마지막)뿐이다.
- 관련: `906d91661`(2026-12-17, 같은 부류의 선례) · `e7d1a5a94` · `ecbd7b0ac`

## 1. 문제

`hist_missing` 알림(`src/trade/holding_history.py`)에는 **지속성 문턱이 없다.**
한 사이클의 공급 실패 1건이 곧바로 `🚨 StockBot 장애`로 나간다.

### 실측(2026-12-21)

| 항목 | 값 |
|---|---|
| 발생 런 | `50737229196` (14:43:50 KST) |
| 사유 | `[KIS 거부] FHKST03010100 HTTP 500` × 1 |
| 범위 | 심4-3 1개 · 종목 1개(`000155`) · 사이클 1회 |
| 자가복구 | 2분 뒤 다음 런에서 `실패 0` |
| 장중 전체 빈도 | **120런 중 1런**(11:10~15:04 KST, 추가 히트 0건) |

`_get`은 HTTP 500을 **일부러 재시도하지 않는다**(`kis_data_provider.py:209-210`,
`core/net.py:229` — "서버가 대답한 것이고, 그걸 다시 던지면 유량제한만 키운다").
`get_daily_history`의 `fetch_failed`가 빈 결과를 캐시하지 않으므로 다음 사이클이
다시 조회해 복구한다. 즉 **설계대로 동작했고 설계대로 복구됐다.**

알림은 사실이되 범위가 한 사이클이다. 선례 커밋의 표현을 그대로 쓰면,
**거짓에 가까운 알림은 진짜 알림을 가린다.**

### 상류 게이트는 이미 올바르게 침묵했다

`alerts.notify_kis_refusals`(20시도·50% 문턱)는 이 TR에서 발화하지 않았다.
1건은 엔드포인트 사망이 아니기 때문이다. 즉 **"엔드포인트가 죽었다" 축은 이미
덮여 있고**, 비어 있는 것은 "공급 실패가 몇 사이클째 계속되는가" 축뿐이다.

## 2. 선례 — 새 장치를 만들지 않는다

나흘 전 `906d91661`이 똑같은 부류(한 런짜리 KIS 사고가 장애 알림을 울림)를
이미 닫았고, 그 방법은 **기존** `alerts.bump_outage_streak` + 문턱 상수였다
(`readiness.READINESS_ALERT_RUNS = 2`). 현재 사용자는 둘:

- `src/pipeline/readiness.py:90`
- `src/pipeline/workers/data_fetcher.py:319` (`field_outage`)

이 설계는 세 번째 사용자가 되는 것이고, 새 상태 파일·새 헬퍼를 만들지 않는다.

## 3. 설계

### 3.1 상태는 셋이다 — 둘로 접으면 안 된다

`bump_outage_streak(key, outage: bool)`은 `False`에 카운터를 **0으로 되돌린다.**
그래서 호출 여부를 다음 셋으로 가른다.

| 상태 | 조건 | 처리 |
|---|---|---|
| 장애 | 조회 ≥ 1 **그리고** 실패 ≥ 1 | `bump(True)` |
| 정상 | 조회 ≥ 1 **그리고** 실패 0 | `bump(False)` → 리셋 |
| **측정 불가** | 조회 0 (보유 없음, 또는 후보 이력이 전부 충분) | **호출하지 않는다** |

측정 불가를 '정상'으로 접으면 카운터가 매 런 리셋돼 문턱에 영원히 닿지 못한다 —
이 레포가 금지한 "조회 실패를 0으로 채우기"와 같은 부류의 잘못이다.

### 3.2 판정 지점은 사이클 에필로그 하나

`supply_holding_history`는 **심마다** 불린다. 오늘 사례가 보여주듯 성공한 심이
먼저 돌고 실패한 심이 나중에 온다(BullRide 성공 → BullTightStop 실패). 그래서
심 단위로는 판정할 수 없고, 프로세스가 끝난 뒤 집계로만 판정된다.

확인한 사실: `scripts/trade_loop.py` 한 프로세스가 **두 경로를 모두 품는다.**

```
trade_loop.py → run_trade_only_cycle (trading_cycle.py)
                 ├─ 심 루프        → trade_engine.py:790    → attach_holding_history
                 └─ run_program_trading → program_trader.py:1444 → attach_holding_history
```

`attach_holding_history` 호출자는 이 둘뿐이고(전수 grep), EOD(`run_eod_sims.py`)는
이 경로를 쓰지 않는다. 따라서 **에필로그 한 곳**이면 두 경로가 다 덮인다.

자리는 `trade_loop.py`의 `notify_kis_refusals` **바로 옆**이다. 그 자리가 이미
갖춘 성질이 그대로 필요하다:

- 런당 1회, 매매가 끝난 뒤
- `alerts.state_was_written()` **앞** — 여기서 상태를 쓰면 그 런의 배포 목록에
  `alert_dedup.json`이 들어간다. 뒤에 두면 카운터가 db-data에 안 올라가고
  다음 런이 백지에서 다시 센다([[alert-cooldown-needs-persisted-state]])
- `try/except`로 감싸 알림 경로 실패가 매매로 올라오지 않는다

### 3.3 변경 목록

1. `src/trade/holding_history.py`
   - 모듈 누적기 `_supply_fetched: int` · `_supply_failed: set[str]` 추가
   - `supply_holding_history`: 발송 대신 누적만 한다
   - 신규 `finalize_supply_alert(*, now, log)`:
     - 조회 0이면 한 줄 남기고 반환(카운터 미접촉)
     - `streak = alerts.bump_outage_streak('hist_supply', bool(failed))`
     - `failed and streak >= SUPPLY_ALERT_RUNS` → `send_alert_once` (본문은 현행 +
       "연속 N런째")
     - `failed and streak < SUPPLY_ALERT_RUNS` → **억제했다는 사실을 로그에 남긴다**
       (선례가 요구: 안 보낸 것과 안 돈 것이 같은 모양이면 안 된다)
   - `SUPPLY_ALERT_RUNS = 2` (선례와 같은 값)
   - `_alert_attempted`는 `finalize`가 프로세스당 1회이므로 역할이 흡수된다
2. `scripts/trade_loop.py` — 에필로그에서 `finalize_supply_alert` 호출

### 3.4 남는 위험과 그 가드

**fail-open.** 에필로그 호출이 빠지면 알림이 **영영** 안 나간다. 지금보다 나쁘다.
손목록으로 막지 않는다([[hand-list-failed-three-times]]) — 호출자가 둘뿐이므로
**AST 가드 테스트**로 "`attach_holding_history`를 부르는 모듈이 있는 프로세스는
`finalize_supply_alert`를 부른다"를 고정하고, `assert` 대상이 0건이 되는 구멍을
`assert files`로 막는다.

**카운터 지연.** db-data 왕복에서 카운터가 밀릴 수 있다. `bump_outage_streak`
docstring이 이미 답한다 — 밀리면 **덜 울리는 쪽으로** 틀린다(지속 장애는 다음
런이 다시 세므로 늦어질 뿐 사라지지 않는다). 받아들인다.

**장 마지막 사이클.** 15:28 사이클에서 실패가 시작되면 다음 런이 없어 문턱에
닿지 못한 채 하루가 끝난다. 이는 설계상 수용한다 — 그 시점의 1사이클 결손은
다음 거래일 09:00에 다시 평가되고, 피해는 그 사이클의 ATR 손절 1회뿐이다.

## 4. 기각한 대안

| 안 | 기각 사유 |
|---|---|
| HTTP 5xx 1회 재시도 | 레포의 명시적 정책 2곳(`kis_data_provider.py:209`, `core/net.py:229`)을 뒤집고, `_get`을 타는 **모든** 돈 경로 호출에 영향을 준다. 편익은 2분 blip 1건/120런, 비용은 전수에 걸리는 유량 증가 — [[mechanical-cost-vs-probabilistic-benefit]] |
| 같은 런 안에서 재시도 | 선례가 같은 이유로 기각했다. 다만 오늘 사례는 선례와 달리 재시도가 통했을 **가능성**은 있다(같은 런의 다른 심은 정상 응답). 그래도 위 행과 같은 비용 구조라 기각 |
| 쿨다운만 늘리기(60분 → 하루) | 지속 장애의 첫 발화까지 같이 늦춘다. 축이 다르다 |
| 알림 제거 | 2026-12-03·12-21 모두 이 알림이 유일한 발견 경로였다 |

## 5. 검증

- 신규 테스트
  - 측정 불가(조회 0)는 카운터를 건드리지 않는다
  - 1런째 실패는 발송하지 않고 **억제 로그를 남긴다**
  - 2런째 연속 실패는 발송한다
  - 중간에 정상 런이 끼면 카운터가 0으로 돌아간다
  - AST 가드: 에필로그가 `finalize_supply_alert`를 부른다
- 기존 스위트 전수(`pytest -q`) + 돈 경로 커버리지 가드
- **배포 후 검증 지점**: 다음 공급 실패 발생 시 (a) 1런째 억제 로그가 찍히는가,
  (b) `alert_dedup.json`의 `outage_streak.hist_supply`가 db-data에 올라가는가

## 6. 사람 승인이 필요한 이유

`src/trade/holding_history.py`는 `scripts/money_paths.py`가 보는 돈 경로
(`program_trader`)가 직접 쓰는 파일이다. 프로젝트 규칙상 **병합 전 사람 판정**
대상이다. 승인은 2026-12-21에 받았다.

## 7. 구현 중 설계에 더해진 것

- **바퀴(turn)와 런을 가르는 축.** `trade_loop`는 한 프로세스에서 `while True`로
  바퀴를 최대 2회 돈다(`LOOP_BUDGET_SEC`). 에필로그가 그 루프 **밖**이라 판정은
  런당 1회지만, 누군가 루프 안으로 옮기면 **한 런이 혼자 연속 문턱을 넘어** 이
  작업 전체가 무력화된다. 그래서 `_finalized` 플래그로 프로세스당 1회를 고정하고,
  테스트가 발송 수뿐 아니라 **카운터 증가 횟수**까지 센다.
- **conftest의 전역 픽스처.** `tests/conftest.py`에 `_alert_attempted`를 매 테스트
  초기화하는 autouse 픽스처가 있었다(코드 전수 grep으로 발견). 새 집계 셋으로
  갈았다. `_supply_failed`는 리스트라 `clear()`가 아니라 **새 리스트로 교체**해야
  monkeypatch가 테스트 끝에 원본을 되돌릴 수 있다.
- **문구에 '지속' 줄 추가.** 알림을 받은 사람이 "몇 런째인가"를 바로 알아야
  억제가 돌고 있다는 사실과 지속 장애를 구분한다.
