# stockbot — 시스템 블루프린트

> **이 문서의 용도.** 코드를 고치기 전에 "이 시스템이 어떻게 생겼는지"를 먼저 잡는 지도다.
> 줄 단위 해설이 아니라 **모듈·경로·워크플로 단위**로 적는다. 코드 옆에 두는 이유는
> 코드와 같이 갱신되고 PR에서 리뷰되게 하기 위한 것이다 — 이 레포의 기존 문서들이
> 3~8개월 낡은 이유가 코드와 떨어져 있어서였다.

**기준: `1b8c5a943` (2026-12-07)**
> 12-02 조사(`e44063c77`) 이후 §3-2 좌표 · §7-1 파리티 표 · §7-2 게이트 수치를
> 다시 맞췄다. 그 사이 PR #193 · #194 · #195가 돈 경로를 건드렸다.
> PR #196이 미발화 감지기의 판정 창을 고쳤고, 그 뒤 같은 감지기의 **조회**가
> 그 창에 닿지 않는다는 것을 실측으로 찾아 함께 닫았다(목록 2 · 3번).
> C3 유니버스 중복 조회도 재서 닫았다(목록 1번) — 그 과정에서 이 문서의 심10
> 서술이 틀렸던 것을 찾아 같이 정정했다.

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
    Trading -->|"Wake 스텝<br/>전부 continue-on-error"| Wake["us_trading · eod_data<br/>us_eod_watchlist · premarket_data<br/>data_audit"]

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
  `eod`·`premarket`·`us_eod`가 정시 dispatch와 늦은 cron으로 **둘 다** 돈다.
  (`weekly`도 그랬는데 2026-12-04에 주간 리포트와 함께 폐기됐다.)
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
| **C1** | `trading.yml` → `scripts/trade_loop.py:640` → `trading_cycle.py:101` → `program_trader.py:1050` | ✅ 경유 · **실전 먼저**, 페이퍼가 가격 맵 재사용 |
| **C3** | `scraper.yml` → `scripts/scraper.py:31` → `orchestrator.py:205` → `trade_engine.py:348`(실전) → `:401`(페이퍼) | ✅ 경유 · 가격 파리티 2026-12-07 |
| ~~**C4**~~ | ~~`scraper.yml` → `notifier.py:61` → `trade_executor.main`~~ | ✅ **2026-12-04 삭제** — 아래 |

✅ **C4는 2026-12-04에 삭제됐다.** 그전까지는 살아 있었다 — 조사 중 두 에이전트가
이 점에서 갈렸는데(한쪽은 "UI 제거됨, 휴면") 직접 확인한 결과
`notifier.py:59-61`이 `if self.ctx.is_market_hours(): self._run_trade_executor()`이고
`:157`이 `trade_executor.main()`을 불렀다. **장중 매 스크래퍼 사이클이
`data/reservations.json`을 읽어 실주문을 낼 수 있었다.** 막고 있던 것은 그 파일이
`[]`라는 사실 하나뿐이었다(main·db-data 양쪽 확인, 2바이트).

그래서 지웠다. `/api/trade/reservation`·`/api/trade/schedule` 라우트,
`trade_executor`의 집행 루프와 `main()`, `load/save_reservations`,
`storage_manager`의 복원 배선, `scraper.yml`의 기본 파일 생성, 트립와이어 테스트가
전부 사라졌다. **남은 실주문 사슬은 C1·C2·C3 셋이다.**

⚠ 지우면서 **UI 주석이 틀린 말을 하고 있었던 것**이 드러났다. `QuickOrderModal.tsx`와
`TradeClient.tsx`가 "부르는 곳이 전혀 돌지 않는 legacy 스크립트뿐"이라고 적어
뒀는데 `notifier.py`가 매 사이클 불렀다. **경로를 잠들어 보이게 만든 것은 코드가
아니라 그 문장이었다.**

### 3-3. 가격 피드가 넷이다

◐ 트레일링 고점(`peak_price`)을 만드는 가격 스트림이 네 개다.

| | 무엇 | 소유 |
|---|---|---|
| F1 | 후보 `price` 필드 | 유니버스 생성 (`_enrich_universe`) — **KIS 우선·네이버 폴백**, 아래 3-3 F1 절 |
| F2 | 네이버 `closePrice` | `trade_engine.py:1146` → `naver_api.py:270` |
| F3 | KIS `inquire-price` FHKST01010100 | `kis_data_provider.py:775` (엔드포인트·TR `:795-796`) |
| F4 | KIS **잔고 `prpr`** TTTC8434R | `trade/balance.py:29` |

보유 종목이 유니버스 **밖**일 때:

- C1 실전 `F1→F3→F4` / C1 페이퍼 쌍둥이 = **실전이 돌려준 그 맵** → 파리티 성립
  (PR #172). 같은 피드가 아니라 **같은 숫자**다 — 프로그램이 먼저 돌고 그 맵이
  `price_override`로 넘어간다(`trading_cycle.py:158`)
- ◐ **C3는 2026-12-04에 같은 피드로 맞췄다** — 실전에 `fetch_prices=self._fetch_kis_prices`를
  전달하고(`:329`) 페이퍼는 `allow_price_fallback=False`로 돌려(`:322`) 양쪽이 블라인드
  보유를 **F3(KIS 단건)**로 본다. 그전까지는 페이퍼 `F1→F2`(네이버 일봉) vs 실전
  `F1→F4`(잔고 `prpr`)로 갈렸고, 같은 종목 청산이 약 4시간 갈린 실측이
  `program_trader.py:1315`에 있다.
- ✅ **C3도 2026-12-07에 같은 숫자까지 올렸다.** 호출 순서를 뒤집어(실전 `:348` →
  페이퍼 `:399`) 실전이 돌려준 가격 맵을 `price_override`로 넘긴다 — C1과 같은
  배선이다.
  ⚠ **그 전까지 남은 간격을 "몇 초"로 적어 뒀는데 틀렸다.** 런 `47748587697`의
  `시뮬레이터 동기화`가 13:22:36→13:23:17로 **41초**인데 심별 실행 시간은 전부
  **0.0초**였다. 즉 그 41초가 통째로 가격·유니버스 보강이고, 프로그램은 그 뒤에
  자기 유니버스를 또 보강한 다음 읽었다 — 실제 간격은 **41~80초 이상**이다.
  트레일링 고점이 running max라 그만큼 고점이 영구히 갈린다.
  순서를 안 바꾸고 가격을 캐시하는 안은 **기각했다** — 먼저 읽는 쪽이 페이퍼라서
  돈 경로가 낡은 값을 받는다(방향이 거꾸로). C1이 프로그램을 먼저 돌리는 이유다.
  뒤집기의 **대가**: 페이퍼 예외가 실주문 뒤에 나면 `scraper.yml:140`
  `Deploy Data`(`if: success()`)가 건너뛰어져 주문만 나간 사이클이 된다. 그래서
  `try`로 삼키고, 삼키면 `Notify on failure`가 안 울리므로
  `alerts.send_alert_once`(`:417`, 쿨다운 60분)로 사람 경로에 올린다.
  ⚠ **유니버스는 아직 안 맞는다** — `sim5_sideways`·`sim10`은 `get_universe`가
  있어 프로그램과 페이퍼가 유니버스를 **따로** 만든다(§8 결정 항목).
  고정: `tests/test_c3_price_feed_parity.py` 5건(AST — 피드 2건 + 순서·배선·
  안전장치 3건. 뒤의 3건은 구버전 코드에 돌려 전부 실패하는 것을 확인했다)

  **배포 실측 (2026-12-07, 병합 `f0a8bd9f5` 이후 3거래일)**

  - ✅ **페이퍼 쪽은 돈다.** 첫 런(`47268322055`)부터 `현재가 미확보 6개 — 네이버
    보강 생략(lite 경로)`이 찍힌다. 병합 전 같은 시각 런은
    `네이버 보강 조회` + 6종목 가격이었다. 심 개수(3)·현재가(19)·미확보(6)·
    완주 심(2)이 전후 **동일**하고 `건너뜀` 0건 — 잃은 것이 없다.
  - ✅ **네이버 6콜이 매 사이클 낭비였다.** 그 6종목 중 5개는 `sim9_1_donchian`
    (IS_EOD — 장중 루프 밖 `run_eod_sims.py`에서 돌고, 가격 블록 전에 스킵된다)
    보유고 1개는 심5가 자기 유니버스로 이미 채운다. `missing_codes`를 **스킵될
    심까지 포함해** 계산하는 구조라 아무도 안 쓰는 값을 받아 왔다.
    EOD 경로는 `_run_simulators`를 아예 안 쓰므로(자체로 일봉·KIS 시세를 모아
    `sim.run()`을 직접 부른다) 영향 없음.
  - ✅ 예산: `Fetch 40초 + Deploy 121초`, 총 286초. 20분 한도에 여유 15분.
    3거래일 **거래일마다 41런 전부 성공**.
  - ⚠ **실전 쪽(`fetch_prices`)은 한 번도 안 돌았다.** C3의 프로그램 블록은
    선택 심이 **버즈 필요**일 때만 실행되는데, 지금 선택 심은 `sim4_bull`이고
    `needs_buzz=False`가 **전 국면에서** 고정이다. 매 런 로그는
    `[Program] 이 워크플로는 매매하지 않습니다(trading.yml 소관...)`다.
    발화 조건: 선택 심이 `sim_psych`(심1) · `sim5_sideways`(심5) ·
    `sim10_orchestrator`(버즈 필요 국면) 중 하나일 때. 그때까지 이 절반은
    **테스트로만 지켜진다.**
  - ⚠ **검증 방법 하나가 쓸 수 없었다.** PR 본문에 "`/api/trade/reservation` →
    404"를 적었는데, 인증 미들웨어가 라우팅 **전에** 가로채 존재하든 없든
    **401**이다(확실히 없는 경로도 401). HTTP 프로빙으로는 라우트 삭제를 확인할
    수 없다 — 검증 지점을 쓸 때 **그 방법이 실제로 구분 가능한지**를 먼저 볼 것.

#### F1의 실체 — `_enrich_universe`가 읽는 외부 입력 (2026-12-04 전수)

✅ `trade_engine.py:732-955`(224줄)을 읽었다. **페이퍼와 실전이 같이 쓰는 함수다**
(주석 두 곳이 파리티를 명시한다). 종목당 네이버 1콜 + KIS 최대 3콜.

| 입력 | 호출 | 채우는 필드 |
|---|---|---|
| 네이버 `trend?pageSize=25` | `naver_api.investor_trend` (10스레드) | `price_history`(25행)·`hist_fp`·`foreign_rate`·`foreign_change`·`frgn_net_20d`·`orgn_net_20d`·`amount_ma20`·`frgn_hold_chg_5d`, 그리고 **`price`가 비었을 때만** `price`·`current_price` |
| KIS `inquire-price` FHKST01010100 | `kis.get_price_quote` | `per`·`pbr`·`sector_name`·`amount`·`change_rate`·`w52_hgpr`·`w52_lwpr`·`open_price`·`day_high`·`day_low`·`prev_close`, 그리고 `_needs_live_price`면 `price`·`current_price` |
| KIS 체결강도 | `kis.get_tick_power` | `tick_power` |
| KIS 투자자 추정 | `kis.get_investor_trend_estimate` | `frgn_fake_ntby_qty`·`orgn_fake_ntby_qty` |
| DART 재무 **캐시** | `dart_fundamentals.apply` | `per_ttm`·`pbr_ttm`·심11 성장률 — **API를 부르지 않는다**(분기당 한 번만 바뀐다) |

가격 덮어쓰기 순서가 핵심이다. 네이버 `trend`는 **일봉**이라 장중에 전일 종가에서
박제되고, 2026-08-04에 그 값이 KIS 라이브가를 덮어써 실전 계좌가 하루 종일 매수
0건이었다(`check_buy_drift`가 계속 차단). 지금은 `_needs_live_price` 표식으로
**유니버스가 `price`를 안 준 종목만** 네이버 값을 임시로 쓰고, 뒤의 `enrich_kis`가
KIS 실시간가로 덮는다. 즉 **F1은 단일 피드가 아니라 "KIS 우선, 네이버 폴백"이다.**

유량제한은 `_pace`가 **전역 직렬 0.1초**로 묶는다(스레드 10과 무관). 종목당 최대
3콜이므로 종목당 최대 0.3초가 상수처럼 붙는다 — 예산 붕괴 조사에서 나온 "종목당
0.35초"가 이 숫자다. KIS 한도는 초당 20건인데 50% 여유를 둔 값이고, 08-19에 풀을
89종목으로 합치자 종목당 0~3.4%가 quote 전체 결손(가짜 실패)으로 삼켜졌던 실측이
근거다.

⚠ **조회 실패가 조용하다.** KIS 3콜이 전부 `except Exception: pass`이고 로그가
없다. 값을 0으로 지어내지 않는 것은 맞다(세 블록 모두 "값이 있을 때만 붙인다") —
그래서 하류 심이 '측정 불가'로 거른다. 그런데 **몇 종목이 왜 결손인지는 어디에도
안 남는다.** 08-19의 0~3.4%를 알아낸 것도 별도 조사였다. 「다음에 볼 곳」 항목으로
올렸다.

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
`sim_reset_epoch.json`(`reset/route.ts:34-40` 원자 커밋) · 잠금 파일 2종.
(`portfolio_virtual.json`은 2026-12-03 삭제, `reservations.json`은 2026-12-04 삭제)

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
| `test_c3_price_feed_parity.py` | **전부 AST 정적 단언이다** — 호출 인자·호출 순서·예외 핸들러가 소스에 있는지만 본다. 행동을 한 줄도 안 돌린다(1,900줄 메서드라 세우려면 스텁이 정답을 정하게 된다). 즉 "배선이 됐다"까지고 **"같은 결정에 도달한다"는 여전히 아무도 안 본다** |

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
| `check_pr_checklist.py` | ✅ PR 본문만 봄 — **변경 경로를 안 봄** | `money_paths.py` 25개와 대조 (PR #179, 병합 2026-12-02) |

즉 돈 경로를 고치는 PR과 오타를 고치는 PR이 게이트에서 **같은 모양**이었고, CI가
빨개도 병합이 가능했다.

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
`scripts/money_paths.py`의 25개에 걸리면 본문에 `돈 경로 변경: <이유>`를 요구한다.
사람이 그 글을 보고 판정할 수 있게 하는 것이 목적이므로, `검증 지점 없음:`과 달리
**빠져나갈 문을 두지 않았다**.

목록은 **열거**이고, 손으로 유지하는 동안 **네 번 빠졌다**(12-04 `shadow.py`·
`trade_executor.py`, 12-07 `trading_cycle.py`·`trade_engine.py`, 12-07
`market_cap_universe.py`·`kis_data_provider.py`). 그래서 지금은
`tests/test_money_path_coverage.py`가 목록을 **코드에서 되유도**한다 — 규칙 셋이다:

1. 실주문 엔드포인트나 주문 TR ID를 **아는** 파이썬 파일은 전부 목록에 있어야 한다
2. `run_program_trading`을 **AST로 호출하는** 파일은 전부 목록에 있어야 한다
   (문자열이 아니라 AST인 이유: `program_trader.py`는 그 함수를 *정의*하고
   독스트링에서 여러 번 언급하며 `buzz_baseline.py`는 주석에서 언급한다 —
   문자열이면 둘이 다 걸려 "언급하면 돈 경로"가 되고 규칙이 의미를 잃는다)
3. 심 `get_universe` **본문에서 import하는** `src.*` 모듈은 전부 목록에 있어야
   한다 (2026-12-07 추가). 실전 경로가 `get_universe()`의 반환을 **그대로 후보로
   쓰므로** 그 목록이 틀리면 실주문이 다른 종목에 나간다. 그런데 원천 파일들은
   엔드포인트도 TR ID도 모르고 `run_program_trading`도 안 불러 **규칙 1·2에 둘 다
   안 걸렸다.** 본문으로 한정하는 이유: 심들이 이 import를 **메서드 안**에 두므로
   최상단만 보면 못 잡고, 파일 전체를 보면 무관한 모듈까지 걸려 규칙이 의미를
   잃는다.
   - ◐ **이 규칙이 손목록보다 많이 찾았다.** `market_cap_universe` 하나를
     넣으려고 규칙을 썼는데 `kis_data_provider`(심3·4·4-1·8·9·10)까지 **둘을**
     찾아냈다. 손으로는 전자만 보고 있었다 — "목록을 넓히지 말고 규칙을 넓힌다"가
     실제로 값을 낸 자리다.

⚠ 그래도 **되유도가 닿지 않는 돈 경로는 안 걸린다** — TS 파일 전부(규칙 둘이 다
파이썬만 본다)와, 주문을 더 깊이 감싼 새 함수가 그렇다. `tests/test_pr_checklist.py`가
목록이 비거나 줄어드는 것과, 항목이 실재하지 않는 것(이름이 바뀌면 그 항목은 조용히
아무것도 안 잡는다)을 막는다. 게이트 자신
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

### ✅ 8-3. `weekly_report`가 8개월간 아무 일도 안 했다 — 2026-12-04 폐기

직접 확인했다. `src/weekly_reporter.py:35`가 `glob.glob("trending_integrated_*.csv")`로
**레포 루트**를 보는데 파일은 `data/` 아래에 있고, `weekly_report.yml`에는
**db-data 복원 스텝이 아예 없었다**(코드 checkout만). 게다가 찾던 형식
`trending_integrated_YYYYMMDD_HHMMSS.csv`는 **2026-04-07 이후 생산되지 않는다**
(지금 `record_writer.py`는 `_{YYYYMMDD_HH}.xlsx`·`_{YYYY-MM}.xlsx`·고정 `.csv`를
쓴다). 원인이 둘이고 서로 독립이었다. 55런 전부 초록인 채 로그에
`No files found for this week.`만 남았고, `data_freshness.yaml`에도 항목이 없어
**어떤 감시층도 이것을 못 봤다.**

**폐기했다.** 8개월간 메일이 안 왔는데 아무도 찾지 않았고, 그 자리는 일간
브리핑(12/15시)이 이미 대신하고 있었다. 수리하려면 "주간 리포트가 지금 무엇을
읽어야 하나"를 먼저 정해야 해서 기계적 수정이 아니었다. 설계 이력으로만 읽을 것.

### ◐ 8-4. 타임아웃

- `dart_fundamentals` **4/4 타임아웃 취소**(120분 한도, 실측 7,257초). 11-28 수정 커밋
  `baa27d8c8` 이후인 11-29 런도 취소됐다
- `token_refresh`·`tests`에 **타임아웃이 없다**(기본 360분). `weekly_report`도
  그랬는데 2026-12-04에 폐기됐다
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

- ✅ `trade_engine.py:732-955 _enrich_universe`(224줄) — 2026-12-04에 읽었다. 외부 입력
  5종과 가격 덮어쓰기 순서를 §3-3의 「F1의 실체」 절에 올렸다. 남은 것은 그 안의
  조용한 조회 실패(KIS 3콜 전부 `except Exception: pass`, 로그 없음)이고 항목으로 올렸다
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

- ◐ **2026-12-01의 4시간 청산 지연: 피드 쪽은 확정됐다**(2026-12-04). 그날 프로그램
  선택 심은 `sim4_bull`이고 `needs_buzz: false`라 `trading_cycle` 경로로 돌았는데,
  그 경로에 `fetch_prices`가 붙은 커밋(PR #172)은 **같은 날 22:44에 병합됐다** —
  장 마감(15:49) 이후다. 즉 장중에는 파리티가 없었고 `peak_price`는 잔고조회 `prpr`로
  올랐다(페이퍼가 본 적 없는 스트림). 저장소 2벌 쪽은 여전히 미확정이다.
  ⚠ 원래 적어 둔 대조 방법은 **실행 불가능했다** — 인용한 원장 커밋 `d07d457d9`는
  존재하지 않고, `decisions_*_actions.csv`에는 가격 컬럼이 아예 없다
- ⚠ 중복 런이 db-data 파일을 실제로 되돌리는지(내용 diff 미검증) ·
  11-26 취소 203건의 타임아웃 대 대기대체 비율 · `diag_kis_finance.yml` 내용 ·
  Tasker 프로필 · Vercel 실제 env와 서버 TZ

### 범위에서 제외한 것

- `tests/` 283개의 내용(불변식 목록만 뽑고 본문은 13개 미독) · `scratch/` 40개 ·
  볼트 컨셉 → 코드 매핑(별도 작업으로 분리됨)

---

## 다음에 볼 곳 (우선순위)

결함 0 · 미관측 2 · 결정 1 · 닫힘 16

> 통 표시는 장식이 아니다. **세 통은 줄어드는 방식이 다르다** — `[결함]`은 고치면
> 줄고, `[미관측]`은 실런이 증명해야 하며 배포할 때마다 **늘어나는 것이 정상**이고,
> `[결정]`은 사람이 정해야 줄어든다. 섞어 세면 "하루 종일 고쳤는데 목록이 그대로"로
> 보인다. 형식은 `tests/test_open_items_are_live.py`가 강제한다 — `[결함]`의 증거
> 정규식은 그 테스트가 **실제로 돌린다.**
1. **[미관측]** 결정 로그 세 자리를 고쳤다 — **도착은 아직 못 봤다** (2026-12-07)
   돈치안(심9-1)·US 심 4종은 깔때기를 부르는데도 `decisions_*.csv`에 0행이었다.
   배선이 없어서가 아니라 `eod_data.yml`·`us_trading.yml`에 `STOCKBOT_RUNNER`가
   없어 파일명이 `..._actions.csv`가 되고 **그 이름을 아무도 배포하지 않아서**다.
   심10은 하위 전략에 `funnel`을 안 넘겼고(인자는 이미 있었다), `build_rows`는
   `_fn`의 kwargs를 버렸다. 셋 다 고쳤다(`c2e126c46`).
   로컬에서는 실행으로 확인했다 — 심10을 돌려 `decisions_20261207_19_actions-eod.csv`
   가 생기고 `오케스트레이터/cash` 2행이 남고, 심3 호출 모양에서
   `detail='amount=4900000000.0'`이 담겼다. **그런데 러너에서 db-data까지 가는
   것은 로컬에서 증명할 수 없다**(clone·sparse·push가 끼어든다).
   - 닫는 조건: `origin/db-data`에 `data/decisions_*_actions-eod.csv`와
   `data/decisions_*_actions-us.csv`가 각각 1개 이상 생기고, 그 안에
   `sim` 열이 `돈치안`·`US돈치안`·`오케스트레이터/`로 시작하는 행이 있고,
   `detail` 열이 빈 문자열이 아닌 행이 하나라도 있는 것. (EOD는 다음 거래일
   마감 후, US는 다음 미국장 세션)

2. **[미관측]** 심1 포화 격리가 실제 진단에 나타나는가 (2026-12-07)
   `posts=800`(수집 상한)인 229행이 `avg_posts`도 800이라 비율이 1.00에
   고정돼 있었고, 그 지어낸 1.00으로 "관심 없음"을 판정해 왔다. 포화를
   측정 불가로 격리했다(`854314568`). 과거 데이터에 재적용한 추정은
   `buzz` 730→487 · `buzz_saturated` 0→229 · `no_buzz_baseline` 781→795
   이고 `price_moved` 39는 불변이다 — **진입은 늘지 않는 것이 예상 결과다.**
   - 닫는 조건: `data/sim1_diag_<다음_거래일>.csv`에 `reason=buzz_saturated`
   행이 1개 이상 나타나고, `005930`·`000660`의 `buzz_ratio` 칸이 빈 칸
   (`no_buzz_baseline`)인 것. 그리고 `data/buzz_baseline.json`에 800 이상
   값이 **새로 적히지 않는** 것.

3. **[결정]** 심1의 두 진입 조건이 **상호 배타적**이다 — 심1의 거취 (2026-12-07)
   최근 6거래일 2,737행에서 `buzz_ratio >= 2.2`를 넘은 행은 39건이고
   **전부 다음 게이트 `price_moved`에서 막혔다.** 그 39행의 고유 종목은
   **둘**(엑스게이트 33행·두산에너빌리티 6행)이고 등락률이 **+25~+29.90%**
   (상한가)다. `CHANGE_MIN/MAX = -3.0~+3.0`의 '가격 정체' 창에서 한참 밖이다.
   즉 "말은 뜨는데 가격은 멈춤"이라는 가설이 **측정으로 두 번 반증됐다**
   (2026-11-24 `price_moved` 21,319건 중 61%가 +3% 초과·중앙값 +9.59%,
   그리고 이번 통과군 39/39). 지금 구조에서 통과 영역은 사실상 공집합이다.
   `CHANGE_MAX`를 +10%까지 올리면 통과하지만 그건 가격 정체가 아니라
   모멘텀이고 심4의 일이다 — 완화는 심1을 심4의 열등한 사본으로 만든다.
   - 닫는 조건: 사용자가 셋 중 하나를 정하는 것 — (가) 심1 폐기(매니페스트에서
   제거), (나) 축 변경(비율 수준이 아니라 **가속도** `accel`을 선행 지표로 —
   `sim1_psych.py`가 이미 기록만 하고 안 쓴다), (다) 현 구조 유지(진입 ≈0을
   받아들이고 기준선 축적만 기다린다).

4. **[닫힘]** C3에서 선택심 유니버스를 **여러 번 조회**했다 (2026-12-07) —
   **사이클 범위 공유로 닫았다.** `universe_override` per-심 기구는 만들지
   않았다.
   - 증거: `src/data/market_cap_universe.py` 에 `/def reset_top100_cache/` 있음
   - **두 조회는 구조적으로 같은 호출이다.** 실전(`program_trader.py:506`)과
     페이퍼(`trade_engine.py:635`)가 같은 `sim.get_universe()`를 같은 인자로
     부른다 → `fetch_top100(100)` → `stock_list('marketValue','KOSPI',100)`.
     차이는 **호출 시각뿐**(실측 41~80초).
   - 측정(사용자 지시, 2026-12-07): 코드 **집합**은 연속 쌍 24/24 · 15초 간격
     7/7 **동일**했다. ⚠ 그러나 **장 마감 상태 측정**이라(월 17:11~17:14, 마감
     15:30) 시총이 얼어 있었다 — "장중에도 안 바뀐다"는 증명이 **아니다**.
     100위(CJ 40,965억)와 101위(BNK 40,718억) 차이는 약 **0.6%**이고 ±1%
     밴드에 3종목이 있었다. 오늘 하루로는(시가 역산) 진입 1 · 이탈 1이었다.
   - **순서는 불안정하다**(15초 간격 7/7, 연속 3/24 불일치). 기전을 찾았다 —
     `fetch_top100(100)` 한 번이 **HTTP 요청 2회**다(`_PAGE_SIZE=100`에 ETF가
     섞여 와 1페이지로 100종목이 안 찬다). 즉 이 목록은 **단일 시점 스냅샷이
     아니다.** 한 호출 안에서 `market_cap` 내림차순이 깨진 것도 봤다(79/80위,
     +0.049%).
   - ◐ 다만 **순서 차이는 지금 무해하다** — `sim5_sideways_swing.py:183`이
     후보를 `(price/채널저점, str(code))`로 **재정렬**하고 code 타이브레이크가
     입력 순서를 지운다. `_enrich_universe`에도 종목 목록 절단이 없다. 그래서
     공유의 근거는 낭비가 아니라 **집합 파리티**다: 실전과 페이퍼가 다른
     목록을 보면 **실전이 본 적 없는 종목을 페이퍼만 사는** 상태가 가능하고,
     그건 "심 선택 = 실전 동일 동작" 원칙을 깬다. 확률을 따지는 대신 같은
     목록을 보게 만들었다.
   - ⚠ **이 항목에 제가 적었던 심10 서술이 틀렸다.** "C3에 오는 횡보계
     국면의 `get_universe`는 **빈 목록**"이라고 썼는데,
     `sim10_orchestrator.py:108`은 `entry_allowed(regime6)`이면
     **`fetch_top100(limit=100)`을 부른다.** 빈 목록은 **진입 불허** 국면일
     때뿐이다. 심10은 심5의 `entry_allowed`를 그대로 import하므로 **심5와
     같은 국면에서 같이 조회한다.** 따라서 호출 수도 제가 센 2회가 아니다 —
     페이퍼 루프가 비EOD 심 전부에 `get_universe()`를 돌리므로 심5·심10 각
     1회 + 실전 1회 = **최대 3회**, 거기에 `_fetch_top100_breadth`가 같은
     네이버 엔드포인트를 또 때려 **4회**다.
   - `_fetch_top100_breadth`는 공유 **범위 밖**이다. 목적(장중 등락률 →
     국면 나우캐스트)과 정책(`policy=net.FAST`)이 다르고, `fetch_top100`을
     거치지 않으므로 자동으로 빠진다. 넣으면 리베로 입력을 건드린다.
   - 수명: 사이클·바퀴 경계에서 `reset_top100_cache()`. **C1이 특히
     중요하다** — `trade_loop.py:632`의 `while True:`가 한 프로세스에서
     바퀴를 반복하므로(70~95초/바퀴) 안 끊으면 지난 바퀴 유니버스로 매매한다.
     TTL(120초)은 그 간격보다 길어서 백스톱이 되어 주지 않고, 그래서 바퀴마다
     리셋한다. 배선이 빠지면 조용히 틀리므로 **AST 가드 2개**로 고정했다.
   - 실패(`None`)·빈 응답은 캐시하지 않는다 — 한 번의 조회 실패가 TTL 동안
     연장되면 장애가 길어진다. 캐시 적중도 **매번 새 dict 사본**을 준다
     (`_enrich_universe`가 넘겨받은 dict를 제자리에서 변이시킨다).
   - 비용: 한 호출 0.60~0.70초(중앙값 0.64초). 공유로 4회 → 1회.
   - ◐ 이 작업에서 파생된 것: `src/data/market_cap_universe.py`가 **실전 후보
     집합을 정하는데 돈 경로 목록에 없었다.** 되유도 규칙 둘 어디에도 안 걸렸다
     — 사람 판정으로 **넣었고, 같이 넣은 세 번째 되유도 규칙이
     `kis_data_provider.py`까지 찾아냈다**(§7-2 규칙 3).

5. **[닫힘]** 미발화 문턱이 **0건**이라 "세션당 1건"은 침묵했다 (2026-12-07) —
   **사람이 `n < 10`으로 정해 닫았다.**
   `scripts/check_us_loop_fired.py`의 `if n == 0:`이 판정 전부였다. 정상 세션은
   **182~190건**인데(12-01 190 · 12-03 183 실측) 1건이어도 알림이 안 갔다 —
   2026-11-10~11-20에 실제로 그랬다. 그 11일 중 4일(11-16~19)만 0건이라 알림이
   갔고, **1건이던 5일은 조용했다**. 그 5일도 루프는 죽어 있었다.
   왜 0을 골랐었나: 08-27 사고가 "18회 → 1회 → 0회"였고 0에서 잡았다. 1회 구간을
   지나치는 것을 그때 안 봤다. 문턱은 절대 0이 아니라 **정상값 대비**로 잡는다 —
   10건은 정상의 약 5%다.
   - 메시지도 같이 갈랐다. `n=5`에 "한 번도 안 돌았습니다"는 **지어낸 수치**이므로
     (프로젝트 금지 사항) 0건과 '거의 0건'을 다른 문장으로 보낸다. 후자는 실제
     건수와 정상값·문턱을 같이 싣는다. `test_거의_0건을_0건이라고_말하지_않는다`가
     고정한다.
   - 구버전과 행동을 대조해 증명했다 — 창 안 발화 1·5·9건이 **침묵 → 알림**으로
     뒤집히고, 0건은 그대로 알림, 10·60·183건은 그대로 침묵이다.
   - ⚠ 억제 경로는 여전히 없다. `send_alert`는 쿨다운이 없고
     `us_eod_watchlist.yml`은 `alert_dedup.json`을 복원·배포하지 않아
     `send_alert_once`로 바꿔도 상태가 매 런 초기화된다. 지금은 이 배치가 하루
     2회라 최대 2건/일이므로 도배가 아니지만, **문턱을 올렸으니 알릴 일이
     늘어난다** — cron 지연이 겹쳐 하루 3회 이상 돌면 그만큼 간다.
   - ◐ `_MIN_RUNS`를 **100 이상으로 올리면 조회 상한 가정이 깨진다**(아래 3번).
     그때는 페이지네이션이 필요하고, 상수 주석에 그 조건을 적어 뒀다.

6. **[닫힘]** 미발화 조회가 **판정 창에 닿지 않았다** (2026-12-07) — **창을 서버에
   넘겨 닫았다.** 같은 날 감지기의 판정 '창'을 고쳤는데(아래 4번), **그 창에 조회가
   닿는지는 아무도 안 봤다.** `list_runs`는 최근 100건을 그냥 받아 파이썬에서
   걸렀고 주석은 「'0건인가'만 보면 되므로 한 페이지면 충분하다」였다 — 그 전제가
   **발화 밀도에 의존했다.** `us_trading`은 세션당 182~190건(약 2분 간격)이라
   100건이 약 **3.3시간**뿐인데 세션은 6.5시간이다. 늦은 cron이 다음 세션 개장
   3.3시간 뒤에 떨어지면 페이지가 **현재 세션에 통째로 소진돼** 직전 세션 창에 한
   건도 안 닿고, 0건이 나와 또 거짓 알림이 된다.
   - 증거: `scripts/check_us_loop_fired.py` 에 `/created=\{window\}/` 있음
   - 실측(실제 API 재생, 구 조회 경로): 가상 런 `12-02T18:30Z` → 12-01 세션
     **0건**(페이지 最古가 `12-02T15:04Z`), `12-02T19:30Z` · `12-02T20:30Z` ·
     `12-04T19:00Z`도 전부 0건. 실제로 떨어졌던 `12-02T17:17Z`는 **n=18로 간신히**
     침묵했다 — 창 6.5시간 중 36분만 덮은 값이다. 즉 판정이 페이지 크기와 발화
     밀도에 걸려 있었다.
   - 고친 뒤 같은 시각을 실제 API로 끝까지 재생했다: 실제 거짓 알림 2건
     (`12-04T10:57Z` · `12-01T10:28Z`)과 구조적 위험 3건이 **전부 침묵**, 정시
     `12-04T22:00Z`도 침묵(회귀 없음), 그리고 **진짜 장애 `11-17T05:46Z`는 11-16
     세션 0건으로 여전히 알림**이 간다.
   - `created` 범위 필터를 쓰면 받은 100건이 **전부 창 안**이라 밀도와 무관해진다.
     100건 cap은 무해하다 — 문턱이 10이고 100 ≫ 10이라 답이 안 바뀐다. 대신
     로그가 183건을 "100건"으로 찍으면 사람이 발화가 줄었다고 오독하므로
     **"100건 이상(조회 상한)"으로 밝힌다**(`test_조회_상한에_걸린_건수를_그대로_찍지_않는다`).
   - ⚠ **이것이 거짓 알림의 두 번째 원인이었고, 저는 첫 번째만 고치고 닫았다고
     했다.** 창을 바로잡은 뒤 "실제 API로 그 창에 조회가 닿는가"를 묻지 않았다 —
     단위 테스트는 `list_runs`를 전부 가짜로 바꿔서 이 구간을 **구조적으로 못
     본다**. 문턱을 올리려고 실측하다 발견했다. 교훈: **가짜로 바꾼 경계는 그
     경계 자체를 검증하지 않는다.** 그래서 조회 URL에 창이 들어가는지를
     `urlopen`을 가로채 단언하는 테스트를 따로 뒀다.
   - ◐ 조회가 실패하면 `-1`로 침묵한다(늑대소년 방지, 의도된 설계). 실제로 이
     측정 중 8건이 전부 `-1`이 됐다 — **조회 실패와 정상 침묵이 사람 눈에 같아
     보인다.** 로그에는 구분이 남는다. 호출 수는 전과 같이 1회다.
   - ⚠ **그 `-1`의 원인을 제가 "레이트 리밋"이라고 단정해 이 자리에 적었다가
     고쳤다.** 확인하니 레이트 리밋은 `4993/5000` 남아 있었고, 실제 예외는
     로컬의 `SSL: CERTIFICATE_VERIFY_FAILED`였다. 같은 URL을 `gh api`로 부르면
     `total_count=183`이 즉시 온다 — **막힌 것은 `urllib`뿐이다.** 그래서 이
     실패는 **로컬 측정 환경 한정**이고 Actions 러너(정상 CA 번들)의 운영
     경로와 무관하다. [[fred-blocks-urllib-not-curl]]와 **같은 패턴이 같은
     기전으로 재발했다** — 그때도 urllib 타임아웃을 "원격 차단"으로 단정했고
     `curl`로는 즉시 됐다. 규칙: **전부 실패를 보면 원인을 부르기 전에 다른
     클라이언트로 같은 URL을 한 번 때려 본다.**

7. **[닫힘]** 미국 루프 미발화 감지기가 **거짓 알림**을 보냈다 (2026-12-07) —
   **판정 대상을 "직전에 끝난 세션"으로 옮겨 닫았다.**
   `check_us_loop_fired.py`가 자기 실행 시각의 ET 날짜로 세션 창을 잡았고, 근거는
   그 함수 docstring에 적힌 「이 배치는 22:00 UTC에 돈다」는 **전제**였다. 그 전제가
   깨져 있었다 — 정시 발화는 태스커 체인(`dispatch_us_eod_watchlist.py`)이고 백업
   네이티브 cron은 실측 **+4.1~23.4시간**(최근 18건 중앙값 +6.0h) 늦게 배달된다. 늦은 런이 05~11시 UTC에
   떨어지면 그 ET 날짜 세션이 **아직 열리지도 않아** 창이 통째로 미래이고, 발화가
   당연히 0건인 것을 미발화로 읽었다.
   실측: 런 142건 중 **확정 거짓 4건**(11-24 · 12-01 · 12-04 · 08-28, 전부
   `schedule` 이벤트). 예컨대 `2026-12-04T10:57Z` 런이 "12-04 세션 0건"을 보고했는데
   그날 실제 발화는 **190건**이었다. 11-16~19에 간 알림은 **진짜**였다(루프가 실제로
   0건) — 그래서 사람에게는 진짜와 거짓이 섞여 "자주 온다"로 보였다.
   **늦은 런을 건너뛰는 쪽을 택하지 않았다.** 태스커가 죽으면 정시 dispatch가 같이
   죽고, `us_trading`도 같은 dispatch로 도니 **루프와 감지기가 동시에 멈춘다** — 그때
   남는 늦은 cron 런이 진짜 장애를 알릴 **유일한 경로**다. 침묵시키면 가장 필요할 때
   감지기가 없어진다.
   배치 본체는 이미 늦게 도는 것을 견디게 돼 있었다(`us_calendar.watchlist_target_date`가
   "아직 안 끝난 가장 가까운 세션"을 찍는다). 안 맞춰져 있던 것은 **나중에 얹은
   감지기뿐**이었다.
   ⚠ **그 지연 숫자를 제가 한 번 틀렸다.** 처음에 "+3.5~8.7시간"으로 적었는데 그건
   cron 지연이 아니라 **"그 런 시각에서 세션 개장까지 남은 시간"** 열이었다. 표의
   다른 열을 같은 이름으로 불렀다. 실제 지연은 예정 22:00 UTC 대비 +4.1~23.4h다.
   `[[unsourced-number-misled-me]]`가 가리키는 실패가 같은 세션에서 재발했다 —
   **숫자를 적을 때 "무엇을 무엇에서 뺀 값인지"까지 적어야 한다.**
   고정: `tests/test_us_loop_fired_check.py` — 거짓이었던 실제 런 시각을 그대로 넣는다.
   새 테스트 5건 중 3건이 구버전 코드에서 **실패하는 것을 확인**했고, 나머지 둘은
   회귀 가드다(정시 런의 판정 불변 · 늦은 런이 진짜 미발화를 여전히 잡음).
   ◐ 같이 드러난 것 — 이 배치는 **하루 두 번 돈다**(정시 dispatch + 늦은 cron). 과거
   위험(09-01에 스크래퍼가 워치리스트를 되돌린 사고)은 `scraper.yml:212`의 소유권
   제외로 **이미 닫혀 있다**. 남는 것은 야후 1000종목 + EDGAR 조회를 하루 두 번 하는
   **낭비**뿐이고, `concurrency: us-eod-watchlist`가 직렬화하므로 경합도 아니다.

8. **[닫힘]** 실주문 호출부가 돈 경로 게이트 밖이었다 (2026-12-07) — **되유도 규칙을
   넓혀 닫았다.**
   PR #193이 C3 실주문 경로의 **가격 피드**를 바꿨는데 게이트가 `돈 경로 변경:`
   줄을 요구하지 않았다(런 `47267513125` 로그가 `배포 후 검증 지점 확인됨`에서
   끝난다). 제가 자발적으로 적었을 뿐 안 적었어도 통과했다.
   **빠진 것은 하나가 아니라 둘이었다.** 호출부를 직접 열거해 보니
   `src/pipeline/trading_cycle.py`(C1)도 같이 밖이었다 — 그쪽이 더 나쁘다.
   **매일 주문을 내는 경로**이고 파리티 배선(`universe_override`·`price_override`)이
   거기 있다. 둘 다 주문이 `run_program_trading` **안쪽**에서 나가므로 기존
   되유도 규칙("실주문 엔드포인트나 주문 TR ID를 아는 파일")에 안 걸렸다.
   손으로 두 줄 넣는 대신 **두 번째 되유도 규칙**을 뒀다 — `run_program_trading`을
   **AST로 호출**하는 파일은 전부 목록에 있어야 한다. 목록을 손으로 유지하는 것이
   이미 두 번 실패했다(12-04 `shadow.py`·`trade_executor.py`, 12-07 이 둘).
   문자열이 아니라 AST인 이유: `program_trader.py`는 그 함수를 *정의*하고
   독스트링에서 여러 번 언급하며 `buzz_baseline.py`는 주석에서 언급한다. 문자열이면
   둘이 다 걸려 "언급하면 돈 경로"가 되고 규칙이 의미를 잃는다.
   비용은 재고 받아들였다 — 90일 main first-parent 116건 중 `trade_engine.py`
   14건(12%), 이미 등재된 `program_trader.py` 11건(9.5%), `trading_cycle.py`
   1건(0.9%). "너무 자주 걸린다"는 반론이 약하다.
   ⚠ **게이트는 의례가 될 수 있다.** `돈 경로 변경: 계측만` 같은 줄을 반사적으로
   쓰면 아무것도 안 지킨다. 기계로 막을 수 없고, 가치는 그 줄이 사람 눈에 걸린다는
   것뿐이다.
   고정: `tests/test_money_path_coverage.py`(목록에 넣기 **전에** 실패하며 두 파일을
   이름으로 지목하는 것을 확인. `test_돈_경로가_걸리면_확인줄을_요구한다`에도 두
   파일을 넣어 fnmatch가 실제 게이트 발화까지 가는지 본다)
9. **[닫힘]** C3가 같은 피드까지만이었다 (2026-12-07) — **순서를 뒤집어 같은
   숫자까지 올렸다.**
   실전(`:348`)을 페이퍼(`:399`) 위로 올리고 반환 가격 맵을 `price_override`로
   넘긴다 — C1과 같은 배선이다.
   **제가 적어 둔 "몇 초"가 틀렸다.** 런 `47748587697`의 `시뮬레이터 동기화`가
   13:22:36→13:23:17로 41초인데 심별 실행 시간은 전부 0.0초 — 그 41초가 통째로
   가격·유니버스 보강이고 프로그램은 그 뒤에 자기 유니버스를 또 보강한 다음
   읽었다. 실제 간격은 **41~80초 이상**이다.
   순서를 안 바꾸고 가격을 캐시하는 안은 **기각했다** — 먼저 읽는 쪽이 페이퍼라서
   돈 경로가 낡은 값을 받는다(방향이 거꾸로).
   뒤집어도 되는 근거: 두 블록은 같은 `candidates`만 읽고 서로의 산출물을 쓰지
   않는다(`simulation_results`는 `:194`에서 확정, `paper_owned_elsewhere`는
   파라미터). `price_override`는 `:646`에서 **겹치는 종목만 덮는 오버레이**라 심을
   여럿 돌리는 C3에서도 안전하다 — 처음에 "심이 여럿이라 못 쓴다"고 봤는데 통째
   교체가 아니었다.
   **대가를 같이 넣었다.** 페이퍼 예외가 실주문 뒤에 나면 `scraper.yml:140`
   `Deploy Data`(`if: success()`)가 건너뛰어져 주문만 나간 사이클이 된다(2026-11-26,
   166런 중 성공 1건). 그래서 `try`로 삼키되, 삼키면 잡이 초록이 되어
   `Notify on failure`가 안 울리므로 `alerts.send_alert_once`(`:417`, 쿨다운 60분)로
   사람 경로에 올린다. **둘 중 하나만 하면 안 된다.**
   ⚠ 부수 효과: 오버레이가 선택심 아닌 페이퍼 심에도 겹치는 종목에 걸려 그 심의
   트레일링 고점 표본 격자가 한 번 바뀐다. 같은 엔드포인트의 수십 초 차이 값이라
   품질은 중립이거나 오히려 새 값이지만 공짜는 아니다.
   고정: `tests/test_c3_price_feed_parity.py` 3건 추가(순서 · `price_override` 배선 ·
   `try`+사람경로). **구버전 코드에 돌려 3건 전부 실패하는 것을 확인했다.**
10. **[닫힘]** C3 피드 파리티 (2026-12-04) — **양쪽을 KIS 단건 시세로 맞췄다.**
   실전에 `fetch_prices=self._fetch_kis_prices`를 전달하고(`:329`) 페이퍼는
   `allow_price_fallback=False`로 돌려(`:322`) `:637`의 KIS 블라인드 보강이 돌게
   했다. 그전까지 페이퍼는 **네이버 일봉**(F2), 실전은 **잔고 `prpr`**(F4)였고
   같은 종목 청산이 약 4시간 갈린 실측이 `program_trader.py:1315`에 있다.
   ⚠ **제 설명의 전제가 틀렸던 것을 짚어 둔다.** 사장님께 "`fetch_prices`를
   전달하면 페이퍼↔실전이 같은 가격을 본다"고 올려 결정을 받았는데, C3 페이퍼는
   `allow_price_fallback` 기본값 True로 네이버를 보고 있었다 — KIS 함수만 넘기면
   **갈림의 방향만 바뀐다.** 구현 직전에 코드를 읽어서 찾았고, 양쪽을 같이
   바꾸는 쪽으로 다시 결정을 받았다. 틀린 전제로 받은 승인으로 돈 경로를 바꾸지
   않는다.
   고정: `tests/test_c3_price_feed_parity.py`(두 인자를 AST로 단언, 각각 지워
   발화 확인). 남은 것은 항목 1이다.
11. **[닫힘]** `_enrich_universe`의 KIS 조회 실패가 조용했다 (2026-12-07) — **센다.**
   세 블록(`quote`·`tick_power`·`investor_trend`)이 모두 `except Exception: pass`라
   몇 종목이 왜 결손인지 아무 데도 안 남았다. 값을 0으로 지어내지는 않았으니
   거짓 수치는 안 생겼지만, 하류 심이 '측정 불가'로 거르는 이유를 사람이 못 봤다 —
   2026-08-19에 종목당 0~3.4%가 quote 전체 결손이던 것도 별도 조사로만 알아냈다.
   **예외만 세면 절반이다.** KIS는 `rt_cd≠0`에 빈 dict를 주고 `_get`이 재시도하지
   않으므로 가장 흔한 결손이 예외가 아니라 **빈 응답**이다(08-19의 '가짜 실패').
   둘을 따로 세고 보강 끝에 한 줄 찍는다 —
   `[Enrich] KIS 결손 6건/30종목 — quote:빈응답 2 · tick_power:Timeout 4`.
   결손 0이면 **조용하다**(매 런 찍히면 사람이 읽기를 그만둔다).
   바깥 `except`(공급자 생성 실패 = 전 종목이 per·체결강도 없이 내려간다)도 이유를
   남긴다 — 2026-08-13 실전 0체결이 그 모양이었다.
   `self.log`는 못 쓴다(ctx 없이도 불린다) → `print`.
   고정: `tests/test_enrich_failures_are_counted.py` 4건. **행동 검사다** — print
   문자열이 소스에 있는지가 아니라 그 줄이 실제로 나오는지 본다. 구버전 코드에
   돌려 **3건이 실패하는 것을 확인했다**(네 번째 '조용하다'는 미래 소음을 막는
   가드라 구버전에서도 통과한다 — 그건 이 수정을 증명하지 않는다).
12. **[닫힘]** 외부 HTTP 차단이 `net.py`의 `except Exception`에 먹힌다 (2026-12-07) —
   **그 흡수는 설계이고, 그 사실을 적어 닫았다**(`src/core/net.py` 독스트링의
   「테스트의 차단도 흡수된다」 절).
   이 함수의 실패 계약이 `None`이고 호출부 46군데가 그 계약에 기대어 있다. 테스트
   하네스를 위해 계약을 뚫으면 운영 동작이 바뀐다. `BaseException` 파생은 실측하고
   **기각했다** — pytest의 출력 캡처가 같이 깨져
   `ValueError: I/O operation on closed file`이 뜨고 실패 보고 자체를 못 만든다.
   대신 `tests/conftest.py`의 `_no_real_http_get`이 차단된 호출을 **세고 teardown에서
   그 테스트를 실패시킨다.** 먹히든 안 먹히든 보고된다. 빠져나갈 문은
   `@pytest.mark.expects_blocked_net`(이유를 독스트링에 적을 것). 가드가 실제로
   발화하는지는 `tests/test_network_blocked_in_tests.py`가 미끼 파일
   (`tests/_blocked_net_probe.py`)을 서브프로세스로 돌려 확인한다.
   그때 35건이 드러났고 **전부 처리했다.** 33건은 한 원인이었다 — 흡수 지점이
   `net.py`만이 아니라 `KISDataProvider._init_auth`에도 있어서, 생성자가 실토큰을
   부르고 자체 `except Exception`이 먹었다. 나머지 둘 중 하나는 **진짜 발견**이었다
   (`test_program_prep_budget`이 주문 루프를 한 번도 안 돌고 통과하고 있었다).
13. **[닫힘]** 2026-12-01 `peak_price`가 어느 피드로 올랐나 (2026-12-04) — **답은
   잔고조회 `prpr`이다.** 그날 프로그램 선택 심은 `sim4_bull`이고
   `needs_buzz: false`라 `trading_cycle` 경로로 돌았는데, 그 경로에
   `fetch_prices`가 붙은 커밋(PR #172)은 **같은 날 22:44에 병합됐다** — 장
   마감(15:49) 이후다. 즉 12-01 장중에는 파리티가 없었고 트레일링은 페이퍼가
   본 적 없는 스트림으로 판정됐다. 그 경로는 그날 밤 닫혔고 **남은 쌍둥이는
   항목 1(C3)뿐이다.**
   ⚠ 이 항목이 원래 적어 둔 닫는 조건은 **둘 다 틀렸다.** 인용한 원장 커밋
   `d07d457d9`는 존재하지 않고(비공개 레포에도 없다), 대조하라던
   `decisions_20261201_*_actions.csv`에는 **가격 컬럼이 아예 없다**
   (`cycle_id,ts,runner,sim,code,decision,reason,input_hash`이고 `reason`은
   `not_near_low` 같은 토큰이다). 닫는 조건이 **적혀 있었지만 실행 불가능**했다 —
   가드는 조건의 존재만 검사하고 달성 가능성은 안 본다.
14. **[닫힘]** `_enrich_universe` 224줄 미독 (2026-12-04) — 읽었고 외부 입력 5종을
   §3-3 「F1의 실체」에 올렸다. F1은 단일 피드가 아니라 **KIS 우선·네이버 폴백**이고,
   `_pace`가 전역 직렬 0.1초라 종목당 최대 0.3초가 상수로 붙는다(예산 조사의
   "종목당 0.35초"가 이 숫자다). 거기서 나온 새 결함은 항목 2다.
15. **[닫힘]** C4(예약 주문) 경로 (2026-12-04) — **지웠다.** 원장 락·pending·
   `realized_pnl`을 하나도 안 거치고 KIS에 실주문을 내는 경로였고, 막고 있던 것은
   입력이 `[]`라는 사실 하나뿐이었다. 지운 것: 라우트 둘(`/api/trade/reservation` ·
   `/api/trade/schedule`) · `trade_executor`의 집행 루프와 `main()` ·
   `load/save_reservations` · `storage_manager`의 복원 배선 · `scraper.yml`의
   기본 파일 생성 · 트립와이어 테스트.
   `trade_executor.py` 자체는 남는다 — `place_order_via_vercel`·
   `append_order_history`·`append_trade_history_csv`가 **실제 주문 경로**다.
   ⚠ 지우면서 **주석이 틀린 말을 하고 있었던 것**이 드러났다. UI 두 곳이 "부르는
   곳이 전혀 돌지 않는 legacy 스크립트뿐"이라고 적어 뒀는데, 사실
   `src/pipeline/workers/notifier.py:61`이 **장중 매 사이클** `trade_executor.main()`을
   부르고 있었다. 경로를 잠들어 보이게 만든 것은 코드가 아니라 그 문장이었다.
16. **[닫힘]** `weekly_report` (2026-12-04) — **폐기했다.** 2026-04-07 이후 8개월간
   매주 금요일 초록으로 돌며 리포트를 한 번도 만들지 않았고(글롭이 레포 루트를 보고,
   찾던 형식 `trending_integrated_YYYYMMDD_HHMMSS.csv`가 더는 생산되지 않는다)
   그동안 아무도 찾지 않았다. 자리는 일간 브리핑(12/15시)이 이미 대신하고 있었다.
   지운 것: `weekly_report.yml` · `src/weekly_reporter.py` ·
   `scripts/dispatch_weekly_report.py` · `trading.yml`의 깨우기 스텝 ·
   `session_gate`의 `WEEKLY_REPORT_*`·`weekly_report_window` · `session_router`의
   `weekly` 출력 · 관련 테스트.
   ⚠ `tests/test_email_secret_wiring.py`의 `CASES`가 2건→1건이 됐다. 손유지 목록이라
   마지막 항목이 빠지면 **0회전으로 통과**하므로, 목록을 워크플로에서 되유도하는
   비공허성 가드를 같이 넣었다(빈 목록으로 변이시켜 발화를 확인했다).
17. **[닫힘]** `scraper.yml`의 db-data 전체 트리 복원 (2026-12-04) — **그대로 두기로
   정했다.** 실측에 고장이 없다: 최근 100런 전부 성공, 소요 241~343초,
   `timeout-minutes: 20`이라 여유 14분 이상, `Fetch remote data` 40초 + `Deploy`
   108초 = 148초. trading.yml은 3분 예산이라 같은 148초가 치명적이었지만(PR #161)
   이쪽은 아니다. 그리고 **바꾸는 쪽이 위험하다** — trading의 배제 목록을 그대로
   쓰면 `post_titles_*`·`decisions_*`가 빠지는데 scraper는 그 둘을 읽고-합치고-쓴다.
   복원 안 된 채 append하면 월별 아카이브가 당일분으로 덮이거나 sparse의
   skip-worktree에 먹혀 `git add .`가 변경을 조용히 버린다(2026-08-05 심9-1 절단과
   같은 모양). 살릴 거면 scraper 전용 배제 집합을 따로 만들고 그 집합이 scraper의
   `cp` 소유권 목록과 어긋나지 않는지 테스트로 묶을 것.
18. **[닫힘]** 테스트 스위트가 외부 GET을 막지 않았다 (2026-12-04) —
   `tests/conftest.py`가 텔레그램과 외부 **POST**만 막고 조회는 열려 있어서,
   `test_eod_sim11.py`의 한 테스트가 실제 네이버를 불러 **개장 직전 시간대에
   깨졌다**(그 창에 네이버가 `volume`·`amount`를 None으로 비운다).
   `_no_real_http_get`으로 전면 차단했다 — 도입 전에 **세어 봤고**(차단을 켠 채
   전체 통과 2910건) "어떤 테스트가 의존하는지 모른다"는 걱정을 측정으로 지웠다.
   빠져나갈 문은 `@pytest.mark.allow_net`이고 그 문이 열리는지도 검사한다.
   남은 것은 항목 3(흡수가 설계라는 점을 어디에 적을지)이다.
19. **[닫힘]** TS 잔고가 예수금을 0으로 지어냈다 (2026-12-04) — 세 층이 같은 방향으로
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
