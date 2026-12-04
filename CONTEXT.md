# stockbot — 시스템 블루프린트

> **이 문서의 용도.** 코드를 고치기 전에 "이 시스템이 어떻게 생겼는지"를 먼저 잡는 지도다.
> 줄 단위 해설이 아니라 **모듈·경로·워크플로 단위**로 적는다. 코드 옆에 두는 이유는
> 코드와 같이 갱신되고 PR에서 리뷰되게 하기 위한 것이다 — 이 레포의 기존 문서들이
> 3~8개월 낡은 이유가 코드와 떨어져 있어서였다.

**기준: `e44063c77` (2026-12-02)**

## 증거 등급 — 이 문서를 믿는 방법

이 문서의 모든 주장에는 등급이 붙어 있다. **등급 없는 단정은 이 문서에 없다.**

| 표시 | 뜻 |
|---|---|
| ✅ | 두 독립 경로에서 확인됐거나, 조사자가 직접 명령을 돌려 확인 |
| ◐ | 한 경로에서만 확인. 근거(`파일:줄`)는 있으나 교차 검증 없음 |
| ⚠ | **미확인.** 추론이거나, 근거가 간접적이거나, 확인할 방법이 막혀 있었음 |

마지막 절([§10](#10-이-문서가-못-본-것))에 **이 문서가 못 본 것**을 적어 둔다. 비워 두지 말 것.
블루프린트의 목적은 "다 안다"가 아니라 **"무엇을 안 봤는지 알 수 있는 상태"**다.

### ⚠ 낡은 문서 경고

`docs/DEFINITIVE_PROJECT_BLUEPRINT.md`, `docs/ultimate_project_blueprint.md`,
`docs/ARCHITECTURE_V8.4.md`는 **2026-04-08 기준(8개월 전)이고 현행 시스템이 아니다.**
첫 문서는 "100% 명문화 / 제3의 개발자가 동일하게 재구축할 수 있음을 보증"이라고
선언하지만, 그 내용(Vercel이 KIS와 직결, 종목 70개, `gemini_portfolio.json`이 SSOT,
익절 20%/손절 −7%)은 지금 코드와 다르다. **그 문서들을 근거로 쓰지 말 것.**

---

## 0. 한 장 요약

```mermaid
flowchart LR
    Phone["📱 태스커(폰)<br/>2분마다"]
    Vercel["Vercel · Next.js<br/>라우트 26개"]
    Actions["GitHub Actions<br/>워크플로 16개"]
    PyCode["파이썬<br/>183 모듈"]
    DBData[("db-data 브랜치<br/>2,574 파일 = DB")]
    Secret[("stockbot-secret<br/>비공개 · 실거래 원장")]
    KIS["KIS 증권 API"]
    Ext["네이버 · Gemini<br/>DART · 야후"]

    Phone -->|"GET /api/cron"| Vercel
    Vercel -->|"workflow_dispatch"| Actions
    Actions --> PyCode
    PyCode -->|"수집"| Ext
    PyCode -->|"조회 · 취소"| KIS
    PyCode -->|"신규 주문은<br/>반드시 경유"| Vercel
    Vercel -->|"order-cash<br/>실주문"| KIS
    PyCode -->|"push"| DBData
    Vercel -->|"Contents API<br/>직접 쓰기"| DBData
    DBData -->|"CDN 읽기"| Vercel
    PyCode <--> Secret
    Vercel <--> Secret

    style Phone fill:#fde68a,stroke:#b45309,color:#000
    style KIS fill:#fecaca,stroke:#b91c1c,color:#000
    style DBData fill:#bfdbfe,stroke:#1d4ed8,color:#000
    style Secret fill:#e9d5ff,stroke:#7e22ce,color:#000
```

이 그림에서 읽어야 할 것 셋:

1. **상주 프로세스가 없다.** 시계가 폰 하나다. 모든 실행은 Actions 런이고, 런 사이에
   기억은 git 브랜치에만 남는다.
2. **신규 주문은 파이썬이 내지 않는다.** 파이썬은 Vercel 라우트를 경유한다. 단
   **취소는 파이썬이 KIS를 직접 부른다** — 경로가 비대칭이다.
3. **db-data에 쓰는 주체가 둘이다.** 파이썬(워크플로 push)과 TS(Contents API).
   이 레포의 소유권 감사는 **워크플로 YAML만 파싱**하므로 TS writer를 원리상 못 본다.

---

## 1. 런타임 넷

✅ 네 런타임 사이에 **스키마를 강제하는 주체가 없다.** 파일이 곧 DB이고 계약은 코드에만 있다.

| 런타임 | 사는 곳 | 하는 일 | 규모 |
|---|---|---|---|
| 파이썬 파이프라인 | GitHub Actions | 수집 → 분석 → 심 실행 → 프로그램 매매 → 알림 | 183 모듈 / 34,520줄 (`src` 122 + `scripts` 61) |
| Next.js 앱 | Vercel | 대시보드, **실주문 API**, 프로그램 매매 ON/OFF | 107 ts·tsx (라우트 26 / 페이지 5 / 테스트 28) |
| git 브랜치 | GitHub | **데이터베이스** | `db-data` 2,574 파일 · `intraday-data` · `stockbot-secret`(비공개) |
| 외부 API | — | 시세·체결·분석·수집 | KIS · Gemini · 네이버 · DART · 야후 |

✅ 파이썬 파일 총수 대조: 506개 = `tests` 283 + `src` 122 + `scripts` 61 + `scratch` 40.
참조 그래프의 대상인 `src`+`scripts`는 **183개로 전수**다(AST·정규식 두 경로가 같은 값).

---

## 2. 시계 — 무엇이 언제 깨어나는가

✅ **이 시스템의 실제 시계는 GitHub cron이 아니라 폰이다.**

```mermaid
flowchart TD
    Tasker["📱 태스커(폰)<br/>2분 주기"]
    CronRoute["/api/cron<br/>CRON_SECRET"]
    Gate{"isRouteOpen<br/>cron-target.ts:52"}

    Tasker --> CronRoute --> Gate
    Gate -->|"일요일 · 토 15시 이후"| Skip["스킵"]
    Gate -->|"평일 07:00~07:01<br/>(토 제외)"| Token["token_refresh.yml"]
    Gate -->|"그 외 모든 틱"| Trading["⚙️ trading.yml<br/>— 허브 —"]
    Gate -.->|"평일 09:15~15:50<br/>분%30 &lt; 2 · 부수"| HB["heartbeat_watch.yml"]

    Trading -->|"trade_loop.py:156<br/>10분 격자"| Scraper["scraper.yml<br/>스크래핑 · LLM · 전 심"]
    Trading -->|"Wake 스텝<br/>전부 continue-on-error"| Wake["us_trading · eod_data<br/>us_eod_watchlist · premarket_data<br/>weekly_report · data_audit"]

    KisTs["kis-api.ts:242<br/>토큰 오류 시"] -->|"repository_dispatch"| Token
    GhCron["GitHub cron<br/>10개 워크플로"] -.->|"고빈도 85~95% 드롭<br/>저빈도 4~18h 지연"| Wake

    style Tasker fill:#fde68a,stroke:#b45309,color:#000
    style Trading fill:#bbf7d0,stroke:#15803d,color:#000
    style GhCron fill:#fecaca,stroke:#b91c1c,color:#000
```

### 2-1. 핵심 사실

- ✅ **허브는 `trading.yml`이고 그 입구는 폰 하나다.** 폰이 멈추면 주 발화가 전부 멎고
  남는 건 지연되는 cron뿐이다. 2026-11-05~10에 실제로 봇 전체가 정지했다.
- ◐ **cron은 백업이 아니다.** 고빈도는 오지 않고(`us_trading` 7영업일 126 기대 중 6회 = 4.8%,
  `heartbeat` 18%), 저빈도는 4~18시간 늦게 온다(`eod` 중앙 5.6h·최대 13h,
  `data_audit_backup` 최대 18h).
  ⚠ **이 백분율들은 분모와 창을 함께 읽어야 한다**(2026-12-02 추가). 위 수치의 분모는
  **기대 cron 발화 수**다. 같은 현상을 *총 런 수* 분모로 재면 전혀 다른 값이 나온다 —
  `us_trading` 300런(11-30~12-02)에서 `schedule`은 2건(0.7%), `heartbeat_watch` 300런
  (11-02~12-02)에서 39건(13%)이다. `gh run list --json event`는 총런 분모만 준다.
  볼트 기억 `heartbeat-watches-once-a-day`의 14.3%도 또 다른 분모다. **숫자를 비교하기 전에
  분모가 같은지 확인할 것.** 측정 창도 적어야 한다 — cron 지연은 기간마다 달라진다.
- ◐ **늦게 온 cron은 중복 실행이 된다.** 워크플로에 "오늘 이미 돌았나" 게이트가 없어
  `eod`·`premarket`·`us_eod`·`weekly`가 정시 dispatch와 늦은 cron으로 **둘 다** 돈다.
- ◐ **`trading.yml`은 자기 꼬리를 밟는다.** 잡이 126~158초인데 틱이 120초다. 새 틱이
  대기 런을 대체해 취소한다 — 취소된 런은 잡이 0개여서 **실패 알림이 구조적으로 불가능**하다.
  세션 취소율 실측: 11-26 **99%**, 11-24 48%, 12-01 9.8%.

### 2-2. 워크플로 16개

◐ cron은 UTC 원문 → KST 환산. 실측은 2026-12-02 09:40 KST 기준 `gh run list`.

| 워크플로 | 주 발화 | cron (KST) | 타임아웃 | 실측 소요 | 비고 |
|---|---|---|---|---|---|
| `trading` | 폰 2분 | 없음 | 3분 | 88~158초 | 허브. 여유 22초 |
| `scraper` | trading 10분 격자 | 없음 | 20분 | ≤421초 | 전 심 실행 + 버즈 심 매매 |
| `eod_data` | trading | 평일 16:00 | 20 / 45분 | 8.5 / 29.4분 | cron +10~13h 중복 |
| `premarket_data` | trading | 월~금 07:20 | 120 / 180분 | 90 / 160분 | cron +4~12.6h 중복 |
| `us_trading` | trading | 22:00~06:30 30분 | 8분 | ≤214초 | cron 4.8%만 도달 |
| `us_eod_watchlist` | trading | 화~토 07:00 | 40분 | 355~748초 | cron +4~12.5h |
| `token_refresh` | 폰 07시 창 | 없음 | **없음** | ≤903초 | 취소 37% |
| `heartbeat_watch` | 폰 부수 | 평일 09~15시 | 5분 | ≤63초 | cron 18%, 장외 도착 |
| `data_audit` | trading 09:00 | 없음 | 10분 | ≤104초 | 70/70 성공 |
| `data_audit_backup` | cron | 평일 13:00 | 5분 | ≤16초 | 실측 도착 21~23시 |
| `dart_fundamentals` | cron | 분기 17일 05:00 | 120분 | **7,257초** | ⚠ 4/4 타임아웃 취소 |
| `weekly_report` | trading | 금 18:00 | **없음** | 33~44초 | ✅ **무동작**(§8-3) |
| `monthly_archive` | cron | 매월 2일 05:00 | 30분 | 39초 | 미발화 감시 없음 |
| `db_data_truncate` | cron | 매월 2일 18:00 | 20분 | ≤241초 | force-push |
| `tests` | push·PR | 없음 | **없음** | ≤504초 | CI |
| `pr_checklist` | PR | 없음 | 5분 | ≤26초 | — |

⚠ Actions에 **17번째** 워크플로 `Diag KIS Finance`(`diag_kis_finance.yml`)가 등록돼
있으나 main에 파일이 없다. 브랜치 `diag/kis-finance`에서 돌고 최근 11-28 성공. 내용 미확인.

---

## 3. 돈 경로 — 주문은 어디서 나가는가

✅ **신규 주문은 TypeScript가 낸다. 파이썬은 KIS 신규 주문 TR을 직접 부르지 않는다.**
근거: `order-cash`와 `TTTC0802U`/`TTTC0801U`가 TS에만 존재(`src/lib/kis-api.ts:445-447,501`).
파이썬의 `TTTC*`는 조회(8434R·8001R·8715R)와 **취소**(0803U)뿐. 두 에이전트가 독립으로 확인.

```mermaid
flowchart TD
    subgraph Py["파이썬 (GitHub Actions)"]
        PT["program_trader.py<br/>:1239 시장가전환 · :1487 지정가"]
        TE["trade_executor.py:49<br/>place_order_via_vercel"]
        OC["trade/order_cancel.py:61"]
        SH["trade/shadow.py:36<br/>STOCKBOT_RUNNER=phone"]
    end
    subgraph Ts["TypeScript (Vercel)"]
        Route["/api/trade/order<br/>route.ts:65 인증"]
        Place["route.ts:127<br/>placeRealOrder"]
        Api["kis-api.ts:501<br/>order-cash"]
        Odno["route.ts:163<br/>output.ODNO 추출"]
    end
    Browser["🧑 /trade 화면<br/>세션 + TRADE_PIN"]
    KIS["KIS"]
    Hist[("stockbot-secret<br/>history.json")]

    PT --> TE
    TE -->|"WEBHOOK_SECRET"| Route
    Browser -->|"세션 + PIN"| Route
    Route --> Place --> Api --> KIS
    Api --> Odno --> Hist
    Hist -->|"파이썬이 읽어 정산<br/>program_trader.py:1780"| PT

    PT -->|":1271"| OC
    OC ==>|"⚠ TTTC0803U<br/>Vercel 우회"| KIS

    TE -.->|"가드"| SH
    OC -.->|"가드"| SH

    style KIS fill:#fecaca,stroke:#b91c1c,color:#000
    style OC fill:#fed7aa,stroke:#c2410c,color:#000
    style SH fill:#ddd6fe,stroke:#6d28d9,color:#000
```

### 3-1. 비대칭 둘

- ◐ **취소만 Vercel을 우회한다.** `order_cancel.py:61`이 KIS `order-rvsecncl`을 직접
  호출하고 호출부는 `program_trader.py:1271`이다. 따라서 **TS 쪽 인증·기록을 타지 않는다.**
- ◐ **그림자 가드는 파이썬에만 있다.** `ts/tsx`에서 `shadow`·`STOCKBOT_RUNNER`는 0건.
  `shadow.py:36`이 막는 자리는 `trade_executor.py:52`와 `order_cancel.py:23` 둘뿐이다.
  → **`WEBHOOK_SECRET` 또는 세션+PIN이 있으면 파이썬 가드와 무관하게 실주문이 나간다.**
  2층 방어는 "폰에 `WEBHOOK_SECRET`을 주지 않는 것"이다.

### 3-2. 실주문 사슬이 셋이다

| | 경로 | 원장 경유 |
|---|---|---|
| **C1** | `trading.yml` → `trade_loop.py:569` → `trading_cycle.py:125` → `program_trader.py:1050` | ✅ 경유 |
| **C3** | `scraper.yml` → `scraper.py:31` → `orchestrator.py:207` → `trade_engine.py:322`(페이퍼) → `:329`(실전, **`fetch_prices` 미전달**) | ✅ 경유 |
| **C4** | `scraper.yml` → `orchestrator.py:231` → `notifier.py:61` → `:157` → `trade_executor.py:295 main` → `:369` | ⚠ **원장 락·pending·realized_pnl 전부 미경유** |

✅ **C4는 살아 있다.** 조사 중 두 에이전트가 이 점에서 갈렸고(한쪽은 "UI 제거됨, 휴면"),
직접 확인한 결과는 다음과 같다 — `notifier.py:59-61`이 `if self.ctx.is_market_hours():
self._run_trade_executor()`이고, `:157`이 `trade_executor.main()`을 부른다.
`orchestrator.py` Stage 4는 `NotifierWorker(...).run(...)`을 무조건 부른다.
**즉 장중 매 스크래퍼 사이클이 `data/reservations.json`을 읽어 실주문을 낼 수 있다.**
UI가 제거된 것(`TradeClient.tsx:558`)은 입구 하나가 닫힌 것일 뿐이고,
`POST /api/trade/reservation`이 db-data에 그 파일을 쓸 수 있다.
✅ 2026-12-04 확인: main·db-data 양쪽 사본이 모두 `[]`다 — C4는 **지금 주문을 내지
않는다.** 단 런이 읽는 값은 db-data 사본이고(`scraper.yml:85`가 `data/`를 통째로
덮어쓴다) **그 값을 지켜보는 장치는 없다.** 트립와이어는
`tests/test_reservations_tripwire.py`에 있으나 main 스냅샷까지만 본다.

### 3-3. 가격 피드가 넷이다

◐ 트레일링 고점(`peak_price`)을 만드는 가격 스트림이 네 개다.

| | 무엇 | 소유 |
|---|---|---|
| F1 | 후보 `price` 필드 | 유니버스 생성 (`_enrich_universe`) |
| F2 | 네이버 `closePrice` | `trade_engine.py:1146` → `naver_api.py:270` |
| F3 | KIS `inquire-price` FHKST01010100 | `kis_data_provider.py:775` (엔드포인트·TR `:795-796`) |
| F4 | KIS **잔고 `prpr`** TTTC8434R | `trade/balance.py:29` |

보유 종목이 유니버스 **밖**일 때:

- C1 실전 `F1→F3→F4` / C1 페이퍼 쌍둥이 = **실전이 돌려준 그 맵** → 파리티 성립 (PR #172)
- ◐ **C3 페이퍼 `F1→F2`(네이버) vs C3 실전 `F1→F4`(잔고) → 갈린다.** 추측이 아니다 —
  `tests/test_one_price_stream.py:146`이 "`fetch_prices`를 안 넘기는 호출부는 기존 동작"이라
  적고 반환 타입만 단언한다. **파리티가 적용되지 않은 유일한 실주문 경로이고, 심1(버즈 필요)이 그 경로를 쓴다.**

### 3-4. `peak_price`는 저장소가 두 벌이다 — 피드보다 더 근본

◐ 이것이 조사에서 나온 가장 구조적인 발견이다.

| | 저장소 |
|---|---|
| 실전 원장 | 비공개 레포 GitHub Contents API (`program_trader.py:184` 읽기 / `:217` 쓰기, 동기·fail-closed) |
| 페이퍼 | 로컬 `data/sim_*_state.json` (`base_simulator.py:430`) → db-data 배포 경유 |

같은 종목의 `peak_price`가 **다른 두 파일에 두 벌 존재한다.** 트레일링 고점은
러닝맥스이므로 **가격 스트림을 완전히 통일해도** 한쪽이 사이클이나 배포를 놓치면
두 값이 영구히 갈린다.

- ◐ 실전 writer 7곳(도달 가능): `:1343-1344`(max) · `:1372`(setdefault) ·
  **`:554-556`(무조건 대입)** · `pending.py:120,124,199` · `:469`(스냅샷)
- ◐ 페이퍼 writer 4곳: `base_simulator.py:334,477-478,485,537-538`
- ◐ **`:554-556`은 `max`가 아니라 대입이다.** 지금은 스냅샷이 `:1369`에서 원장을 깊은
  복사하므로 안전하지만, 그 전제가 깨지면 **고점이 내려간다.**
- ◐ **산술 제약(아무도 계산하지 않았던 것):** `check_trailing_stop`의
  `drop=(peak−cur)/peak`이므로 **peak이 높을수록 먼저 발동한다.** 따라서
  "페이퍼 10:36 / 실전 14:35"는 **실전 peak이 더 낮았다**는 뜻이다. 그런데
  `test_one_price_stream.py:115` 픽스처는 잔고가가 공유가보다 **높은** 경우를 재현한다 —
  **부호가 관측과 반대다.** 어떤 원인 가설이든 이 부호를 만족해야 한다.
- ⚠ 좌표 주의: 과거 오진의 자리는 지금 `:1343-1344`다(이전 `:1297`). PR #172로 밀렸는데
  **테스트 docstring 2곳과 코드 주석 `:568`이 아직 `:1297`을 가리킨다.**

### 3-5. 페이퍼↔실전 그 밖의 분기

◐ `trade_engine.py:322`(페이퍼)와 `:329`(실전)를 연달아 부른다. 분기되는 것:

- 상태 저장소 2벌 (§3-4)
- `STOCKBOT_RUNNER=phone` 그림자 모드
- 실전 전용 게이트 8개
- **사이징이 구조적으로 다름** — 실전 `initial_cash=effective_budget`, 페이퍼 300만
- **심1만 페이퍼 상태 파일을 입력으로 읽는다** (`_psych_carry`, `:1384`)

---

## 4. 데이터 배선 — 모듈 사이를 파일이 잇는다

✅ 이 레포에서 모듈은 함수 호출만으로 결합하지 않는다. **상태를 파일로 주고받는다.**
import 그래프로는 이 결합이 전혀 보이지 않는다. 추적된 경로 **69계열**.

```mermaid
flowchart TD
    subgraph Collect["수집"]
        Naver["data/naver_api.py"]
        Kis["trade/kis_data_provider.py"]
        Dart["collect_dart_fundamentals.py"]
    end
    subgraph Strat["심 실행"]
        Reg["strategy/registry.py:41<br/>importlib — 국내 17건만<br/>(미국 4건은 us_registry.py:17)"]
        Mani["strategy_manifest.yaml<br/>국내 17 + 미국 4"]
        Base["simulators/base_simulator.py"]
    end
    subgraph Local["런 로컬 data/"]
        State["sim_*_state.json<br/>(전체 교체 정상)"]
        Hist["trade_history_sim_*.csv<br/>(append · 잘리면 손실)"]
    end
    DBData[("db-data<br/>2,574 파일")]
    Guard["reset_epoch_guard.py<br/>eod · scraper · trading 셋만"]
    TsRead["lib/db-data.ts<br/>CDN 30초 캐시"]
    TsWrite["라우트 5종<br/>Contents API 직접 쓰기"]

    Collect --> Strat
    Mani --> Reg --> Base --> Local
    Local -->|"배포 스텝 push"| DBData
    Guard -->|"리셋 끼어들면<br/>로컬 파일 삭제"| Local
    DBData --> TsRead
    TsWrite ==>|"⚠ 워크플로 감사가<br/>원리상 못 보는 writer"| DBData

    style DBData fill:#bfdbfe,stroke:#1d4ed8,color:#000
    style TsWrite fill:#fecaca,stroke:#b91c1c,color:#000
    style Guard fill:#bbf7d0,stroke:#15803d,color:#000
```

### 4-1. 소유권 규칙과 그 사각

✅ `db-data`는 파일이 DB라서 **같은 파일을 두 워크플로가 배포하면 늦게 push한 쪽이
먼저 쪽을 조용히 되돌린다**(lost update — 둘 다 초록이라 실패로 안 보인다).

강제 수단은 코드 리뷰가 아니라 테스트다:
`tests/test_workflow_file_ownership.py`(23KB) · `tests/test_db_data_writer_ownership.py`.

◐ **그런데 그 감사의 전제가 "db-data writer = 워크플로"다.**
`test_db_data_writer_ownership.py:79-109`는 소유권을 `.github/workflows/*.yml`
**파싱으로만** 도출하므로, Contents API로 db-data에 직접 쓰는 **Vercel 라우트를
원리상 볼 수 없다.** TS writer가 5종 있다(§4-3).

### 4-2. writer가 둘 이상인 경로 — 11건 중 실제 위반 가능 2건

| 경로 | writer | 판정 |
|---|---|---|
| `sim_us{1..4}*_state.json` · `trade_history_sim_us*.csv` | `us_trading.yml` 배포 + `reset-us/route.ts` | ✅ 위반 가능 → **2026-12-02 가드 배선됨** |
| `data/reservations.json` | `trade/reservation/route.ts:82,149` + scraper 벌크(제외 없음) + `trade_executor.py:99` | ◐ 위반 가능. ⚠ **집행 엔진은 살아 있다** — `notifier.py:60-61`이 장중마다 `trade_executor.main()`을 부르고 `orchestrator.py:231`에 등록돼 있다. 지금 무동작인 이유는 파일이 `[]`인 것뿐이고(main·db-data 양쪽 확인), 그 경로는 원장 락·pending·`realized_pnl`을 거치지 않는다 |
| ~~`data/portfolio_virtual.json`~~ | — | **2026-12-03 삭제(PR #180)** — 파일·writer 분기·reader 전부 없다 |
| `latest_stocks.json` · `status.json` | `record_writer.py:141,182,187` + `storage_manager.py:414-426` | ◐ 순차 중복, 뒤가 이김 |
| `alert_dedup.json` | trading · scraper · us_trading 셋 | 의도(키별 병합) |
| `market_calendar.json` | token_refresh + scraper | 의도(`SHARED_WRITERS`) |
| 그 외 5건 | — | 배타적이거나 완화됨 |

### ✅ 미국 심 리셋 보호 — 2026-12-02에 배선했다

**발견 당시(무방비):**

- 국내 `reset/route.ts:32-33` → 같은 커밋에 `sim_reset_epoch.json` 마커를 **쓴다**
- `reset-us/route.ts` → 마커를 쓰는 줄이 **없었다**
- `grep -n reset_epoch_guard .github/workflows/*.yml` → `eod_data.yml` ·
  `scraper.yml` · `trading.yml` **셋뿐.** `us_trading.yml`에 없었다

국내에는 2026-09-17 사고(14:04 리셋을 14:06 배포가 덮어 14개 심 중 10개가 되돌아감)
이후 두 겹 보호가 들어갔는데 **미국에는 양쪽 다 없었다.** `us_trading`은 30분 주기이고
리셋은 아무 때나 들어오므로 동시 창이 상시 열려 있었다. 그 대상 파일
`trade_history_sim_us*.csv`는 **append × 비원자**다 — 가장 위험한 조합이 겹친다.

**배선한 것.** 국내와 같은 두 겹이고, 표지는 **별도 파일** `us_sim_reset_epoch.json`이다.
공유하면 한 런 창에 국내·미국 리셋이 연달아 올 때 마커가 마지막 것만 기억해 앞 시장이
보호를 잃는다.

| 자리 | 무엇 |
|---|---|
| `us-sim-reset-targets.ts` | `US_RESET_EPOCH_FILE` + `buildResetEpoch` 재수출(구현 한 벌) |
| `reset-us/route.ts` | 표지를 심 파일과 **같은 원자 커밋**에 싣는다 |
| `reset_epoch_guard.py` | 마커 파일명을 3번째 인자로(기본값은 국내 — 하위호환) |
| `us_db_data_files.py` | 복원 O · 배포 X · `--deploy-scope` O |
| `us_trading.yml` | sparse 범위에 표지, **cp 루프 앞**에 가드 호출 |

✅ **국내와 달리 배선할 자리가 한 곳**이다. US 심의 state·csv를 쓰는 워크플로는
`us_trading.yml`뿐이고 `us_eod_watchlist.yml`은 감시목록·유니버스만 올린다 —
리셋 대상이 state+csv라 그 워크플로는 리셋을 되돌릴 수 없다.

⚠ 배선 과정에서 **가드 하나만 부르면 더 나빠진다**는 것이 드러났다. 세 목록에 들어가는
방식이 서로 달라야 한다:

- **복원에 없으면** 로컬이 항상 `None`이라, 리셋이 한 번 있고 나면 **매 런**이 불일치로
  판정해 US 심 상태를 영구히 버린다
- **배포에 있으면** 런 시작 시점 사본이 최신 표지를 덮어 다음 런의 비교 기준이 되돌아간다
- **배포 범위에 없으면** clone에 그 파일이 없고 `guard()`가 원격 `None`·로컬 값에서
  `remote.get('files')`로 터진다 → 매 런 `rc=4`

국내는 이걸 `db_data_sparse.py`의 `_DEPLOY_READS`로 이미 해결해 뒀고, 그 테스트
(`test_db_data_sparse.py:168`)의 docstring이 세 번째 고장을 정확히 적어 두고 있었다.

⚠ 남은 결속 위험: 표지 이름이 **TS와 파이썬 두 곳**에 산다. 한쪽만 바꾸면 리셋은 표지를
쓰고 가드는 다른 파일을 본다 — 오류 없이 보호만 사라진다. 애초에 이 공백이 생긴 이유가
**리셋 라우트가 표지를 실제로 쓰는지 검사하는 테스트가 0개**였던 것이다.
`test_reset_epoch_guard.py`가 이제 두 상수를 묶고, 라우트 검사는 **국내·미국 둘 다** 본다.

> 조사 메모: 이 건을 확인할 때 내 첫 `grep "sim_reset_epoch"`가 **거짓 음성**을 냈다.
> 코드가 `RESET_EPOCH_FILE` 상수를 쓰기 때문이다. 이 레포에 이미 적혀 있던 함정이고,
> **리터럴 grep으로 "없다"를 결론 내지 말라**는 근거가 하나 더 늘었다.

### 4-3. TS가 쓰는 파일 (워크플로 감사의 사각)

◐ `program_trading.json`(TS 단독 writer, 파이썬은 읽기만 — `program_trader.py:120`) ·
`history.json`(TS 쓰기 → 파이썬이 읽어 정산 `:1780`) · 리셋 시 db-data 심 state·csv +
`sim_reset_epoch.json`(`reset/route.ts:34-40` 원자 커밋) · `reservations.json` ·
잠금 파일 2종. (`portfolio_virtual.json`은 2026-12-03 삭제)

⚠ `history.json`은 읽기-수정-쓰기(sha) 방식이라 동시 주문이 겹치면 기록이 유실될 수
있다(`order/route.ts:166`의 catch는 로그만 남긴다).

### 4-4. 복원 ↔ 배포

- ✅ **배포하는데 복원하지 않는 경로: 0건.** PR #175가 `eod_data.yml` 복원을 손 목록에서
  sparse로 바꿔 `trading.yml`과 **같은 `scripts/db_data_sparse.py`**를 쓰게 됐고, 그 범위가
  배제 목록 방식이라 구성적으로 결손이 어렵다.
- ◐ 준위반 2: `archive_log.json`(배포하는데 db-data에 없음 → 발송 기록이 매 런 백지) ·
  `sim_donchian_log.json`(배포·복원 양쪽에 있는데 writer가 없음).
- ◐ **위험은 결손이 아니라 복원 실패를 삼키는 자리다** — `premarket` restore의
  `2>/dev/null || echo`, `us_eod`·`scraper` deploy의 `cp ... || true`.
- ◐ **`scraper.yml`은 여전히 `git checkout db-data -- data/`로 트리 전체(약 1,900 미사용
  파일)를 받는다.** `trading.yml`이 2026-11-26에 겪은 예산 붕괴의 원형이 미수정으로
  남아 있다(10분 주기라 아직 안 터졌다).
- ◐ db-data 2,574 경로 중 **약 1,590개(62%)를 아무 코드도 읽지 않는다**
  (`trending_integrated_*.xlsx` 1,128 · `decisions_*-scraper.csv` 355 · 폐기 심 16개 등).
- ◐ `config/data_freshness.yaml` 13항목에 **돈 경로 산출물이 하나도 없다.**
  2026-11-26의 "166런 중 성공 1건"이 이 감사의 사각이었다.

### 4-5. append × 비원자 교집합 — 11계열

◐ 데이터 손실 사고가 과거 전부 이 교집합에서 났다.
`trade_history_sim_*.csv` · `money_*.csv` · `decisions_*` · `<sim>_diag_*` ·
`sim11_watchlist_diag_*` · `minute_*`(165MB) · `post_titles_*`(84MB) ·
`regime6_scorecard.csv` · `pick_features_*`(테스트 없음) · `gemini_usage.csv`(테스트 없음) ·
`premarket_daily.csv`.

원자적인 쪽(대조용): `regime_observations.py:220-226` tmp→`os.replace` ·
`adopted_registry.py:40` · 비공개 레포 4파일(git 커밋) · 리셋 라우트(트리 커밋).

---

## 5. 의존 핫스팟 — 여기를 고치면 멀리까지 간다

◐ 피참조 상위(AST 기준). **`src.core.clock`을 바꾸면 44개 모듈이 영향받는다.** (2026-12-03 재측정 — 전에 적힌 45는 `src/trade/gemini_trade.py`가 삭제되기 전 값이다, `48262c594`)

| # | 모듈 | import하는 모듈 | LOC |
|---|---|---|---|
| 1 | `src.core.clock` | **44** | 106 |
| 2 | `strategy.simulators.base_simulator` | **32** | 833 |
| 3 | `src.alerts` | 17 | 391 |
| 4 | `trade.kis_data_provider` | 15 | 1,116 |
| 5 | `strategy.registry` | 11 | 288 |
| 6 | `trade.auth` | 12 | 177 |
| 7 | `core.net` | 11 | 232 |
| 8 | `pipeline.context` | 11 | 213 |

⚠ 참조 그래프 수치(두 경로 대조). **재현 도구가 레포에 커밋돼 있지 않다** — `scripts/`·`tests/`에 참조 그래프·고아를 세는 도구가 없어서(2026-12-03 확인) 아래 숫자를 다시 만들 공식 수단이 없다. 같은 날 독립 재도출에서 **모듈 183 · in-degree 0 = 79 · 순환 0 · 지연 포함 상호 쌍 2는 재현됐고**, 엣지는 **395(최상위 264 : 지연 131)**로 달랐고 "어디서도 안 닿음"은 **27**이 나왔다. 엣지와 미도달은 "닿음"의 정의가 문서에 없어 어느 쪽이 맞는지 판정할 수 없다 — 등급을 ◐에서 ⚠로 내린다.

| | AST(A1) | 정규식(A2) | 해석 |
|---|---|---|---|
| 모듈 | 183 | 183 | ✅ 일치 |
| import 엣지 | 369 (문 단위) | 545 (심볼 단위) | 세는 단위가 다름 — 모순 아님 |
| 최상위 : 지연 | 265 : 104 | 390 : 145 | ✅ 비율 일치(약 72:27) |
| 모듈 수준 순환 | 0 | 0 | ✅ **지연 import가 순환을 끊고 있다** |
| 지연 포함 상호 쌍 | 2 | 2 | ✅ 일치 — `advisor⇄engine`, `regime_state⇄sim0_libero` |
| in-degree 0 | 79 | 79 | ✅ 일치 |
| 그중 어디서도 안 닿음 | 28 | 28 | ✅ 일치 |

✅ **in-degree 0인 79개는 죽은 코드가 아니다.** 셋으로 갈린다 —
패키지 `__init__.py` 7개(암묵 실행) / 워크플로·매니페스트가 문자열로 부르는
진입점 44개 / **어느 경로로도 안 닿는 28개**.

◐ 28개 대부분은 `tmp_*`·`test_kis*`·`debug_*` 일회성 스크립트지만 큰 것 둘이 있다 —
`scripts/scraper_legacy_v49.py`(868줄) · `src/research_scraper.py`(289줄).
추적되는 `.bak` 백업은 **2026-12-04에 전부 삭제했다**(3개 — 이 줄이 `4개`라고
적고 있었는데 실제로는 3개였다. 시크릿 리터럴은 없었고, 비용은 grep 거짓양성과
`trade_executor`의 옛 사본을 현행으로 오독하는 것이었다).
세 번째였던 `src/trade/gemini_trade.py`(252줄)는 2026-12-02에 삭제했다(§8-7).

### 5-1. 심 등록 구조

✅ **심 로더는 둘이다.** `registry.py:41`의 `importlib.import_module`이 **국내**
`strategy_manifest.yaml` 17건을 로드하고(`MANIFEST_PATH`가 국내 하나만 가리킨다),
**미국** `us_strategy_manifest.yaml` 4건은 `us_registry.py:17`이 따로 올린다 —
그 파일은 `registry`를 **import조차 하지 않는다**(머리말이 "완전히 분리돼 있다"고
명시). 미국 심은 `scripts/us_trade_loop.py:72 → get_active_us_simulators()`로 들어온다.
셋째 `importlib`인 `strategy_loader.py:28`은 심이 아니라 월별 전략이다.
⚠ 2026-12-03 정정 — 전에 "`registry.py`가 유일한 로더이고 `:41`이 매니페스트 둘 다
로드한다"고 적혀 있었다. 미국 4건은 그 줄을 지나가지 않는다.

새 심을 추가해도 로더는 바뀌지 않는다. 매니페스트의 나열 순서가 곧 실행 순서다
(`get_active_simulators`가 무정렬 순회, 소비자도 필터만 건다) — 단 **매매심에
한해서**다.

⚠ **`sim0_libero`가 먼저 도는 이유는 맨 앞에 적혀 있기 때문이 아니다.** sim0은
`IS_ANALYZER=True`라 매매심 루프에서 **제외되고**(`trade_engine.py:494`), 별도
Stage 0(`trade_engine.run_regime_stage`)이 `registry.get_analyzer_simulator()`로
따로 올려 돈다. 고르는 기준은 위치가 아니라 **`produces_regime: true`**이고,
그 플래그가 참인 심은 전체에서 sim0 하나다(아니면 `ValueError`로 fail-closed).
이 구분이 사소하지 않은 이유: 전에는 `analyzer` 플래그로 골랐는데 2026-10-07
sim17 추가로 "매매 안 하는 심은 하나뿐"이라는 전제가 깨져 **Stage 0이 44일 조용히
스킵**됐다. 지금 `analyzer: true`인 심은 4개(sim0 · sim17 · sim18 · sim19)이고
**sim17~19는 매니페스트 맨 뒤(15~17번)**다 — "분석기는 앞, 매매심은 뒤"가 아니다.

◐ tradeable 내역(2026-12-03 실측, 기본값 False로 셈): 국내 17 = **true 6**
(`sim_psych` · `sim_risk` · `sim4_bull` · `sim5_sideways` · `sim4_bull_daytrading` ·
`sim10_orchestrator`) + false 11(페이퍼 7 + 분석기 4). 미국 4 = **true 0** · false 4.
즉 실주문 화이트리스트에 오르는 것은 **6개**다 — "국내 17 · 미국 4"만 보면 21개가
다 매매하는 것으로 읽힌다.

◐ 생성물 `src/lib/sim-registry.generated.ts`·`us-sim-registry.generated.ts`는
`scripts/gen_sim_registry.py`·`gen_us_sim_registry.py`가 만들고 **현재 동기 상태다**
(CRLF 정규화 후 일치). 국내 가드는 `tests/test_sim_registry_consistency.py:148`,
⚠ US용 가드는 미확인.

---

## 6. 접근 통제

◐ `src/middleware.ts`가 fail-closed, 정본은 `src/lib/route-access.ts:60-70`. 세 등급:

- **공개**: 페이지 `/`·`/login`·`/robots.txt`, API `stats`·`history`·`stocks/research`·`health`
- **시크릿 자체검사**: `/api/auth`·`/api/cron`·`/api/trade/ai/trigger`·`/api/trade/order`
- **세션**: 나머지 전부. 실주문·예약 POST·프로그램 ON은 **세션+`TRADE_PIN`**(10분 잠금)

◐ **라우트 자체 인증 없이 미들웨어 단일 방어인 것 10개** —
`portfolio/[type]` virtual 분기 · `simulation/libero-history` ·
`stats-us` · `stocks/list` · `stocks/refresh` · `trade/history-us` · `trade/order-status` ·
`trade/schedule` · `trade/state` · `version`. 현재는 매처가 전부 잡고
`route-access.test:112`가 배선을 검사하므로 안전하나, 미들웨어가 깨지면 곧바로 노출된다.

⚠ **`/api/simulation/reset`·`reset-us`는 세션만 요구하고 PIN이 없다.** 한 요청이
db-data의 심 state·csv 전체를 덮어쓴다.

환경변수 키(값 아님): `WEBHOOK_SECRET` · `NEXTAUTH_SECRET` · `TRADE_PIN` · `CRON_SECRET` ·
`GITHUB_PAT`/`GH_PAT`/`GITHUB_TOKEN` · `KIS_APP_KEY`/`_SECRET`/`_ACCOUNT_NO`/`_BASE_URL`/`_IS_VIRTUAL` ·
`ADMIN_PASSWORD` · `TRUSTED_DEVICES` · `NEXT_PUBLIC_GITHUB_OWNER`/`_REPO`.
✅ KIS 자격증명은 **GitHub Secrets와 Vercel env 두 곳**에 각각 있어야 한다 —
한쪽만 갱신하면 실주문에서 `EGW00123`.

---

## 7. 테스트가 지키는 것

◐ 283개 파이썬 테스트 + 28개 TS 테스트. 불변식을 강제하는 것들:

| 부류 | 대표 |
|---|---|
| 소유권·배선 | `test_workflow_file_ownership.py`(23KB) · `test_db_data_writer_ownership.py` · `test_db_data_deploy_isolation.py` · `test_sync_files_list.py` |
| 신선도 | `test_data_freshness*.py` · `test_dashboard_freshness.py` · `test_eod_batch_freshness.py` |
| 돈 경로 | `test_program_*.py` 15종 · `test_program_exit_parity.py` · `test_paper_twin_parity.py` |
| 워크플로 | `test_workflow_pythonpath.py` · `test_workflow_failure_alerts.py` · `test_db_data_push_retry.py` |
| 시크릿 | `test_no_secrets_committed.py` |

**새 불변식 테스트를 쓰기 전에 같은 걸 지키는 게 있는지 먼저 찾을 것.**

### 7-1. ⚠ 파리티 테스트가 가린 자리

◐ 네 파일을 겹쳐도 **"같은 숫자로 같은 청산 결정에 도달한다"를 끝까지 돌리는 테스트가 없다.**

| 테스트 | 가린 것 |
|---|---|
| `test_one_price_stream.py` | `_make_adapter`를 `[]`로 통째 대체(`:92`) · 심이 가짜 `_Sim`이라 **실제 `check_trailing_stop`이 안 돈다** · 원장 I/O mock → **저장소 두 벌 구조가 사라진다** · scraper 경로 의도적 제외 |
| `test_program_exit_parity.py` | **양쪽에 같은 price를 먹인다** → 구조적으로 피드 분기를 잡을 수 없다(자기 docstring이 원인으로 적은 것을 자기가 검사 못 한다) |
| `test_paper_twin_parity.py` | 이름이 parity인데 `run_program_trading`을 통째로 mock — **동일 동작을 검사하지 않는다** |
| `test_program_state_parity.py` | mock 0(건전). 단 범위가 `_finalize_ledger` 하나 |

하나는 피드를 보고 결정을 안 보고, 다른 하나는 결정을 보고 피드를 안 본다.
**그 틈이 정확히 "저장소 두 벌"이고 어느 테스트도 지나가지 않는다.**

◐ 돈 경로 TS 테스트 공백: `route.ts:163`의 `output.ODNO` 추출에 테스트가 **0개**다
(`src/lib/*.test.ts`에서 `ODNO` grep 0건). **과거 UNKNOWN 버그가 난 바로 그 줄이다.**
라우트 본문을 실행하는 테스트는 0개(`next/server` 때문에 불가).

◐ **구조적 한계:** 테스트가 전부 정적 단언이라 cron 전달률·취소율·지연처럼
**런 지표에서 나오는 불일치는 못 본다**(§2-1이 그것이다).

---

### ✅ 7-2. 병합 게이트 — 2026-12-02까지 없었다

프로젝트 규칙의 절대 금지 항목이다: **"돈 경로 변경을 사용자 확인 없이 병합하지
않는다."** 그걸 강제하는 장치가 **하나도 없었다.**

| | 발견 당시 | 지금 |
|---|---|---|
| `main` 브랜치 보호 | ✅ 없음 (`404 Branch not protected`) | 룰셋 `28576433` (적용됨) |
| rulesets | ✅ `[]` | PR 필수 · 상태검사 필수 · force-push·삭제 차단 |
| `CODEOWNERS` | ✅ 세 위치 전부 없음 | **의도적으로 안 만들었다**(아래) |
| `check_pr_checklist.py` | ✅ PR 본문만 봄 — **변경 경로를 안 봄** | `money_paths.py` 20개와 대조 (**PR #179**) |

즉 돈 경로를 고치는 PR과 오타를 고치는 PR이 게이트에서 **같은 모양**이었고, CI가
빨개도 병합이 가능했다.

⚠ 룰셋은 이미 적용됐지만 **경로 검사 코드는 PR #179에 있다.** 이 문서가 먼저
병합되면 그 줄은 한동안 "곧 그렇게 된다"는 뜻이다.

**`CODEOWNERS`를 안 만든 이유.** 1인 레포에서 GitHub는 **PR 작성자에게 리뷰를
요청하지 않는다.** 그래서 사장님이 올린 PR에서는 `CODEOWNERS`가 아무 일도 하지
않는다. 같은 이유로 룰셋에 **"리뷰 N명 필수"를 넣지 않았다** — 자기 PR을 자기가
승인할 수 없으므로 모든 병합이 막힌다. 아무것도 안 하는 보호 장치를 두면 `docs/`의
낡은 블루프린트가 "100% 보증"을 선언하던 것과 같은 실패가 된다(§0 참조).

**룰셋이 실제로 거는 것**(`GET /repos/.../rules/branches/main`으로 확인. `git push
--dry-run`은 서버 pre-receive 훅을 거치지 않아 판정 근거가 못 된다):

- `pull_request`(승인 0명) — main에 직접 push가 막힌다. main에 push하는 워크플로는
  0개이므로 운영에 영향이 없다(최근 15커밋 전부 PR 병합)
- `required_status_checks` — `pytest` · `node --test` · `checklist`
- `deletion` · `non_fast_forward` — 브랜치 삭제와 force-push 차단
- `allowed_merge_methods: [merge, rebase]` — **squash 제외.** squash는 스택 PR에서
  아래 PR이 가리키는 커밋을 main에 올리지 않아 "병합했는데 아무것도 안 올라감"이 된다
- `bypass_actors: []` — **admin도 우회할 수 없다.** admin을 넣으면 같은 토큰을 쓰는
  에이전트가 같이 우회하게 되어 목적이 사라진다. 비상 탈출은 룰셋을
  `enforcement: disabled`로 한 번 바꾸는 것이고, 그건 눈에 보인다

**돈 경로 게이트는 막는 장치가 아니라 드러내는 장치다.** diff가
`scripts/money_paths.py`의 20개에 걸리면 본문에 `돈 경로 변경: <이유>`를 요구한다.
사람이 그 글을 보고 판정할 수 있게 하는 것이 목적이므로, `검증 지점 없음:`과 달리
**빠져나갈 문을 두지 않았다**.

⚠ 한계 — 목록은 **열거**다. 거기 없는 새 돈 경로 파일은 안 걸린다.
`tests/test_pr_checklist.py`가 목록이 비거나 줄어드는 것과, 항목이 실재하지 않는 것
(이름이 바뀌면 그 항목은 조용히 아무것도 안 잡는다)을 막는다. 게이트 자신
(`money_paths.py` · `check_pr_checklist.py` · `pr_checklist.yml`)도 목록에 넣어
**게이트를 무력화하는 변경이 게이트를 통과하지 못하게** 했다.

◐ `tests/test_shadow_mode.py`의 `_KNOWN`과 **묻는 것이 다르다.** 저기는 "모든 주문
경로가 `is_shadow`를 보는가"(파이썬 주문·취소 3개), 여기는 "이 PR이 돈 경로를
건드렸는가"(TS 포함 20개)다. 합치지 않았다.

---

## 8. 알려진 결손 — 조사에서 새로 나온 것

### ✅ 8-1. 미국 심 리셋 lost-update — §4-2 (2026-12-02 배선 완료)

### ✅ 8-2. 죽은 dispatch·죽은 경로

- `/api/trade/ai/trigger`가 dispatch하는 `sentinel_v.yml`이 **main에 없다**(두 에이전트 확인)
- `src/app/api/stocks/refresh/route.ts:23,33`이 **레포 루트의** `update_stock_master.py`를
  `execFile`하는데 그 위치에 파일이 없다(`scripts/` 아래에만 있음) — 두 에이전트 확인
- ✅ `program_trader.py:1901-1907` `_apply_order_to_positions`의 **buy 분기가 도달 불가**.
  직접 확인: 호출부는 `:1514` 하나뿐이고 그 자리는 `accrue_realized_pnl`·`record_sell`·
  `register_pending(... 'sell' ...)`에 둘러싸인 매도 분기다
- ◐ `sim2_conservative.py`는 완전한 트레일링 로직을 갖고도 매니페스트에 없어 로드되지 않는다

### ✅ 8-3. `weekly_report`가 1년 가까이 아무 일도 안 했다

직접 확인했다. `src/weekly_reporter.py:35`가 `glob.glob("trending_integrated_*.csv")`로
**레포 루트**를 보는데, 파일은 `data/` 아래에 있고 `weekly_report.yml`에는
**db-data 복원 스텝이 아예 없다**(코드 checkout만). 그래서 55런 전부 초록인 채
로그에 `No files found for this week.`만 남는다. `data_freshness.yaml`에도 항목이
없으므로 **어떤 감시층도 이것을 못 본다.** ⚠ 언제부터인지는 미확인.

### ◐ 8-4. 타임아웃

- `dart_fundamentals` **4/4 타임아웃 취소**(120분 한도, 실측 7,257초). 11-28 수정 커밋
  `baa27d8c8` 이후인 11-29 런도 취소됐다
- `token_refresh`·`weekly_report`·`tests`에 **타임아웃이 없다**(기본 360분)
- `trading`은 3분 한도에 158초 — 여유 22초. 락 리스 4분 때문에 늘릴 수 없다
- 타임아웃을 단언하는 테스트는 4개뿐이고, `trading`·`scraper`·`premarket`·`dart`는 없다

### ◐ 8-5. 알림이 못 보는 고장 3종

1. **대기열 대체 취소** — 잡이 0개라 알림 경로가 구조적으로 없다(trading 12-01 20건, token_refresh 37건)
2. **미발화** — `monthly_archive`·`db_data_truncate`는 cron 전용이고 신선도 매니페스트에도 없다
3. **무동작 성공** — §8-3이 그것이다. 초록인데 일을 안 한다
4. ⚠ 억제 부작용: `should_notify`가 cancelled를 "30분 내 실패"로 세므로 무해한 대체
   취소가 진짜 실패 알림을 30분간 억제할 수 있다. 실제 사례는 미확인

### ⚠ 8-6. 미결 판정

- `realized_pnl` writer 3곳 중 `:69`(추정)·`pending.py:165`(정정)은 텔레스코핑 쌍,
  `:1766`은 KIS 확정 독립 가산 — **같은 매도를 이중 계상할 수 있는지 미확인**
- `turn.fees_realized` writer 2모듈(`:74`, `pending.py:171`) — 미확인
- `cron/route.ts:22-24`가 `getHours()`로 KST를 구하므로 **서버 TZ가 UTC일 때만 맞다.**
  Vercel TZ 미확인
- `vercel.json`의 월간 cron `/api/stocks/refresh`는 통과 목록에 없어 미들웨어가 401로
  막을 가능성이 크다 — 실동작 미확인

### ✅ 8-7. 페이퍼 장부가 두 개였다 — 이름이 뒤집힌 평행 시스템

지어낸 300만원을 고치려고 그 함수를 열었을 때 나왔고(2026-12-02), 다음 날 끝까지
따라가 보니 **처음 적은 진단이 틀렸다.** 원래 이 절은 "같은 파일을 쓰고 읽는다고
적혀 있지만 사실은 두 개다(writer는 db-data, reader는 main 스냅샷)"였다. 그건
사실이지만 중요한 부분이 아니었다.

| | `portfolio_virtual.json` (TS) | `virtual_portfolio.json` (파이썬) |
|---|---|---|
| writer | `order/route.ts` → GitHub API, db-data | `src/strategy/virtual_portfolio.py` → 로컬 파일 |
| reader | `kis-api.ts` → `process.cwd()` = main 스냅샷 | 같은 파일 |
| main | cash 300만 · 보유 0 · 거래 0 · `2026-04-04` | `{}` |
| db-data | **똑같다** — cash 300만 · 보유 0 · 거래 0 | 보유 6 · 매수일 09-09~11-27 |

**TS 쪽은 writer/reader가 갈린 문제가 아니라 통째로 죽어 있었다.** 양쪽 사본이
같은 8개월 전 값이고 거래기록이 0이다 — writer가 한 번도 돈 적이 없다. 원래 적었던
"살아 있는 값은 db-data에 쌓이고 배포 스냅샷이 안 갱신된다"는 **틀렸다**. db-data에도
아무것도 안 쌓였다.

살아 있는 페이퍼 장부는 이름이 뒤집힌 파이썬 쪽이다.

**2026-12-03에 TS 쪽을 삭제했다.** `getVirtualPortfolio` · `getVirtualPath` ·
`portfolio/[type]` 라우트의 `virtual` 분기 · `order/route.ts`의 VIRTUAL 분기 ·
`kis-virtual-portfolio.test.ts` · `data/portfolio_virtual.json`.

⚠ **삭제의 위험은 삭제한 코드가 아니라 남은 코드에 있었다.** `order/route.ts`의
분기는 요청 본문의 `isVirtual` 플래그로 갈린다. 분기만 지우고 플래그를 조용히
무시하면 `isVirtual: true`로 온 요청이 **실주문 분기로 떨어진다** — "가상"이라고
보낸 주문이 실제 체결된다. 그래서 지우는 대신 **400으로 거부**하고,
`tests/test_virtual_order_path_removed.py`가 "거부가 실주문 호출보다 **앞**에 있는가"를
줄 순서로 못 박는다(가드 제거 · 가드를 뒤로 이동 · `return` 제거 세 가지로 음성 검사했다).
보내는 곳은 현재 0건이다 — POST 호출부 4곳 전수(`QuickOrderModal` ·
`TradeClient` ×2 · `trade_executor.py`).

✅ **파이썬 쪽은 결함이 없다.** writer는 `scraper.yml` → `scripts/scraper.py` →
orchestrator → `TradeEngineWorker.run()` → `StrategyEngine` → `VirtualPortfolioManager`이고,
**같은 워크플로**가 `data/*.json`으로 올린다. 한 워크플로가 쓰고 그 워크플로가 올리니
lost update가 없다.

⚠ 조사 중 이걸 "`trading.yml`의 60초 루프도 쓰고 그 쓰기가 버려진다"고 단정했는데
**틀렸다**. `trade_loop.py`에 `TradeEngineWorker` import가 있는 걸 보고 어느 메서드를
부르는지 확인하지 않았다. **import가 있다는 것과 그 코드 경로를 탄다는 것은 다르다.**

⚠ **그 정정도 근거가 틀렸다**(2026-12-03 대조). "루프는 `run_regime_stage()`만
부른다"가 아니다 — `trade_loop.py:216`이 `run_regime_stage()`를, `:640`이
`run_trade_only_cycle`을 부르고 그 안에서 `_run_simulators`·`_enrich_universe`·
`_fetch_kis_prices`를 쓴다. 결론(루프가 페이퍼 장부를 바꾸지 않는다)은 맞지만
**이유는 "메서드가 하나라서"가 아니라 `run()`만이 `StrategyEngine`을 타고
`_run_simulators`는 `sim_*_state.json`만 건드리기 때문**이다. `run()`의 호출부는
`orchestrator.py:205` 하나다. 근거가 틀리면 누가 `_run_simulators`에 장부 쓰기를
추가할 때 이 서술이 조용히 거짓이 된다.

⚠ db-data 쪽 `portfolio_virtual.json`은 **남겨 뒀다** — 데이터 브랜치라 PR로 지울 수
없고, 읽는 코드가 사라졌으므로 해롭지 않다.

⚠⚠ **이 자리에 적혀 있던 db-data 절단 사실이 틀렸다** — "2026-12-02 절단, 45커밋,
루트 `6a093edff`". 세 값 다 틀렸고 **원인은 로컬 레포가 shallow라는 것**이다
(`git rev-parse --is-shallow-repository` = true, `.git/shallow` 경계 22개).
shallow 경계 커밋은 부모가 없는 것처럼 보이고 `git log | wc -l`은 잘린 수를 낸다.
`6a093edff`는 그 경계 중 하나였고, 원격에서 보면 부모가 있는 **평범한 분봉 갱신
커밋**이다. 원격 실측(2026-12-03 `gh api`):

| | 틀리게 적혀 있던 값 | 실제 |
|---|---|---|
| 절단 시점 | 2026-12-02 | **2026-10-02** |
| 루트 커밋 | `6a093edff` | **`533cb2f8d`** (`parents=0`) |
| 커밋 수 | 45 | **10,893** |

**이 레포에서 git 이력 판정은 `gh api`로 교차 확인한다.** 로컬 `git log`의 "루트처럼
보이는 것"과 커밋 수는 둘 다 못 믿는다 — `main`의 루트로 보이는 것도 같은 이유로
신뢰할 수 없다. 같은 함정에 조사자와 검증 에이전트가 **각각 독립으로 걸렸다**.

따라올 결과 하나: 2026-12-01 청산 지연을 `peak_price` 두 저장소로 대조하는 창은
**닫히지 않았다**. 원격 db-data에 12-01 커밋(`d07d457d9`, 23:50Z)이 있고 그 시점
`sim_*_state.json`을 꺼낼 수 있다(실측 6,421바이트). "절단으로 소실"은 오판이었다.

`portfolio/gemini` 라우트와 `src/trade/gemini_trade.py`는 대상 파일
`data/gemini_portfolio.json`이 main·db-data 어느 쪽에도 없어 **항상** 폴백으로 떨어져
300만을 반환하고 있었다(2026-04-03 이후 방치, 소비처 0건). 2026-12-02에 삭제했다.

---

## 9. 바꿀 때 같이 바뀌는 곳

| 바꾸는 것 | 같이 바꿀 것 |
|---|---|
| 국내 심 추가·변경 | `simulators/simN_*.py` → `strategy_manifest.yaml` 블록 → `python scripts/gen_sim_registry.py` → `src/lib/sim-registry.generated.ts` 커밋. `test_sim_registry_consistency.py`가 누락을 잡는다 |
| 미국 심 | 위와 동일 + `us_` 접두사 전체(`us_strategy_manifest.yaml` · `gen_us_sim_registry.py` · `us-sim-registry.generated.ts`) |
| 심 실행 순서 | `strategy_manifest.yaml`의 나열 순서가 곧 실행 순서 |
| 심 임시 비활성화 | 코드 삭제 없이 매니페스트 `active: false` |
| 심의 종목 목록 | `BaseSimulator.get_universe()`(`base_simulator.py:504`) 오버라이드. **거래 0건이면 전략보다 이 훅을 먼저 본다** |
| 월별 분할 데이터 파일 | 배포 스텝의 제외 **글롭**에 걸리는지 확인. 리터럴 파일명으로 쓰면 월이 바뀔 때 조용히 죽는다 |
| 새 db-data 파일 | writer를 하나로. 둘이 필요하면 `SHARED_WRITERS`에 이유와 함께 명시 |
| 돈 경로 | ⚠ **사용자 확인 없이 병합 금지.** `docs/SIM_LESSONS.md`의 사고 이력 먼저 |
| 워크플로 스텝 추가 | `PYTHONPATH`(`test_workflow_pythonpath.py`) · 타임아웃 예산 · 배포는 `always()` |

---

## 10. 이 문서가 못 본 것

**여기를 비우면 이 문서는 8개월 전 블루프린트와 같은 것이 된다.**

### 코드 영역

- ⚠ `trade_engine.py:732-955 _enrich_universe`(224줄) **내부를 읽지 않았다.** F1 피드의
  실체가 거기 있고 2026-08-04 가격 덮어쓰기 사고가 난 자리다 — **피드 지도의 가장 큰 공백**
- ⚠ `get_price_quote`는 캐시된다(`kis_data_provider.py:787`). `TTL_REALTIME` 값을 몰라
  두 경로가 각자 F3를 불러도 **캐시 나이로 갈릴 수 있는지** 판정 못 했다
- ⚠ **각 심이 `check_trailing_stop`을 부르는지 전수 미확인** — §3-4의 산술 제약이 이 전제에 의존한다
- ⚠ `scripts/scraper.py` 내부 I/O · `trade_loop`의 락·epoch 게이트 줄 단위 동작 ·
  `scripts/fetch_db_data_files.sh` 본문(네 워크플로의 지정 파일 읽기가 전부 여기를 지난다)
- ⚠ `StrategyRadarChart.tsx`(598줄) · `TradeClient.tsx`(692줄) 일부 · `kis-api.ts`의
  토큰 캐시·체결조회 본문 · `download/report`의 filename 검증부(존재 여부조차 미확인)

### 배선

- ⚠ **워크플로 YAML이 인자로 주는 경로.** `premarket_data.yml` 7계열은 파이썬 리터럴이
  전무하다(`-o data/...`). 전 워크플로의 `run:`을 인자 수준으로 훑지 않았다
- ⚠ **YAML 안 인라인 python heredoc.** `premarket_data.yml:94-133`의 하나가
  `premarket_universe.csv`의 유일 writer다. 다른 워크플로의 heredoc은 세지 않았다
- ⚠ **식별자 인자로만 결정되는 파일명.** `sim11_watchlist_diag_*`는 리터럴 grep 0건.
  `sim_diag.py:160`의 호출자를 전수 열거하지 않아 숨은 diag가 더 있을 수 있다
- ⚠ AST 호출 완전 해석이 27%(145/542)에 그쳐 **"호출지점 ↔ 경로" 완전 매핑은 없다**
- ⚠ `intraday-data` 브랜치 목록 · 비공개 레포 `stockbot-secret` 실물 미확인

### 운영 사실

- ⚠ **2026-12-01의 4시간 청산 지연 원인은 확정되지 않았다.** 독립 분기원 둘(피드 4개,
  저장소 2벌)을 찾았으나 그날 두 파일의 실제 `peak_price`를 대조하지 않았다 —
  **읽기만으로 가능한데 하지 않았다**
- ✅ `data/reservations.json` — main·db-data 둘 다 `[]`(2026-12-04). 남은 공백은 **db-data 값의 지속 감시 부재**
- ⚠ 중복 런이 db-data 파일을 실제로 되돌리는지(내용 diff 미검증) ·
  11-26 취소 203건의 타임아웃 대 대기대체 비율 · `diag_kis_finance.yml` 내용 ·
  `weekly_report` 무동작의 시작 시점 · Tasker 프로필 · Vercel 실제 env와 서버 TZ

### 범위에서 제외한 것

- `tests/` 283개의 내용(불변식 목록만 뽑고 본문은 13개 미독) · `scratch/` 40개 ·
  볼트 컨셉 → 코드 매핑(별도 작업으로 분리됨)

---

## 다음에 볼 곳 (우선순위)

결함 1 · 미관측 2 · 결정 4 · 닫힘 2

> 통 표시는 장식이 아니다. **세 통은 줄어드는 방식이 다르다** — `[결함]`은 고치면
> 줄고, `[미관측]`은 실런이 증명해야 하며 배포할 때마다 **늘어나는 것이 정상**이고,
> `[결정]`은 사람이 정해야 줄어든다. 섞어 세면 "하루 종일 고쳤는데 목록이 그대로"로
> 보인다. 형식은 `tests/test_open_items_are_live.py`가 강제한다 — `[결함]`의 증거
> 정규식은 그 테스트가 **실제로 돌린다.**

1. **[미관측]** 2026-12-01 원장 vs db-data `peak_price` 대조 — 트레일링 판정이 어느
   고가로 났는지 확정한다
   - 닫는 조건: `git show d07d457d9`로 그날 원장의 `peak_price`를 꺼내고, db-data의
     같은 날 `decisions_20261201_*_actions.csv`에 적힌 가격과 **같은 시각 창으로**
     대조한다. 두 값이 갈리면 비교창 버그이고, 같으면 판정은 정상이었다는 뜻이다.
2. **[미관측]** `src/pipeline/workers/trade_engine.py`의 `_enrich_universe`(:732~955)
   미독 — 피드 지도의 마지막 공백
   - 닫는 조건: 그 224줄이 읽는 외부 입력을 전부 `CONTEXT.md` §3 피드 지도 표에
     올리고 §10 「못 본 것」에서 이 줄을 지운다. 이 함수는 심 유니버스의 가격을
     덮어쓰는 자리라서 공백으로 둘 자리가 아니다 — 2026-08-04에 KIS 실시간가를
     네이버 일봉으로 덮어써 실전 0체결을 냈던 그 함수다.
3. **[결정]** C3 실전 경로에 `fetch_prices`를 전달할지 — 파리티 미적용 **유일한**
   실주문 경로다(§3-2)
   - 닫는 조건: 사람이 정한다. 페이퍼는 `trade_engine.py:322`에서 네이버 시세로,
     실전은 `:329`에서 잔고 시세로 판정한다 — 같은 종목이 다른 가격을 본다.
     전달하면 파리티가 맞고, 안 하면 **왜 달라도 되는지**를 §3-2에 적어 닫는다.
     돈 경로이므로 코드 변경은 사람 승인 뒤에만.
4. **[결정]** C4(예약 주문) 경로를 살릴지 지울지 — 원장 락·pending·realized_pnl을
   전부 안 거친다(§3-2)
   - 닫는 조건: 비어 있음은 확인됐다 — main의 `data/reservations.json`도, **런이
     실제로 읽는 db-data 사본도** `[]`다(2026-12-04 수동 확인, 2바이트).
     ⚠ 그런데 **db-data 쪽 값을 계속 지켜보는 장치는 없다** —
     `tests/test_reservations_tripwire.py`는 main 스냅샷과 `if not reservations`
     가드만 본다(테스트를 네트워크에 의존시키지 않았다). 남은 결정은 경로를
     지울지(권장) 아니면 원장을 거치게 고칠지다. 지우면 지켜볼 대상도 사라진다.
5. **[결정]** `weekly_report`를 수리할지 폐기할지 — **8개월간 초록인 채로 아무것도
   만들지 않았다**(2026-12-04 확정)
   - 닫는 조건: 사람이 수리/폐기를 정한다. 진단은 끝났다 — `weekly_report.yml`은
     최근 15런 전부 success인데 2026-11-27 런 로그 마지막 줄이
     `[Weekly Report] No files found for this week.`였다. 원인 둘이고 서로
     독립이다. ① `src/weekly_reporter.py`의
     `glob.glob("trending_integrated_*.csv")`가 **레포 루트**를 본다(파일은
     `data/`에 있다) ② 찾는 형식 `trending_integrated_YYYYMMDD_HHMMSS.csv`는
     **2026-04-07 이후 생산되지 않는다** — 현재 `src/strategy/record_writer.py`는
     `_{YYYYMMDD_HH}.xlsx`·`_{YYYY-MM}.xlsx`·고정 `.csv`/`.xlsx`를 쓴다.
     **입력이 사라진 건 아니다** — db-data 트리에 `trending_integrated` 경로가
     1,225개 있다(`git/trees?recursive=1`, `truncated: false`). 형식과 경로가
     갈린 것이다. 수리하려면 "주간 리포트가 지금 무엇을 읽어야 하나"를 먼저
     정해야 해서 기계적 수정이 아니다. 복원 스텝(db-data clone)도 **한 줄도
     없다**는 점은 별개로 남아 있다.
     2026-12-04에 **침묵만 먼저 깼다** — 네 조기 종료 경로가 전부 이유를 돌려주고
     `sys.exit(1)`로 끝난다. `tests/test_weekly_report_not_silent.py`가 되돌림을
     막는다. 이제 금요일마다 빨강 + 텔레그램 1통이 온다(연속 실패당 1통).
6. **[결함]** 외부 HTTP 차단이 `src/core/net.py`의 `except Exception`에 먹힌다 —
   네트워크는 안 나가지만 테스트가 **조용히 폴백 경로를 탄다**
   - 증거: `src/core/net.py` 에 `/except Exception as e:.*\n\s*_note\(reasons/` 있음
   - 2026-12-04에 전면 차단(`tests/conftest.py`의 `_no_real_http_get`)을 넣었다.
     `requests.sessions.Session.request` 층에서 막으므로 `requests.get`·
     `net.get`·직접 만든 `Session` 전부 걸린다 — **네트워크는 나가지 않는다.**
     그런데 `net.request()`의 `except Exception`이 차단 예외를 흡수해 `None`을
     돌려주므로, `net`을 쓰는 테스트는 차단을 **"평범한 조회 실패"로** 보고
     폴백을 탄다. "실제 경로를 검사한다고 믿는데 폴백만 도는" 상태는 여전히
     가능하다(`sim11_universe` → `codes_and_names_from_ohlcv`가 그 구조다).
   - ⚠ **`BaseException`으로 올리면 막히는데, 실측하니 기존 테스트 35건이 깨진다**
     — 그 테스트들은 `net`이 조용히 실패를 돌려주는 전제로 성능저하 경로를
     검사한다. 한꺼번에 바꾸는 쪽이 더 위험해서 Exception을 골랐다. 닫으려면
     35건을 **하나씩** 보고(각자 무엇을 검사하려는 것인지) 옮긴 뒤 파생을
     바꾼다. 행동 검사는 `tests/test_network_blocked_in_tests.py`에 있다.
7. **[닫힘]** 테스트 스위트가 외부 GET을 막지 않았다 (2026-12-04) —
   `tests/conftest.py`가 텔레그램과 외부 **POST**만 막고 조회는 열려 있어서,
   `test_eod_sim11.py`의 한 테스트가 실제 네이버를 불러 **개장 직전 시간대에
   깨졌다**(그 창에 네이버가 `volume`·`amount`를 None으로 비운다).
   `_no_real_http_get`으로 전면 차단했다 — 도입 전에 **세어 봤고**(차단을 켠 채
   전체 통과 2910건) "어떤 테스트가 의존하는지 모른다"는 걱정을 측정으로 지웠다.
   빠져나갈 문은 `@pytest.mark.allow_net`이고 그 문이 열리는지도 검사한다.
   남은 공백은 항목 6이다.
8. **[결정]** `scraper.yml`이 db-data **전체 트리**를 받는 것을 그대로 둘지 —
   **측정해 보니 고장이 없다**(2026-12-04)
   - 닫는 조건: 사람이 "둔다"로 닫으면 끝이다. 근거 실측 — `scraper.yml`은 최근
     100런 **전부 성공**, 소요 241~343초, `timeout-minutes: 20`이라 여유가 14분
     이상이다. `Fetch remote data` 40초 + `Deploy` 108초로 148초다. trading.yml은
     3분 예산이라 같은 148초가 치명적이었지만(PR #161) **이쪽은 아니다.**
     ⚠ 그리고 바꾸는 쪽이 위험하다 — trading의 배제 목록(`scripts/db_data_sparse.py`)을
     그대로 쓰면 `post_titles_*`·`decisions_*`가 빠지는데, scraper는 그 둘을
     **읽고-합치고-쓴다**(`src/data/post_archive.py`의 `_existing_nids` →
     `append`). 복원 안 된 상태로 append하면 월별 아카이브가 당일분으로 덮이거나,
     sparse의 skip-worktree에 먹혀 `git add .`가 변경을 **조용히 버린다.**
     2026-08-05 심9-1 절단 사고와 같은 모양이다. 살릴 거면 scraper 전용 배제
     집합(`minute_*`·`money_2*`·`sim12_diag_*`·`sim13_diag_*`만)을 따로 만들고,
     그 집합이 scraper의 `cp` 소유권 배제 목록과 어긋나지 않는지 테스트로 묶을 것.
9. **[닫힘]** TS 잔고가 예수금을 0으로 지어냈다 (2026-12-04) — 세 층이 같은 방향으로
   틀려 있었다: `kis-api.ts`의 `parseInt(dnca_tot_amt || '0')`,
   `real-account-summary.ts`의 `?? 0`, `TradeClient.tsx`의 `|| 0`. 어느 한 층만 봐도
   "위에서 걸러졌겠지"로 읽혀 8개월 살았다. 셋을 nullable로 바꾸고 화면을 세
   갈래(D+2 / D+0 / 측정 불가)로 갈랐다. 파이썬 `balance.py:145`의 `_opt_int`가
   정본이고 이제 같은 규칙이다.
   ⚠ 같은 객체의 형제 필드 셋(`total_value`·`total_profit`·`profit_rate`)은 안
   고쳤다 — 같은 `|| '0'`이지만 **소비자가 0개다**(화면은 holdings에서 다시
   계산한다). 죽은 필드라 고치는 대신 적어 둔다. 살아나면 같은 결함이 된다.

**닫힌 것:** 미국 심 리셋 epoch 가드 배선(2026-12-02) · 지어낸 300만원(§8-7) · 돈 경로 병합 게이트(§7-2, PR #179) · 죽은 TS 페이퍼 장부 삭제와 파이썬 장부 정상 확정(§8-7, 2026-12-03) · 지연 cron 대기 상한 60분과 공급 실패 알림 사유(PR #181, 2026-12-03 — 정상 07:20 런의 `0800 도달` 줄 실측은 미확인)

---

## 관련 문서

- `docs/ARCHITECTURE_DEBT.md` — 구조적 부채(2026-09-01 기준)
- `docs/SIM_LESSONS.md` — 심 공통 교훈(2026-08-15 기준)
- `docs/LESSONS_LEARNED.md` — 프로젝트 레슨런(2026-05-06 기준)
- `src/strategy/strategy_manifest.yaml` · `us_strategy_manifest.yaml` — 심 등록부 정본
- `src/lib/route-access.ts` — 접근 등급 정본
- `config/data_freshness.yaml` — 산출물 신선도 매니페스트
- ⚠ `docs/DEFINITIVE_PROJECT_BLUEPRINT.md` · `docs/ultimate_project_blueprint.md` ·
  `docs/ARCHITECTURE_V8.4.md` — **2026-04 기준, 현행 아님. 근거로 쓰지 말 것**
