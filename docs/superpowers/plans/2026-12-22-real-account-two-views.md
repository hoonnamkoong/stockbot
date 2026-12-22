# 실계좌 화면 두 축 분리 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 실전 계좌 화면을 `계좌 실제 현황`(한투 잔고 그대로)과 `턴당 계좌`(이 턴이 책임지는 종목의 확정 청산 손익만)로 가른다.

**Architecture:** 턴 손익을 원장이 아니라 **화면이 센다.** 파이썬은 턴이 책임지는 종목 목록(`scope`)만 남기고, 한투 확정 실현손익은 이미 체결내역에 조인돼 올라오므로(`roiAmount`) 턴 구간 × scope로 걸러 합산한다. 돈 루프와 kill-switch 경로에는 조회를 한 건도 추가하지 않는다.

**Tech Stack:** Python 3.12 (pytest) · TypeScript/Next.js (node --test, `.ts` 직접 실행) · Mantine

**Spec:** `docs/superpowers/specs/2026-12-22-real-account-two-views-design.md`

## Global Constraints

- **돈 루프·kill-switch에 조회를 추가하지 않는다.** OFF는 `DISPLAY_DEADLINE_MS = 2500` 안에서 돈다.
- **조회 실패를 0으로 채우지 않는다.** 금융 수치는 "측정 불가"를 명시한다.
- **사이징용 `ledger['realized_pnl']`을 건드리지 않는다.**
- **`basis`·`by_tag`·`record_sell`·`switch_tag`·`fees_realized`를 제거하지 않는다** — 화면만 안 읽는다.
- public 레포 — 시크릿·계좌번호를 코드·테스트·로그에 싣지 않는다. 테스트 종목코드는 `005930` 같은 공개 코드만.
- 커밋 메시지는 `-F <파일>`로 넣는다. `git add`는 **파일 이름을 명시**한다(`-u`/`-A`/`.` 금지 — 작업 트리에 사용자 작업분이 있다).
- 테스트 명령: `node --test "src/**/*.test.ts"` · `python -m pytest tests/ -q`

## Review Focus

사양이 함축하지만 어느 태스크의 테스트도 안 건드리는 입력들. 각 줄의 테스트는 그 코드를 가진 태스크에 넣었다.

1. **`started_at`과 `history.time`의 형식이 다르다** — `kstTimestamp()`는 `2026-12-22T09:05:00`, KIS 체결은 `2026-12-22 09:05:00`. 문자열 비교가 조용히 틀린다. → Task 5
2. **`roiAmount === 0`은 유효값이다** — 진짜 손익 0원 매도와 `undefined`(결손)를 가른다. `!amt`로 쓰면 0이 결손이 된다. → Task 5
3. **`history`에 심 기록이 섞여 온다** — `/api/trade/history`는 실체결과 심 CSV를 합쳐 준다. 같은 코드의 심 매도가 합계에 들어가면 안 된다. → Task 5
4. **scope 종목을 턴 시작 전에 판 행** — 이전 턴의 청산이다. 구간 필터가 걸러야 한다. → Task 5
5. **연속조회가 무한 루프에 빠진다** — 같은 `NK`가 계속 오거나 `tr_cont`가 안 끝나는 응답. 페이지 상한이 필요하다. → Task 3

---

### Task 1: 턴 scope를 원장에 남긴다

**Files:**
- Modify: `src/pipeline/workers/program_turn.py` (`new_turn`, `record_buy`, `prune_basis`)
- Test: `tests/test_program_turn.py`

**Interfaces:**
- Consumes: 없음
- Produces: 원장 `turn['scope']: list[str]` — 이 턴이 책임지는 종목코드. ON 시점 보유분으로 seed되고 매수 때마다 늘며 **전량 매도돼도 안 지워진다.**

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`tests/test_program_turn.py`에 추가)

```python
def test_새_턴은_이월_종목을_scope로_잡는다():
    t = new_turn('t1', 3_000_000, {'005930': {'avg_price': 70000.0, 'quantity': 10}})
    assert t['scope'] == ['005930']


def test_매수한_종목이_scope에_들어가고_중복되지_않는다():
    t = new_turn('t1', 3_000_000, {})
    record_buy(t, '000660', 5, 200000.0, 0)
    record_buy(t, '000660', 5, 210000.0, 5)
    assert t['scope'] == ['000660']


def test_전량_매도해도_scope에서_빠지지_않는다():
    # 처분된 종목이 이 턴 소속이었는지를 사후에 알아야 화면이 손익을 귀속할 수 있다.
    t = new_turn('t1', 3_000_000, {'005930': {'avg_price': 70000.0, 'quantity': 10}})
    prune_basis(t, {})
    assert t['basis'] == {}
    assert t['scope'] == ['005930']
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/test_program_turn.py -q -k scope`
Expected: FAIL — `KeyError: 'scope'`

- [ ] **Step 3: `program_turn.py`를 고친다**

- `new_turn`: 반환 dict에 `'scope': sorted(positions)` 추가
- `record_buy`: `scope = turn.setdefault('scope', [])`, `code`가 없으면 append
- `prune_basis`: `basis`만 손대고 `scope`는 건드리지 않는다(지금 동작 그대로) — 독스트링에 **왜** 안 지우는지 한 줄 남긴다

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/test_program_turn.py tests/test_program_turn_fees.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/pipeline/workers/program_turn.py tests/test_program_turn.py
git commit -F <메시지파일>
```

---

### Task 2: 심10을 실전 선택지에서 빼고, 돌아오면 깨지는 가드를 건다

**Files:**
- Modify: `src/strategy/strategy_manifest.yaml` (`sim10_orchestrator.tradeable: true → false`)
- Modify: `src/lib/sim-registry.generated.ts` (생성물 — 손으로 고치지 말고 재생성)
- Test: `tests/test_tradeable_single_tag.py` (신규)

**Interfaces:**
- Consumes: 없음
- Produces: 없음 (불변식 고정)

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`tests/test_tradeable_single_tag.py`)

```python
"""매매 가능한 심은 턴 내내 태그가 하나여야 한다.

턴당 계좌가 '확정 청산 기준'이려면 `switch_tag`의 MTM 락인(아직 안 판 종목의
평가손익을 by_tag에 확정 귀속)이 발화하면 안 된다. 그 락인은 `_resolve_active_tag`가
sim_id가 아닌 값을 돌려줄 때만 걸린다 — 지금은 심10 하나뿐이다.
이 테스트가 깨지면 라벨과 계산이 갈린 것이다.
"""

def test_매매가능_심은_전부_자기_id를_태그로_쓴다():
    from src.strategy.registry import get_tradeable_simulator_ids
    from src.pipeline.workers.program_trader import _resolve_active_tag
    for sim_id in get_tradeable_simulator_ids():
        for snap in ({}, {'active_slot': 'daytrade'}, {'active_regime': 'BULL'}):
            assert _resolve_active_tag(sim_id, snap) == sim_id, sim_id
```

- [ ] **Step 2: 실패를 확인한다**

Run: `python -m pytest tests/test_tradeable_single_tag.py -q`
Expected: FAIL — `sim10_orchestrator`에서 `sim4_bull_daytrading`이 나온다

- [ ] **Step 3: 매니페스트를 고치고 생성물을 재생성한다**

`strategy_manifest.yaml`의 `sim10_orchestrator`만 `tradeable: false`로. 그다음
`python scripts/gen_sim_registry.py`를 돌린다 — `tests/test_sim_registry_consistency.py:161`이
매니페스트와 생성 파일의 동기화를 강제하므로 재생성 없이는 CI가 깨진다.
`src/pipeline/workers/program_turn.py`의 `switch_tag` 독스트링에 "매매 가능 심이 전부 단일
태그라 이 락인은 발화하지 않는다 — `tests/test_tradeable_single_tag.py`가 지킨다"를 한 줄 남긴다.

- [ ] **Step 4: 통과를 확인한다**

Run: `python -m pytest tests/test_tradeable_single_tag.py tests/test_sim_registry_consistency.py -q`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/strategy/strategy_manifest.yaml src/lib/sim-registry.generated.ts src/pipeline/workers/program_turn.py tests/test_tradeable_single_tag.py
git commit -F <메시지파일>
```

---

### Task 3: 한투 조회에 연속조회를 붙인다

**Files:**
- Modify: `src/lib/kis-api.ts` (`getRealTradeHistory` · `getRealizedProfitBuckets`)
- Test: `src/lib/kis-paging.test.ts` (신규)

**Interfaces:**
- Consumes: 없음
- Produces:
  ```ts
  // kis-api.ts에서 export
  export type KisPage = { rows: any[]; nextNk: string; trCont: string };
  export async function fetchAllPages(
      fetchPage: (nk: string, trCont: string) => Promise<KisPage>,
      maxPages?: number,          // 기본 20
  ): Promise<{ rows: any[]; truncated: boolean }>;
  ```
  `truncated: true`는 상한에 걸려 멈췄다는 뜻 — 호출부가 **측정 불가**로 올린다.

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`src/lib/kis-paging.test.ts`)

```ts
test('여러 페이지를 전부 합친다', async () => {
  const pages: KisPage[] = [
    { rows: [1, 2], nextNk: 'NK1', trCont: 'M' },
    { rows: [3], nextNk: '', trCont: 'D' },
  ];
  let i = 0;
  const r = await fetchAllPages(async () => pages[i++]);
  assert.deepEqual(r.rows, [1, 2, 3]);
  assert.equal(r.truncated, false);
});

test('한 페이지에서 끝나면 한 번만 부른다', async () => {
  let calls = 0;
  const r = await fetchAllPages(async () => {
    calls++; return { rows: ['a'], nextNk: '', trCont: 'D' };
  });
  assert.equal(calls, 1);
  assert.deepEqual(r.rows, ['a']);
});

// Review Focus 5
test('같은 NK가 계속 와도 상한에서 멈추고 truncated를 올린다', async () => {
  let calls = 0;
  const r = await fetchAllPages(async () => {
    calls++; return { rows: [calls], nextNk: 'SAME', trCont: 'M' };
  }, 3);
  assert.equal(calls, 3);
  assert.equal(r.truncated, true);
});
```

- [ ] **Step 2: 실패를 확인한다**

Run: `node --test src/lib/kis-paging.test.ts`
Expected: FAIL — `fetchAllPages is not a function`

- [ ] **Step 3: `fetchAllPages`를 구현하고 두 조회에 붙인다**

`tr_cont`가 `'M'`(다음 있음)인 동안 `nextNk`를 넘겨 반복한다. 멈추는 조건 셋: `trCont`가 `'M'`이
아님 · `nextNk`가 빔 · 페이지 상한 도달(이때만 `truncated: true`). 연속조회 규격(헤더 `tr_cont`,
응답의 `ctx_area_nk100`)은 **같은 파일 `:318~363`의 잔고 조회 구현을 본으로 삼는다.**
`getRealTradeHistory`와 `getRealizedProfitBuckets`의 axios 호출을 `fetchPage` 콜백으로 감싸
`fetchAllPages`에 넘긴다. 두 함수 모두 `truncated`를 호출부로 올린다.

- [ ] **Step 4: 통과를 확인한다**

Run: `node --test "src/**/*.test.ts"`
Expected: PASS (기존 테스트 포함 전부)

- [ ] **Step 5: 커밋**

```bash
git add src/lib/kis-api.ts src/lib/kis-paging.test.ts
git commit -F <메시지파일>
```

---

### Task 4: 체결내역 조회의 성공 여부와 창을 화면까지 올린다

**Files:**
- Modify: `src/lib/kis-api.ts` (`getRealTradeHistory` 반환 타입)
- Modify: `src/app/api/trade/history/route.ts` (`fetchRealHistory`, `GET`)

**Interfaces:**
- Consumes: Task 3의 `truncated`
- Produces:
  ```ts
  // getRealTradeHistory: Promise<any[]> → Promise<RealHistoryResult>
  export type RealHistoryResult = { ok: boolean; from: string; to: string; rows: any[] };
  ```
  `/api/trade/history?from=YYYYMMDD` → `{ success, count, data, real: { ok, from, to } }`.
  **`data`의 모양은 바꾸지 않는다** — 그래서 `ShowcaseClient.tsx`는 손댈 필요가 없다.
  `ok`는 조회 성공 여부다: 실패(`catch`·`rt_cd != 0`)거나 `truncated`면 `false`.

- [ ] **Step 1: 반환 타입을 바꾸고 라우트를 고친다**

`getRealTradeHistory`가 배열 대신 `RealHistoryResult`를 돌려준다. 실패 경로(`catch`,
`rt_cd !== '0'`)는 `{ ok: false, from, to, rows: [] }`. `route.ts`의 `fetchRealHistory`도
같은 모양으로 올리고, `GET`은 `req.nextUrl.searchParams.get('from')`을 `startDate`로 넘긴 뒤
응답에 `real: { ok, from, to }`를 싣는다. `allHistory`는 `realHistory.rows`로 만든다.

- [ ] **Step 2: 타입이 맞는지 확인한다**

Run: `npx tsc --noEmit`
Expected: 에러 0 — 호출부가 하나뿐이라(`route.ts:22`) 여기서 다 잡힌다.

- [ ] **Step 3: 기존 테스트가 안 깨졌는지 확인한다**

Run: `node --test "src/**/*.test.ts"` 그리고 `python -m pytest tests/ -q`
Expected: PASS

- [ ] **Step 4: 커밋**

```bash
git add src/lib/kis-api.ts src/app/api/trade/history/route.ts
git commit -F <메시지파일>
```

---

### Task 5: `summarizeTurnExits()` — 턴 확정 청산 손익

**Files:**
- Modify: `src/lib/real-account-summary.ts`
- Test: `src/lib/real-account-summary.test.ts`

**Interfaces:**
- Consumes: Task 1의 `turn['scope']`, Task 4의 `real: { ok, from, to }`
- Produces:
  ```ts
  export type TurnExitsSummary = {
      pnl: number | null;          // 측정 불가면 null
      ratePct: number | null;
      measurable: boolean;
      exitCount: number;           // 손익이 확정된 매도 건수
      pendingCount: number;        // roiAmount를 못 받은 매도 건수 = '정산 대기 N건'
      reason: null | 'no_scope' | 'fetch_failed' | 'window_short'
            | 'pending_roi' | 'boundary' | 'no_capital';
  };

  export function summarizeTurnExits(args: {
      history: any[] | null | undefined;
      historyOk: boolean;
      windowFrom: string | null;   // 'YYYYMMDD' — 실제로 조회한 창의 시작
      scope: string[] | null | undefined;
      startedAt: string | null;
      endedAt: string | null;      // null이면 진행 중
      capital: number;
      now: string;                 // KST 'YYYY-MM-DD HH:MM:SS'
  }): TurnExitsSummary;
  ```

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`real-account-summary.test.ts`에 추가)

```ts
// 기본 픽스처: 턴 2026-12-22 09:05 ~ 진행 중, scope = [005930, 000660], 원금 300만
const T = { historyOk: true, windowFrom: '20261201', scope: ['005930', '000660'],
            startedAt: '2026-12-22T09:05:00', endedAt: null, capital: 3_000_000,
            now: '2026-12-22 15:00:00' };
const sell = (code: string, time: string, roiAmount?: number) =>
  ({ type: 'real', action: 'SELL', code, time, roiAmount });

test('턴 구간 안 scope 종목의 확정 실현손익을 더한다 — 수동 매도도 센다', () => {
  const s = summarizeTurnExits({ ...T, history: [
    sell('005930', '2026-12-22 10:00:00', 50_000),
    sell('000660', '2026-12-22 14:00:00', -20_000),
  ]});
  assert.equal(s.pnl, 30_000);
  assert.equal(s.exitCount, 2);
  assert.equal(s.measurable, true);
  assert.equal(s.ratePct!.toFixed(2), '1.00');
});

test('roiAmount 0원은 유효값이다 — 결손과 구분한다', () => {               // Review Focus 2
  const s = summarizeTurnExits({ ...T, history: [sell('005930', '2026-12-22 10:00:00', 0)] });
  assert.equal(s.measurable, true);
  assert.equal(s.pnl, 0);
  assert.equal(s.pendingCount, 0);
});

test('roiAmount 결손이 하나라도 있으면 측정 불가이고 건수를 센다', () => {
  const s = summarizeTurnExits({ ...T, history: [
    sell('005930', '2026-12-22 10:00:00', 50_000),
    sell('000660', '2026-12-22 14:00:00', undefined),
  ]});
  assert.equal(s.measurable, false);
  assert.equal(s.pnl, null);
  assert.equal(s.pendingCount, 1);
  assert.equal(s.reason, 'pending_roi');
});

test('조회 실패는 매도 0건과 다르다', () => {
  assert.equal(summarizeTurnExits({ ...T, history: [], historyOk: false }).reason, 'fetch_failed');
  const none = summarizeTurnExits({ ...T, history: [] });
  assert.equal(none.measurable, true);   // 진짜 매도 0건인 턴은 0원이 맞다
  assert.equal(none.pnl, 0);
});

test('scope 밖 종목의 매도는 안 센다', () => {
  const s = summarizeTurnExits({ ...T, history: [sell('035720', '2026-12-22 10:00:00', 99_999)] });
  assert.equal(s.pnl, 0);
  assert.equal(s.exitCount, 0);
});

test('심 기록은 안 센다 — 실체결만', () => {                                // Review Focus 3
  const s = summarizeTurnExits({ ...T, history: [
    { type: 'sim_psych', action: 'SELL', code: '005930', time: '2026-12-22 10:00:00', roiAmount: 77_000 },
  ]});
  assert.equal(s.pnl, 0);
});

test('턴 시작 전 매도는 이전 턴의 것이다', () => {                           // Review Focus 4
  const s = summarizeTurnExits({ ...T, history: [sell('005930', '2026-12-22 09:04:59', 50_000)] });
  assert.equal(s.pnl, 0);
  assert.equal(s.exitCount, 0);
});

test('started_at의 T 구분자와 체결의 공백을 같은 자로 비교한다', () => {      // Review Focus 1
  const s = summarizeTurnExits({ ...T, history: [sell('005930', '2026-12-22 09:05:30', 10_000)] });
  assert.equal(s.pnl, 10_000);
});

test('같은 종목·같은 날 매도가 턴 경계를 걸치면 측정 불가', () => {
  // 한투 버킷이 (종목, 일자) 단위라 하루치 금액이 수량 비례로 쪼개진다 — 귀속이 틀어진다.
  const s = summarizeTurnExits({ ...T, history: [
    sell('005930', '2026-12-22 09:30:00', 50_000),
    sell('005930', '2026-12-22 08:50:00', 30_000),   // 턴 시작 전 = 경계를 걸쳤다
  ]});
  assert.equal(s.measurable, false);
  assert.equal(s.reason, 'boundary');
});

test('턴 시작이 조회 창보다 이르면 측정 불가', () => {
  const s = summarizeTurnExits({ ...T, windowFrom: '20261222', startedAt: '2026-12-01T09:00:00',
                                 history: [] });
  assert.equal(s.reason, 'window_short');
});

test('scope가 없는 턴은 측정 불가 — basis로 역산하지 않는다', () => {
  assert.equal(summarizeTurnExits({ ...T, scope: undefined, history: [] }).reason, 'no_scope');
  assert.equal(summarizeTurnExits({ ...T, scope: [], history: [] }).reason, 'no_scope');
});

test('원금이 0이면 수익률이 성립하지 않는다', () => {
  assert.equal(summarizeTurnExits({ ...T, capital: 0, history: [] }).reason, 'no_capital');
});

test('동결된 턴은 ended_at 이후 매도를 안 센다', () => {
  const s = summarizeTurnExits({ ...T, endedAt: '2026-12-22T11:00:00', history: [
    sell('005930', '2026-12-22 10:00:00', 50_000),
    sell('005930', '2026-12-23 10:00:00', 50_000),
  ]});
  assert.equal(s.pnl, 50_000);
});
```

- [ ] **Step 2: 실패를 확인한다**

Run: `node --test src/lib/real-account-summary.test.ts`
Expected: FAIL — `summarizeTurnExits is not a function`

- [ ] **Step 3: `summarizeTurnExits`를 구현한다**

판정 순서가 곧 `reason`의 우선순위다: `no_scope` → `fetch_failed` → `window_short` →
`no_capital` → `boundary` → `pending_roi`. 시각은 `T`를 공백으로 바꾸고 앞 19자를 잘라 비교한다
(`'2026-12-22T09:05:00'` → `'2026-12-22 09:05:00'`). 결손 판정은 `typeof amt !== 'number' ||
!Number.isFinite(amt)` — `!amt`를 쓰면 0원이 결손이 된다. 경계 판정은 scope 종목의 실체결 SELL을
`(code, 날짜)`로 묶어, 한 묶음 안에 구간 안과 밖이 **둘 다** 있으면 `boundary`다.
파일 머리의 규칙("못 구한 값은 null로 올린다")을 따라 측정 불가면 `pnl`·`ratePct`는 `null`이다.

- [ ] **Step 4: 통과를 확인한다**

Run: `node --test "src/**/*.test.ts"`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add src/lib/real-account-summary.ts src/lib/real-account-summary.test.ts
git commit -F <메시지파일>
```

---

### Task 6: OFF 동결을 턴 신원만 남기도록 줄인다

**Files:**
- Modify: `src/lib/program-turn.ts` (`LastTurnResult`, `ProgramTurn` 타입)
- Modify: `src/app/api/trade/program/route.ts` (`freezeTurn`, `GET`, ON의 턴 생성)
- Test: `src/lib/program-turn.test.ts`

**Interfaces:**
- Consumes: Task 1의 `turn['scope']`
- Produces:
  - `ProgramTurn`에 `scope?: string[]`
  - `LastTurnResult`에 `scope?: string[]` · `basis_kind?: 'exits'`
  - `GET /api/trade/program`의 `last_turn_result`·`turn_history` 항목이 `scope`와 `basis_kind`를 싣는다

- [ ] **Step 1: 실패하는 테스트를 쓴다** (`program-turn.test.ts`에 추가)

```ts
test('기준 마커가 없는 옛 턴 이력과 새 턴을 구분할 수 있다', () => {
  // 옛 항목은 미실현 포함 MTM 기준이라 새 값과 같은 자로 비교하면 안 된다.
  const old = { id: 't0', ended_at: '2026-12-01T15:30:00', capital: 3e6, pnl: 12345, by_tag: {} };
  const neu = { id: 't1', ended_at: '2026-12-22T15:30:00', capital: 3e6, pnl: null,
                by_tag: {}, scope: ['005930'], basis_kind: 'exits' as const };
  assert.equal(isExitsBasis(old as any), false);
  assert.equal(isExitsBasis(neu), true);
});
```

- [ ] **Step 2: 실패를 확인한다**

Run: `node --test src/lib/program-turn.test.ts`
Expected: FAIL — `isExitsBasis is not a function`

- [ ] **Step 3: 타입과 라우트를 고친다**

`program-turn.ts`에 `isExitsBasis(t: LastTurnResult): boolean`(= `t.basis_kind === 'exits'`)를
추가하고 두 타입에 위 필드를 넣는다. `route.ts`:
- `freezeTurn`에서 **`getLivePrices()`와 `computeTurnPnl` 호출만 없앤다.**
  `getPositions()`와 데드라인(`withDeadline`)은 **유지한다** — 원장 읽기는 `GET`이 매 페이지
  로드마다 이미 하는 GitHub 1회이고, 무엇보다 `matched.scope`의 **유일한 출처**다.
  사양 7-5가 비용으로 지목한 건 한투 왕복 2회지 원장 읽기가 아니다.
  `scope` 산정:
  - 원장 turn이 매치(`turn.id === cfgTurn.id`) → `matched.scope`
  - 매치 안 되지만 원장 읽기 성공 → `Object.keys(cfgTurn.opening_basis || {})`
  - 원장 읽기 실패·데드라인 초과 → **`scope`를 싣지 않는다**(화면이 `no_scope` → 측정 불가).
    좁은 scope로 '측정됨'처럼 보이게 하는 것이 안티목표 A4다.
  결과는 `{ id, started_at, ended_at, sim, capital, scope, basis_kind: 'exits' }`.
- ON의 턴 생성(`:324`)에 `scope: Object.keys(opened.opening_basis)`를 넣는다.
- `GET`의 폴백 턴(`:205`)도 `scope: Object.keys(cfgTurn.opening_basis || {})`.
- 원장 turn을 채택하는 경로는 Task 1이 넣은 `scope`를 그대로 쓴다.

`basisFromPositions`는 **지우지 않는다** — ON에서 계속 쓴다.
`computeTurnPnl`은 **이 태스크에서는 건드리지 않는다**(아직 자기 테스트가 참조한다).
Task 7 Step 2가 테스트와 함께 지운다 — Global Constraints의 보존 목록 5개
(`basis`·`by_tag`·`record_sell`·`switch_tag`·`fees_realized`)는 전부 **파이썬 원장** 항목이고
`computeTurnPnl`은 거기 없다.

- [ ] **Step 4: 통과를 확인한다**

Run: `node --test "src/**/*.test.ts"` · `npx tsc --noEmit`
Expected: PASS · 에러 0

- [ ] **Step 5: 커밋**

```bash
git add src/lib/program-turn.ts src/lib/program-turn.test.ts src/app/api/trade/program/route.ts
git commit -F <메시지파일>
```

---

### Task 7: 화면 — 두 축의 제목과 칸을 바꾼다

**Files:**
- Modify: `src/app/trade/TradeClient.tsx` (`renderRealPortfolioSection`, `fetchHistory`)

**Interfaces:**
- Consumes: Task 4의 `real: { ok, from, to }`, Task 5의 `summarizeTurnExits`, Task 6의 `scope`·`isExitsBasis`
- Produces: 없음(최종 소비자)

- [ ] **Step 1: 배선한다**

- `fetchHistory`가 `data.real`을 함께 상태에 담는다. 창을 턴 시작일까지 넓힌다:
  `?from=` = (진행 중 턴의 `started_at`) ?? (`last_turn_result.started_at`) 의 `YYYYMMDD`.
  **둘 다 없을 때만 생략한다.** OFF 직후 동결된 턴도 창 안에 들어와야 한다 — 안 그러면
  7-5가 "화면이 그때그때 다시 센다"고 한 그 숫자가 OFF 순간 사라진다.
  더 오래된 `turn_history` 항목은 창 밖이라 숫자를 만들지 않는다(A2: 0으로 채우지 않는다).
- `summarizeTurn` 호출을 `summarizeTurnExits`로 갈아끼운다.
- 라벨: `계좌 전체` → `계좌 실제 현황`. 턴 Divider → `턴당 계좌 · 확정 청산 기준 · MM-DD HH:MM ~ 진행 중|종료`.
- 턴 4칸: `수익률`(그대로) · `평가손익 (net)` → `확정 손익` + 캡션 `한투 확정 실현손익 기준 (제비용 차감 후)`(수수료 줄 제거) · `보유 종목 총액` → `미청산 보유액` + 캡션 `아직 턴 수치에 안 들어감` · `원금`(그대로).
- **전략별 기여도 블록 제거**(`turn.tagRows` 사용처 전체). `tagLabel`이 그 블록에서만 쓰이면 같이 지운다 — 내 변경이 만든 고아다.
- `지난 턴` 목록: 수수료 표기 제거. `isExitsBasis`가 false인 항목에 `구 기준(미실현 포함)`을 붙인다.
- `오늘 확정 실현손익` 패널은 남기되 캡션에 모집단 차이를 적는다(오늘=계좌 전체 / 턴=턴 종목).
- `reason`별 문구: `no_scope` → `턴을 껐다 켜면 집계가 시작됩니다` · `fetch_failed` → `체결 내역을 조회하지 못했습니다` · `window_short` → `조회 창이 턴을 덮지 못합니다` · `boundary` → `같은 날 두 턴이 같은 종목을 팔아 귀속을 특정할 수 없습니다` · `pending_roi` → `측정 불가` + `정산 대기 N건`.

- [ ] **Step 2: 내 변경이 만든 고아를 치운다**

Task 6과 7이 `summarizeTurn`(real-account-summary.ts)과 `computeTurnPnl`(program-turn.ts)의
**마지막 호출부를 없앤다.** 둘 다 미실현을 더하는 계산이라 남겨 두면 나중에 실수로 다시
불린다 — 돈 경로 파일에 쓰이지 않는 손익 계산기를 두지 않는다. 각자의 테스트와 함께 지운다
(`summarizeTurn`·`computeTurnPnl` 관련 test 케이스, `TurnSummary`·`TurnResult` 타입).

**지우지 않는 것:** `basisFromPositions`(ON에서 계속 쓴다) · `summarizeAccount` ·
`summarizeProgram` · `summarizeToday` · `buildPriceMap`, 그리고 파이썬 쪽 `basis`·`by_tag`·
`record_sell`·`switch_tag`·`fees_realized` 전부(Global Constraints). 확인:
`grep -rn "summarizeTurn\b\|computeTurnPnl" src/ | grep -v node_modules` 가 0건.

- [ ] **Step 3: 타입·빌드를 확인한다**

Run: `npx tsc --noEmit` 그리고 `npm run build`
Expected: 에러 0

- [ ] **Step 4: 전체 테스트**

Run: `node --test "src/**/*.test.ts"` 그리고 `python -m pytest tests/ -q`
Expected: 전부 PASS

- [ ] **Step 5: 커밋**

```bash
git add src/app/trade/TradeClient.tsx src/lib/real-account-summary.ts src/lib/real-account-summary.test.ts src/lib/program-turn.ts src/lib/program-turn.test.ts
git commit -F <메시지파일>
```

---

## 배포 후 검증 지점 (PR 본문에 옮길 것)

| 볼 것 | 어디서 | 통과 기준 |
|---|---|---|
| 턴 수치가 한투 앱과 맞나 | 화면 `확정 손익` vs 한투 앱 기간 실현손익 | 금액 일치(제비용 차감 후) |
| 심10이 드롭다운에서 빠졌나 | 실전 계좌 화면 `프로그램 선택` | 목록에 없음. 심4-2는 그대로 ON |
| 연속조회가 도나 | Vercel 로그 `[KIS-API] 체결 내역 조회` | 2페이지 이상인 날 `truncated` 없이 전부 수집 |
| 한투 기간 상한 | 턴 시작일을 넓게 준 실호출 | 상한 초과 시 `window_short`로 떨어지는지 |
| 옛 턴 이력 | `지난 턴` 목록 | 옛 항목에 `구 기준(미실현 포함)` 표기 |
