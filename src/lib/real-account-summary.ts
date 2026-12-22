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
import { computeTurnPnl, type FeeRates, type LastTurnResult, type ProgramPosition, type ProgramTurn } from './program-turn.ts';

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
 * 기준이 됐기 때문이다(summarizeTurn). 원장의 realized_pnl은 그대로 살아 있고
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

export type TurnSummary = {
    /** 표시할 턴이 아예 없다 — "껐다 켜면 시작". */
    has: boolean;
    /** ON이라 원장 turn으로 실시간 계산 중(항상 측정 가능). false면 동결된 직전 턴. */
    isLive: boolean;
    capital: number;
    /**
     * 원금이 없거나, 직전 턴이 조회 실패로 동결됐거나, **보유 중 시세를 못 붙인
     * 종목이 있다** → 0%가 아니라 측정 불가.
     */
    measurable: boolean;
    /** 파이썬이 이 턴을 아직 한 번도 안 돌았다 — 전략별 귀속이 미확정. */
    pendingFirstRun: boolean;
    pnl: number;
    ratePct: number;
    byTag: Record<string, number>;
    /** 이 턴에 실제로 낸 매매 비용. 요율을 못 받았으면 null(측정 불가). */
    fees: number | null;
    /** 턴이 열린 시각. 구 기록에는 없을 수 있다. */
    startedAt: string | null;
    /** 손익 0인 태그는 빼고 큰 순서. 합계가 턴 수익률이다. */
    tagRows: [string, number][];
};

/**
 * 턴 요약. ON이면 원장 turn으로 실시간, OFF면 config에 동결된 직전 턴이다.
 *
 * 직전 턴의 `pnl === null`은 OFF 시점 조회 실패다 — 진짜 0원 턴과 반드시 구분한다.
 *
 * 실시간 쪽도 같다: 보유 중 하나라도 시세를 못 붙이면 그 종목의 미실현이 합계에서
 * 통째로 빠지므로 **측정 불가**다. 2026-12-16까지는 ON이면 무조건 측정됐다고 말해,
 * 같은 턴이 시세 결손 하나로 0.10% 대신 1.50%로 그려졌다(실측).
 *
 * 원장에는 실계좌에 있는 종목만 남으므로(program_trader.py의 kept 필터) 시세가 안
 * 붙는 경우는 ①잔고 조회 실패 ②수동 청산 후 파이썬이 아직 안 돈 창 둘뿐이고,
 * 둘 다 수익률을 믿으면 안 되는 상태다 — ②는 손실만 빠져 수익률이 좋아 보인다.
 */
export function summarizeTurn(args: {
    turn: ProgramTurn | null;
    lastTurn: LastTurnResult | null;
    positions: Record<string, ProgramPosition>;
    prices: Record<string, number>;
    programEnabled: boolean;
    feeRates?: FeeRates;
}): TurnSummary {
    const live = args.turn ? computeTurnPnl(args.turn, args.positions, args.prices, args.feeRates) : null;
    const isLive = args.programEnabled && !!args.turn;
    const capital = args.turn?.capital ?? args.lastTurn?.capital ?? 0;
    const pnl = live ? live.pnl : (args.lastTurn?.pnl ?? 0);
    const byTag = live ? live.byTag : (args.lastTurn?.by_tag ?? {});
    const fees = live ? live.fees : (args.lastTurn?.fees ?? null);

    return {
        has: !!args.turn || !!args.lastTurn,
        isLive,
        capital,
        measurable: (isLive ? !!live && live.missingPrices.length === 0 : args.lastTurn?.pnl != null)
            && capital > 0,
        pendingFirstRun: isLive && args.turn?.active_tag == null,
        pnl,
        ratePct: capital > 0 ? (pnl / capital) * 100 : 0,
        byTag,
        fees,
        startedAt: (args.turn as any)?.started_at ?? args.lastTurn?.started_at ?? null,
        tagRows: Object.entries(byTag).filter(([, v]) => v !== 0).sort((a, b) => b[1] - a[1]),
    };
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
 *   함수의 history만 보고는 '오늘 매매 없음'과 구분되지 않으니, 실패 판정은 호출부가
 *   `real.ok`로 해야 한다(TradeClient는 아직 안 쓴다 — Task 7에서 배선. 턴 쪽은
 *   summarizeTurnExits의 historyOk). 실현손익 조회만 실패한
 *   경우는 missingRoi가 잡는다.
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
