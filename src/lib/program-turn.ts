/**
 * 프로그램 매매 턴 손익 표시 계산 (route의 OFF 동결 + 프론트 실시간 표시 공용).
 *
 * 기록은 파이썬(program_turn.py)이 원장에 한다. 여기서는 확정분(by_tag)에
 * 현재 보유분의 미실현(현재가 − 기준가)을 얹어 '지금 시점의 턴 손익'을 만든다.
 */

export type ProgramTurn = {
    id: string;
    capital: number;
    basis: Record<string, number>;
    by_tag: Record<string, number>;
    active_tag: string | null;
    /** 파이썬이 매도 확정 시점에 누적하는, 이 턴에서 실제로 낸 매매 비용. */
    fees_realized?: number;
    /** 턴이 열린 시각. 구 기록에는 없을 수 있다. */
    started_at?: string;
    /** 이 턴이 책임지는 종목. 파이썬이 원장에 남긴다. 구 기록에는 없다. */
    scope?: string[];
};

export type ProgramPosition = { name: string; quantity: number; avg_price: number; tag?: string };

/** 원장이 실어 보내는 수수료 요율 사본. 정의는 src/trade/fees.py 하나뿐이다. */
export type FeeRates = { buy: number; sell: number; tax: number };

export type TurnResult = {
    pnl: number;
    byTag: Record<string, number>;
    /** 이 턴에 실제로 낸 비용. 요율을 못 받았으면 null(= 측정 불가). */
    fees: number | null;
    /**
     * 양수 시세를 못 붙여 손익을 **안 센** 보유 종목 코드.
     *
     * 비어 있지 않으면 `pnl`은 반쪽짜리 합계다. 건너뛰는 것 자체는 맞지만(0원으로
     * 계상하지 않는다) 그 사실이 위로 안 올라가면 화면이 반쪽을 '측정됨'으로
     * 그린다 — 2026-12-16 실측에서 2종목 중 손실 종목 하나가 빠지자 턴 수익률이
     * 0.10% → 1.50%로 부풀었다. 그래서 세어서 함께 낸다.
     */
    missingPrices: string[];
};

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
 * 턴 손익 = 확정분(by_tag) + 보유분 미실현(각 종목의 tag에 귀속) − 보유분 매수 수수료.
 * 시세를 못 구한 종목은 기여분 0으로 처리한다(기존 프로그램 평가손익 계산과 동일한 폴백).
 *
 * 확정분(by_tag)은 파이썬이 매도 정산 시점에 이미 수수료·세금을 뺀 net이다. 미실현은
 * 아직 안 판 포지션이라 gross인데, 여기서 눈금을 맞추려고 '이미 낸 매수 수수료'만
 * 뺀다. 아직 안 낸 매도 수수료·거래세는 빼지 않는다 — 안 낸 돈이다.
 */
export function computeTurnPnl(
    turn: ProgramTurn | null | undefined,
    positions: Record<string, ProgramPosition>,
    prices: Record<string, number>,
    feeRates?: FeeRates,
): TurnResult {
    if (!turn || !turn.id) return { pnl: 0, byTag: {}, fees: feeRates ? 0 : null, missingPrices: [] };

    const byTag: Record<string, number> = { ...(turn.by_tag || {}) };
    const basis = turn.basis || {};
    let holdingFee = 0;
    const missingPrices: string[] = [];

    for (const [code, pos] of Object.entries(positions || {})) {
        const px = Number(prices[code]) || 0;
        if (px <= 0) { missingPrices.push(code); continue; }
        // ||(falsy 폴백): 파이썬 new_turn()의 `or` 체인과 동일. basis에 0이 들어오면
        // ??는 0을 통과시켜 (px-0)*qty = 시가총액 전체가 턴 수익으로 계상된다.
        const b = Number(basis[code] || px);
        const tag = pos.tag || turn.active_tag || 'unknown';
        const fee = feeRates ? pos.quantity * Number(pos.avg_price || 0) * feeRates.buy : 0;
        holdingFee += fee;
        byTag[tag] = (byTag[tag] || 0) + (px - b) * pos.quantity - fee;
    }

    const pnl = Object.values(byTag).reduce((s, v) => s + v, 0);
    // 실현 비용(turn.fees_realized)은 파이썬이 원장에 누적해 둔 값이다.
    const fees = feeRates ? (Number(turn.fees_realized) || 0) + holdingFee : null;
    return { pnl, byTag, fees, missingPrices };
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
