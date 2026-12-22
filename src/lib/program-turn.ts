/**
 * 프로그램 매매 턴의 타입과 기준가. 기록은 파이썬(program_turn.py)이 원장에 한다.
 * 턴 손익은 여기서 계산하지 않는다 — 화면이 체결 내역에서 센다(summarizeTurnExits).
 */

export type ProgramTurn = {
    id: string;
    capital: number;
    basis: Record<string, number>;
    by_tag: Record<string, number>;
    active_tag: string | null;
    /** 파이썬이 매도 확정 시점에 누적하는, 이 턴에서 실제로 낸 매매 비용. */
    fees_realized?: number;
    /**
     * 턴이 열린 시각. **원장 턴에는 없다** — 파이썬 `new_turn`이 쓰지 않는다.
     * 화면이 보는 값은 `resolveLiveTurn`이 config에서 싣는다. 없으면
     * `summarizeTurnExits`가 window_short(측정 불가)로 떨어진다.
     */
    started_at?: string;
    /** 이 턴이 책임지는 종목. 파이썬이 원장에 남긴다. 구 기록에는 없다. */
    scope?: string[];
};

export type ProgramPosition = { name: string; quantity: number; avg_price: number; tag?: string };

/**
 * OFF 시점에 config에 동결되는 직전 턴 결과(표시 전용).
 * pnl === null 이면 '측정 불가'(계산에 필요한 조회가 실패/지연) — 진짜 0원 턴과 반드시 구분해 그린다.
 * degraded가 있으면 by_tag는 비어 있다(부분 합계가 전체인 것처럼 보이지 않게).
 */
/**
 * 실계좌에서 사라져 손익을 계상하지 못한 청산분.
 *
 * 프로그램이 낸 매도만 realized_pnl에 누적되므로, 수동 청산은 원장에서 포지션만
 * 빠지고 손익은 어디에도 남지 않는다. 체결가를 우리가 모르기 때문에 pnl 필드가
 * 없다 — 매입원가(cost_basis)만 적고 '미정산'으로 둔다. 값을 지어내는 대신
 * 누락 사실을 드러내기 위한 타입이다.
 */
export type UnreconciledExit = {
    /** 사라진 걸 알아챈 날. **매도일이 아니다** — 아래 since/detected_on 참고. */
    date: string;
    code: string;
    name: string;
    quantity: number;
    avg_price: number;
    cost_basis: number;
    /**
     * 실제 매도가 일어난 구간. 프로그램이 멈춰 있으면 매도일과 발견일이 벌어진다
     * (수동 매도 → 트리거가 멈춰 있어 며칠 뒤 발견). 그래서
     * 파이썬이 '마지막 완주일 ~ 발견일'을 함께 적는다. 옛 기록에는 없다.
     */
    since?: string;
    detected_on?: string;
};

export type LastTurnResult = {
    id: string;
    ended_at: string;
    /** 턴이 열린 시각. 없으면 '언제부터'를 그릴 수 없다(구 기록은 없을 수 있다). */
    started_at?: string;
    sim: string | null;
    capital: number;
    pnl: number | null;
    /** 이 턴에 실제로 낸 매매 비용. 계산 불가였으면 null. */
    fees?: number | null;
    by_tag: Record<string, number>;
    degraded?: 'ledger_unavailable' | 'prices_unavailable' | 'timeout';
    /** 이 턴이 책임지는 종목. 없으면 화면이 측정 불가로 둔다(좁은 scope로 지어내지 않는다). */
    scope?: string[];
    /** 'exits' = OFF가 턴 신원만 남기고 손익은 화면이 확정 청산으로 센다. 없으면 옛 MTM 기준. */
    basis_kind?: 'exits';
};

/** 새 기준(확정 청산)으로 동결된 턴인가. 옛 항목의 pnl과 같은 자로 비교하면 안 된다. */
export function isExitsBasis(t: LastTurnResult): boolean {
    return t.basis_kind === 'exits';
}

/**
 * 턴 기준가 = 보유 종목의 **매입 평단**. 파이썬 new_turn과 같은 규칙이다.
 *
 * ON 시점 시세로 리셋(MTM)하지 않는다 — ON 전부터 보유한 종목도 원래 매입가부터
 * 재야 KIS 종목별 ROI와 턴 손익이 정합한다. 예전에는 route가 현재가로,
 * 파이썬이 평단으로 잡아 파이썬 첫 런 전후로 같은 턴의 손익이 점프했다.
 *
 * avg_price가 0/누락이면 항목을 만들지 않는다. 0을 기준가로 넣으면
 * (현재가 - 0) * 수량, 즉 시가총액 전체가 턴 수익으로 계상된다.
 */
export function basisFromPositions(
    positions: Record<string, ProgramPosition>,
): Record<string, number> {
    const basis: Record<string, number> = {};
    for (const [code, pos] of Object.entries(positions || {})) {
        const avg = Number(pos?.avg_price) || 0;
        if (avg > 0) basis[code] = avg;
    }
    return basis;
}

/** config(`program_trading.json`)의 `turn` — ON이 열고 OFF가 지운다. 원장 턴과 다른 레코드다. */
export type ProgramTurnConfig = {
    id?: string;
    capital?: number;
    /** ON을 누른 시각(KST). **ON 시각의 권위 있는 출처** — 원장 턴에는 이 필드가 없다. */
    started_at?: string;
    /** ON 시점 보유의 매입 평단. avg_price>0만 담아 scope보다 좁다(basisFromPositions). */
    opening_basis?: Record<string, number>;
};

/**
 * config가 연 턴 + 원장이 기록한 턴 → **화면이 그릴 진행 중인 턴**.
 *
 * route GET에 인라인돼 있던 것을 여기로 옮겼다. 인라인이던 시절 `started_at`을 싣지
 * 않아 진행 중인 턴이 **항상** `window_short`(조회 창 미달)로 떨어졌다 — scope를
 * 제대로 심어도, 턴을 껐다 켜도 측정이 시작되지 않았다(2026-12-22). 단위 테스트는
 * startedAt을 직접 넘겨 전부 통과했고, 필드를 싣는 쪽을 본 테스트가 없었다.
 *
 * 두 출처를 섞는 규칙:
 * - **ON 시각은 config가 권위다.** 원장 턴에는 started_at이 아예 없다(파이썬
 *   `new_turn`이 쓰지 않는다). 파이썬이 나중에 쓰더라도 그건 첫 런 시각이지 ON 시각이
 *   아니므로 config를 우선한다. 둘 다 없으면 지어내지 않는다(화면은 측정 불가).
 * - **집계 대상(scope)은 원장이 권위다.** 턴 도중 매수가 이미 들어가 있다.
 *
 * 원장 turn은 OFF 시 지워지지 않으므로 id가 config와 같을 때만 채택한다(stale 방지).
 */
export function resolveLiveTurn(args: {
    enabled: boolean;
    cfgTurn: ProgramTurnConfig | null | undefined;
    ledgerTurn: ProgramTurn | null | undefined;
    positions: Record<string, ProgramPosition>;
}): ProgramTurn | null {
    const cfg = args.cfgTurn;
    if (!args.enabled || !cfg?.id) return null;

    const matched = args.ledgerTurn && args.ledgerTurn.id === cfg.id ? args.ledgerTurn : null;
    const startedAt = cfg.started_at ?? matched?.started_at;
    if (matched) return { ...matched, started_at: startedAt };

    // 아직 파이썬이 한 번도 안 돈 턴(ON 직후 ~ 다음 파이프라인 런, 또는 장 외 시간에 ON).
    // 기준가는 매입 평단이다(파이썬 new_turn과 동일 규칙) — config의 값을 그대로 쓴다.
    // active_tag: null이 '아직 파이썬 미실행'의 신호다(원장에 저장된 턴은 항상 태그가 있다).
    return {
        id: cfg.id,
        capital: Number(cfg.capital) || 0,
        basis: cfg.opening_basis || {},
        by_tag: {},
        active_tag: null,
        started_at: startedAt,
        // scope 정의는 파이썬 `new_turn`과 같아야 한다 — opening_basis는
        // avg_price>0만 담아 더 좁다(freezeTurn의 같은 주석 참고).
        //
        // 원장을 못 읽었으면 positions가 빈 폴백이라 scope는 []가 되고,
        // summarizeTurnExits가 빈 scope를 no_scope(측정 불가)로 받는다 — 그게
        // 맞다. 여기서 opening_basis로 메우면 ON 시점 보유로 scope가 고정돼
        // **턴 도중 매수한 종목의 청산이 합계에서 빠진 채 '측정됨'으로** 그려진다.
        // record_buy가 막은 '반쪽 scope'와 같은 모양이다(PR #229).
        scope: Object.keys(args.positions),
    };
}
