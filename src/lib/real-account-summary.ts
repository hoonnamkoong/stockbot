/**
 * 실전 계좌 화면의 요약 숫자 — 계좌 전체 / 프로그램 매매 / 턴.
 *
 * TradeClient.tsx의 renderRealPortfolioSection 머리에 47줄로 인라인돼 있던 계산이다.
 * **여기 있는 값은 전부 실제 돈이다.** 그래서 화면 테스트가 없는 UI에서도 숫자만은
 * node 테스트가 지킨다 — [[no-fabricated-financial-values]].
 *
 * 규칙: 못 구한 값은 `null`로 올린다. 호출부가 '측정 불가'로 그리게 하기 위한 것이고,
 * 0을 올리면 '손익 0원'과 구분이 사라진다.
 */

// `.ts` 확장자를 붙여야 node --test가 읽는다(sim-reset-targets.ts와 같은 이유).
import { isExitsBasis, type ProgramPosition, type ProgramTurn, type LastTurnResult } from './program-turn.ts';
import { historyWindowFloor, toYmd } from './kis-history-window.ts';

/** 종목코드 → 현재가. 잔고 응답에서 뽑는다(프로그램 원장에는 시세가 없다). */
export function buildPriceMap(holdings: any[] | null | undefined): Record<string, number> {
    const map: Record<string, number> = {};
    for (const h of holdings || []) if (h?.code) map[h.code] = Number(h.price) || 0;
    return map;
}

/**
 * 계좌 전체 요약.
 *
 * 0주 종목은 표에서 뺀다 — 매도가 체결되면 잔고 응답에 0주로 잠깐 남는다.
 * `roiPct`는 원가(평가금액 − 평가손익) 기준이고, 계산이 성립하지 않으면 `null`이다.
 */
export function summarizeAccount(balance: { deposit?: number; holdings?: any[] } | null | undefined): {
    deposit: number | null; holdings: any[]; totalEval: number; totalPL: number; roiPct: number | null;
} {
    const holdings = (balance?.holdings || []).filter((h: any) => Number(h.qty || h.quantity || 0) > 0);
    const totalEval = holdings.reduce((sum: number, h: any) => sum + ((h.price || 0) * (h.qty || 0)), 0);
    const totalPL = holdings.reduce((sum: number, h: any) => sum + (h.pl_amount || 0), 0);

    // 보유가 없으면 수익률이 0%다(포지션이 없으니 수익도 없다 — 이건 지어낸 값이 아니다).
    // 반대로 보유는 있는데 원가가 0이면 나눗셈이 성립하지 않는다 → 측정 불가.
    let roiPct: number | null = 0;
    if (totalEval > 0) {
        const costBasis = totalEval - totalPL;
        roiPct = costBasis > 0 ? (totalPL / costBasis) * 100 : null;
    }
    // 예수금은 **못 구하면 null이다.** 이 파일 머리에 적힌 규칙("못 구한 값은 null로
    // 올린다")을 이 줄만 어기고 있었다 — `?? 0`이 '필드 없음'과 '예수금 0원'을 한
    // 값으로 합쳐, 조회 실패가 화면에 '0 원'으로 찍혔다. 진짜 0원(계좌를 비운 상태)은
    // 그대로 0으로 통과한다. (2026-12-04)
    const raw = balance?.deposit;
    const deposit = typeof raw === 'number' && Number.isFinite(raw) ? raw : null;
    return { deposit, holdings, totalEval, totalPL, roiPct };
}

/**
 * 프로그램 보유 평가금액.
 *
 * [2026-08-14] 누적 수익률·누적 평가손익은 화면에서 사라졌다 — 모든 지표가 턴
 * 기준이 됐기 때문이다(summarizeTurnExits). 원장의 realized_pnl은 그대로 살아 있고
 * effective_budget(다음 주문 크기) 계산에 계속 쓰인다.
 *
 * 시세를 못 붙인 종목은 avg_price로 평가한다 — 없는 시세를 지어내지 않는다.
 */
export function summarizeProgram(args: {
    positions: Record<string, ProgramPosition>;
    prices: Record<string, number>;
}): { holdingsValue: number; hasData: boolean } {
    const entries = Object.entries(args.positions || {});
    const holdingsValue = entries.reduce((sum, [code, pos]) => {
        const px = args.prices[code];
        return sum + ((px != null && px > 0 ? px : pos.avg_price) * pos.quantity);
    }, 0);
    return { holdingsValue, hasData: entries.length > 0 };
}

export type TodaySummary = {
    /** 오늘 확정된 실현손익(원). 측정 불가면 null — 0원(매매 없음)과 구분한다. */
    pnl: number | null;
    /** 오늘 시작 자본 = budget + (누적 실현손익 − 오늘 실현손익). 측정 불가면 null. */
    capital: number | null;
    ratePct: number | null;
    measurable: boolean;
    /** 오늘 실현손익이 확정된 매도 건수. */
    sellCount: number;
    /** 실현손익을 못 붙인 오늘 매도 행의 시각. 하나라도 있으면 전체가 측정 불가다. */
    missingRoi: string[];
};

/**
 * 오늘 하루 요약 — **턴과는 다른 축이다.**
 *
 * 턴은 ON할 때마다 새로 열린다(program/route.ts POST). 그래서 하루 중간에 심을 바꾸면
 * 그 전에 번 돈이 화면에서 통째로 사라진다. 2026-12-16에 실제로 그랬다 — 오전에 번
 * 쪽이 턴 밖으로 밀려나, 하루 전체는 이익인데 화면의 턴은 손실만 보였다. 턴 회계가
 * 틀린 게 아니라 '오늘'이라는 축이 없었을 뿐이다.
 *
 * 분자는 **KIS 확정 실현손익**(`rlzt_pfls`)이다 — 증권사가 제비용까지 반영해 확정한
 * 값이라 우리 쪽 추정보다 정확하다. 원장 CSV의 매도가는 시장가 주문 시점의 추정치고
 * 실제로는 1틱 아래에서 체결된다(program_trader.py의 settle이 나중에 정정).
 *
 * 분모는 오늘 시작 자본이다. 오늘 번 돈은 누적 realized_pnl에 이미 들어 있으므로
 * 되빼서 구한다.
 *
 * 알려진 한계 둘:
 * - KIS 실현손익은 **계좌 전체**라 수동 매매가 있으면 분자에 섞인다. 반대로 분모의
 *   realized_pnl은 프로그램 매매만 세므로, 수동 매매가 있는 날은 분모가 조금 어긋난다.
 * - 체결 내역 조회 자체가 실패하면 history는 빈 배열로 오지만, 이제 그 실패는
 *   `real.ok === false`로 따로 올라온다(조회 창 `real.from`/`real.to`도 함께). 그래서 이
 *   함수의 history만 보고는 '오늘 매매 없음'과 구분되지 않는다 — 실패 판정은 호출부가
 *   `real.ok`로 한다(TradeClient가 `historyOk && today.measurable`로 막는다. 턴 쪽은
 *   summarizeTurnExits의 historyOk). 실현손익 조회만 실패한 경우는 missingRoi가 잡는다.
 */
export function summarizeToday(args: {
    history: any[] | null | undefined;
    realizedPnl: number | null | undefined;
    budget: number;
    ledgerOk: boolean;
    /** KST 기준 오늘 날짜 `YYYY-MM-DD`. 호출부가 넘긴다(서버·브라우저 시간대 차이를 막는다). */
    today: string;
}): TodaySummary {
    const rows = (args.history || []).filter(
        (h) => h?.type === 'real' && h.action === 'SELL'
            && typeof h.time === 'string' && h.time.startsWith(args.today),
    );

    const missingRoi: string[] = [];
    let pnl = 0;
    for (const h of rows) {
        const amt = h.roiAmount;
        if (typeof amt !== 'number' || !Number.isFinite(amt)) { missingRoi.push(h.time); continue; }
        pnl += amt;
    }

    // 못 구한 값은 0이 아니라 null이다. 일부만 더한 수치는 '조금 틀린 값'이 아니라
    // 거짓이다 — 빠지는 쪽이 손실이면 손해 본 날이 번 날로 보인다.
    const unmeasurable: TodaySummary = {
        pnl: null, capital: null, ratePct: null, measurable: false,
        sellCount: rows.length - missingRoi.length, missingRoi,
    };
    if (missingRoi.length > 0) return unmeasurable;
    if (!args.ledgerOk || typeof args.realizedPnl !== 'number' || !Number.isFinite(args.realizedPnl)) {
        return unmeasurable;
    }

    const capital = args.budget + (args.realizedPnl - pnl);
    if (!(capital > 0)) return unmeasurable;

    return {
        pnl, capital, ratePct: (pnl / capital) * 100, measurable: true,
        sellCount: rows.length, missingRoi,
    };
}

export type TurnExitsSummary = {
    pnl: number | null;
    ratePct: number | null;
    measurable: boolean;
    /** 손익이 확정된 매도 건수. */
    exitCount: number;
    /** roiAmount를 못 받은 매도 건수 = '정산 대기 N건'. */
    pendingCount: number;
    reason: null | 'no_scope' | 'fetch_failed' | 'window_short'
        | 'pending_roi' | 'boundary' | 'no_capital';
};

/** 시각을 `YYYY-MM-DD HH:MM:SS`로 맞춘다. startedAt은 `T` 구분, KIS 체결은 공백 구분이라
 *  문자열 비교 전에 같은 자로 맞춰야 한다(공백 < 'T'라 같은 순간이 구간 밖으로 밀린다). */
function normTs(t: string): string {
    return t.replace('T', ' ').slice(0, 19);
}

/**
 * 턴의 **확정 청산 손익** — 이 턴 구간 안에 일어난 scope 종목의 실체결 매도에서
 * 한투가 확정한 실현손익(rlzt_pfls)만 더한다. 보유분·평가손익은 보지 않는다.
 * 수동 청산도 한투 계좌 전체 기준이라 자동으로 들어온다.
 *
 * 측정 불가면 pnl·ratePct는 null이다(0이 아니다). reason 우선순위:
 * no_scope → fetch_failed → window_short → no_capital → boundary → pending_roi.
 * fetch_failed가 window_short보다 앞이라, 조회 실패 때 빈 창('')을 창으로 오해하지 않는다.
 */
export function summarizeTurnExits(args: {
    history: any[] | null | undefined;
    historyOk: boolean;
    /** 실제로 조회한 창의 시작 `YYYYMMDD`. */
    windowFrom: string | null;
    scope: string[] | null | undefined;
    startedAt: string | null;
    /** null이면 진행 중. */
    endedAt: string | null;
    capital: number;
}): TurnExitsSummary {
    const fail = (reason: NonNullable<TurnExitsSummary['reason']>, exitCount = 0, pendingCount = 0): TurnExitsSummary => (
        { pnl: null, ratePct: null, measurable: false, exitCount, pendingCount, reason }
    );

    if (!Array.isArray(args.scope) || args.scope.length === 0) return fail('no_scope');
    if (!args.historyOk || !Array.isArray(args.history)) return fail('fetch_failed');
    // 시작 시각이 없거나 조회 창보다 이르면 턴의 앞부분을 못 본 것이다.
    if (!args.startedAt || !args.windowFrom
        || args.startedAt.slice(0, 10).replace(/-/g, '') < args.windowFrom) return fail('window_short');
    if (!(args.capital > 0)) return fail('no_capital');

    const start = normTs(args.startedAt);
    // 진행 중 턴(endedAt null)은 상한이 없다 — 시작 이후 scope 매도는 전부 이 턴의 것이다.
    const end = args.endedAt ? normTs(args.endedAt) : null;
    const scope = new Set(args.scope);

    const rows = args.history.filter(
        (h) => h?.type === 'real' && h.action === 'SELL' && typeof h.time === 'string' && scope.has(h.code),
    );
    const isIn = (h: any) => { const t = normTs(h.time); return t >= start && (end === null || t <= end); };

    // 한투 버킷이 (종목, 일자) 단위라 하루치 금액이 쪼개져 귀속이 틀어진다 —
    // 같은 묶음에 구간 안과 밖이 둘 다 있으면 측정 불가.
    const groups = new Map<string, { inside: boolean; outside: boolean }>();
    for (const h of rows) {
        const key = `${h.code}|${normTs(h.time).slice(0, 10)}`;
        const g = groups.get(key) ?? { inside: false, outside: false };
        if (isIn(h)) g.inside = true; else g.outside = true;
        groups.set(key, g);
    }

    let pnl = 0;
    let exitCount = 0;
    let pendingCount = 0;
    for (const h of rows) {
        if (!isIn(h)) continue;
        const amt = h.roiAmount;
        if (typeof amt !== 'number' || !Number.isFinite(amt)) { pendingCount++; continue; }
        pnl += amt;
        exitCount++;
    }

    if (Array.from(groups.values()).some((g) => g.inside && g.outside)) return fail('boundary', exitCount, pendingCount);
    if (pendingCount > 0) return fail('pending_roi', exitCount, pendingCount);

    return { pnl, ratePct: (pnl / args.capital) * 100, measurable: true, exitCount, pendingCount, reason: null };
}

/**
 * 체결 내역을 **어느 날부터** 물어볼지. 화면이 보여 주는 모든 턴을 덮어야 한다.
 *
 * 진행 중 턴·직전 턴만 보면 `지난 턴` 20건(TURN_HISTORY_MAX)이 다음 턴이 열리는
 * 순간부터 전부 `window_short`로 떨어져, 사람이 쓰던 값이 조용히 사라진다. 그래서
 * **보여 주는 턴들의 가장 이른 시작일**까지 넓히되, 한투 기간 상한 밖으로는 못 넘는다
 * (넓히기만 하면 조회가 거절돼 체결 기록 표 전체가 죽는다 — kis-history-window.ts).
 * 상한 밖 턴만 `window_short`로 남는다. 조회 비용은 늘지만 **돈 루프가 아니라 표시 경로**다.
 *
 * @param startedAts 진행 턴·직전 턴·표시 대상 turn_history 항목의 started_at
 * @param today KST 오늘(`YYYY-MM-DD` 또는 `YYYYMMDD`)
 * @returns `YYYYMMDD`. 쓸 만한 시작일이 하나도 없으면 null(서버 기본 창을 쓴다)
 */
export function resolveHistoryWindowFrom(
    startedAts: (string | null | undefined)[],
    today: string,
): string | null {
    const ymds = startedAts.map(toYmd).filter((d): d is string => d !== null);
    if (ymds.length === 0) return null;
    const earliest = ymds.reduce((a, b) => (b < a ? b : a));
    const floor = historyWindowFloor(today);
    return floor && earliest < floor ? floor : earliest;
}

/**
 * 아직 필요한 창으로 받지 못했는가. **실패가 아니다** — 실패 문구를 지어내지 않는다.
 *
 * `undefined` = 한 번도 안 받았다. 값이 다르면 = 다른 창으로 받은 응답을 들고 있다
 * (창이 바뀌면 fetchHistory가 다시 돈다).
 */
export function isHistoryPending(
    fetchedFrom: string | null | undefined,
    wantFrom: string | null,
): boolean {
    return fetchedFrom === undefined || fetchedFrom !== wantFrom;
}

/** 오늘 패널의 표시 갈래. 조회 중과 실패를 합치지 않는다. */
export type TodayDisplay = 'loading' | 'measured' | 'unmeasurable';

/**
 * 오늘 패널 — `summarizeToday`는 history만 봐서 조회 실패를 '오늘 매매 없음(0원)'과
 * 못 가른다. 그 판정을 여기서 한 번만 한다.
 */
export function resolveTodayDisplay(args: {
    pending: boolean;
    historyOk: boolean;
    today: TodaySummary;
}): TodayDisplay {
    if (args.pending) return 'loading';
    return args.historyOk && args.today.measurable ? 'measured' : 'unmeasurable';
}

/** 턴 수치의 표시 갈래. `measured`일 때만 pnl·ratePct가 숫자다. */
export type TurnDisplay = {
    kind: 'none' | 'loading' | 'measured' | 'unmeasurable';
    /** 옛 MTM 기준으로 동결된 값인가 — 새 기준(확정 청산)과 같은 자로 비교하면 안 된다. */
    legacy: boolean;
    /** 진행 중인 턴인가. 끝난 턴에 '껐다 켜면 집계가 시작됩니다'는 틀린 조언이다. */
    live: boolean;
    pnl: number | null;
    ratePct: number | null;
    exitCount: number;
    pendingCount: number;
    reason: TurnExitsSummary['reason'];
};

/**
 * 화면이 턴 수치를 어떻게 그릴지 — **이 브랜치에서 돈 표시 판정의 마지막 층**이다.
 * JSX에 인라인돼 있던 것을 여기로 옮겼다(이 레포가 정확히 이 자리에서 두 번 깨졌다).
 *
 * 갈래 순서가 곧 규약이다:
 * 1. 턴 자체가 없으면 `none`.
 * 2. 동결된 직전 턴이 **옛 기준**이면 그때 기록된 pnl을 쓴다(`legacy`) — 조회를 기다리지
 *    않는다. 새 기준 항목의 pnl은 null(신원만 박제)이라 측정 실패로 오독되므로 보지 않는다.
 * 3. 아직 필요한 창으로 못 받았으면 `loading`. 실패가 아니다.
 * 4. 나머지는 확정 청산으로 센다(summarizeTurnExits).
 */
export function resolveTurnDisplay(args: {
    liveTurn: ProgramTurn | null | undefined;
    lastTurn: LastTurnResult | null | undefined;
    history: any[] | null | undefined;
    historyOk: boolean;
    windowFrom: string | null;
    pending: boolean;
}): TurnDisplay {
    const src = args.liveTurn ?? args.lastTurn ?? null;
    const live = !!args.liveTurn;
    const base = { legacy: false, live, pnl: null, ratePct: null, exitCount: 0, pendingCount: 0,
                   reason: null as TurnExitsSummary['reason'] };
    if (!src) return { ...base, kind: 'none' };

    const capital = Number(src.capital) || 0;
    if (!live && args.lastTurn && !isExitsBasis(args.lastTurn)) {
        const pnl = args.lastTurn.pnl ?? null;
        const measurable = pnl !== null && capital > 0;
        return { ...base, kind: measurable ? 'measured' : 'unmeasurable', legacy: true,
                 pnl: measurable ? pnl : null, ratePct: measurable ? (pnl! / capital) * 100 : null };
    }
    if (args.pending) return { ...base, kind: 'loading' };

    const exits = summarizeTurnExits({
        history: args.history, historyOk: args.historyOk, windowFrom: args.windowFrom,
        scope: src.scope ?? null,
        startedAt: src.started_at ?? null,
        endedAt: live ? null : ((args.lastTurn?.ended_at) ?? null),
        capital,
    });
    return { ...base, kind: exits.measurable ? 'measured' : 'unmeasurable',
             pnl: exits.pnl, ratePct: exits.ratePct, exitCount: exits.exitCount,
             pendingCount: exits.pendingCount, reason: exits.reason };
}
