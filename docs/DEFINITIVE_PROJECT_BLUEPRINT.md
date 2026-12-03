# 🏛️ Stock-Analysis & Auto-Trading Robot: 최종 기술 정의서 (Definitive Blueprint)

> ## ⚠️ 이 문서는 현행 시스템이 아니다 — 2026-04-08 기준 (8개월 전)
>
> **정본은 레포 루트의 `CONTEXT.md`다. 이 문서를 근거로 코드를 판단하지 말 것.**
>
> 아래 내용은 2026-04 당시의 구조이며, 그 뒤 구조 재편(`src/pipeline/`·`src/strategy/`
> 도입, 심 17개 체계, db-data 브랜치 운용)으로 **상당 부분이 사실과 다르다.**
> 특히 다음은 지금과 다르다 — Vercel이 KIS와 직결한다는 서술, 대상 종목 70개,
> `gemini_portfolio.json`이 SSOT, 익절 20%/손절 −7% 고정, Mantine UI.
> `data/portfolio_virtual.json`(§데이터 소스)도 **2026-12-03 PR #180으로 삭제됐다** —
> 파일·writer 분기·reader가 전부 없다. 살아 있는 페이퍼 장부는 파이썬 쪽
> `virtual_portfolio.json`이다.
>
> 본문의 그 줄들은 **고치지 않는다.** 2026-04에는 사실이었고, 역사 기록을 현재형으로
> 바꾸면 이력이 사라진다. 어긋난 것은 이 경고문에 쌓는다.
>
> 이 문서가 스스로 "100% 명문화", "동일하게 재구축할 수 있음을 보증"이라고
> 선언하더라도 **그 보증은 2026-04에만 유효했다.** 내용을 역사 기록으로만 읽을 것.
>
> 보존 이유: 설계 의도와 초기 알고리즘 파라미터의 이력이 남아 있어서다. 삭제하지 않는다.

---

본 문서는 프로젝트의 모든 로직, 알고리즘, UI 구성 및 자동화 체계를 100% 명문화한 "Reconstruction Guide"입니다. 본 문서를 통해 제3의 개발자가 시스템을 처음부터 끝까지 동일하게 재구축할 수 있음을 보증합니다.

---

## 1. 전역 시스템 아키텍처 (Global Architecture)

시스템은 분산형 하이브리드 자동화 구조를 가집니다.

- **Trigger Layer**: `Tasker (Android)` 또는 `Cron Job`이 Vercel API(`/api/trade/schedule` 등) 호출.
- **Execution Layer**: `Vercel Server (Next.js)`가 한국투자증권(KIS) REST API와 **직접 통신**. (중간 매개체 없이 서버-to-서버 직결)
- **Intelligence Layer**: `Gemini 1.5 Pro/Flash` API를 통해 실시간 전략 수립 및 거래 리포트 자동 생성.
- **Storage Layer**: 로컬 파일 시스템(`data/*.json`)을 **Single Source of Truth (SSOT)**로 활용. 
- **Presentation Layer**: `Next.js 14` 대시보드가 통합 API(`/api/portfolio/[type]`)를 통해 실시간 데이터 렌더링.

---

## 2. 데이터 수집 엔진 (Scraper Specifications)

### 2.1 타겟 및 범위
- **플랫폼**: 네이버 금융 (finance.naver.com)
- **대상**: KOSPI/KOSDAQ 전일 대비 상승률 상위(sise_rise) 각각 **35개**, 총 70개 종목.
- **수집량**: 각 종목당 네이버 종목토론실 게시글 최근 **800개**.

### 2.2 상세 알고리즘
- **셀렉터**: 
  - 종목 리스트: `table.type_2 > tr`
  - 종목 정보: `td[1]`(이름/코드), `td[2]`(현재가), `td[4]`(등락률)
- **시간 필터**: 게시글 작성 시각이 당일 **08:00 KST** 이후인 것만 수집.
- **안티-블로킹**: 
  - `User-Agent` 랜덤화.
  - 페이지 전환 시 **0.5초** `time.sleep` 적용.
  - ETF/ETN 종목 제외 (KODEX, TIGER, ACE 등 키워드 필터링).

---

## 3. 지능형 분석 엔진 (Analysis & Intelligence)

### 3.1 가중치 감성 분석 (Weighted Sentiment Model)
각 게시물의 중요도를 아래 공식으로 산출하여 분석에 반영합니다.
- **게시물 점수**: `Score = (조회수) + (공감수 * 30)`
- **점수 보정**:
  - **Penalty**: 본문 내용 50자 미만 혹은 2줄 이하 시 점수 **-80% (0.2 곱함)**.
  - **Bonus**: 본문에 **예측성 키워드** 포함 시 **+2000점**.
    - **예측 키워드 예시**: `목표`, `예상`, `전망`, `분석`, `이유`
- **감성 분석 키워드**:
  - **Positive (긍정)**: `상승`, `급등`, `호재`, `대박`, `매수`, `가즈아`, `축하`, `수익`, `기대`, `찬티`
  - **Negative (부정)**: `하락`, `폭락`, `악재`, `손절`, `매도`, `망`, `개미털기`, `설거지`, `폭망`, `안티`
- **콘텐츠 요약**: 점수 상위 **4개** 게시물의 제목을 추출하여 `posts_summary` 생성.

### 3.2 핵심 지표 알고리즘
- **PQI (Post Quality Index)**: `(총 공감수 / 총 조회수) * 100`. 커뮤니티 신뢰도 측정 지표.
- **Anti-FOMO**: 과거 5일간 누적 상승률이 **50%** 초과 시 추천 제외.
- **외인 Divergence**: 외국인 지분율이 전일 대비 하락했으나 주가가 상승 중인 경우 "수급 이탈"로 판단.

---

## 4. 텔레그램 알림 체계 (Sentinel-V)

### 4.1 알림 유형 및 조건
1. **[BUY_SIGNAL]**: Gemini AI가 승인(`APPROVED`)하고 `SPARK_POSTS_MIN` (400건) 이상 발생 시.
2. **[Advisory: Trailing Stop]**: 최고점 대비 **-4%** 하락 시 이익 실현 알림.
3. **[Advisory: Stop Loss]**: 매수가 대비 **-5%** 하락 시 손절 알림.
4. **[Advisory: Overheat]**: 게시글 **800건** 초과 시 과열 경고.

---

## 5. 포트폴리오 및 매매 로직 (Portfolio Logic)

- **초기 자본**: 3,000,000 KRW (가상).
- **데이터 소스**: `data/portfolio_virtual.json` (단립 소스 관리).
- **종목 비중**: 자산 대비 최대 **20%** 배분.
- **BULL**: 익절 20%, 손절 -7%, 보유 10일.
- **BEAR/NEUTRAL**: 익절 10%, 손절 -5%, 보유 7일.
- **수수료 체계**: 매수 0.015%, 매도 0.2115% (제비용 포함).

### 5.2 KIS 실거래 인증 (`auth.py`)
- **토큰 관리**: `issued_at`를 파일에 기록하여 24시간 내 동일 날짜일 경우 재발급 없이 기존 토큰 사용.
- **자동 갱신**: API 호출 중 `401 Unauthorized` 발생 시 토큰 파일을 삭제하고 즉시 재발급 프로세스 진입.

---

## 6. 웹 대시보드 인터페이스 (Web UI)

### 6.1 기술 스택: Next.js 14 + Mantine 7.x
- **Trade Page (`/trade`)**:
  - 잔고 조회: 통합 API `/api/portfolio/[type]` (real, virtual) 연동.
  - 주문 폼: 일반 주문 및 **PIN 번호(4자리)** 기반 보안 확인.
  - 가상/실전 모드 선택: `isVirtual` 플래그를 통한 백엔드 분기 처리.
- **Research Page (`/research`)**:
  - 히스토리 뷰어: `reports.json`을 통해 과거 엑셀/JSON 리포트 인덱싱.
  - 시각화: `Sparkline` 컴포넌트를 사용하여 5일간의 **가격-거래량-토론량** 추이 차트 제공.

---

## 7. 데이터 스키마 (Data Schemas)

### 7.1 `reports.json`
```json
[
  { "type": "daily", "date": "YYYY-MM-DD HH:MM", "filename": "...", "count": 100, "timestamp": 12345 }
]
```

### 7.2 `gemini_portfolio.json`
```json
{
  "cash": 3000000,
  "holdings": { "CODE": { "qty": 10, "avg_price": 1000, "days_held": 2, "name": "..." } },
  "trade_log": [], "market_regime": "NEUTRAL"
}
```

---

## 8. 환경 설정 (Environment Variables)
- `KIS_APP_KEY / KIS_APP_SECRET`: 실거래용.
- `TELEGRAM_BOT_TOKEN / CHAT_ID`: 알림 시스템용.
- `GEMINI_API_KEY`: 전략 Advisor 및 요약용.
- `GITHUB_PAT`: 데이터 저장 및 Actions 실행용.
