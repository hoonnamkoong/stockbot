import { NextRequest, NextResponse } from 'next/server';
import { getToken } from 'next-auth/jwt';
import { getRealTradeHistory, type RealHistoryResult } from '@/lib/kis-api';
import { visibleTradeHistory } from '@/lib/trade-auth';
import { SIM_REGISTRY } from '@/lib/sim-registry.generated';
import { createBucketCache, dbDataUrl } from '@/lib/db-data';
import { parseSimHistoryCsv } from '@/lib/trade-history-csv';

/**
 * [V50.2] Trading History API (Refactored)
 * - 실거래(real): KIS API 직접 조회
 * - 시뮬레이터: GitHub db-data 브랜치 CSV 파싱
 */

export const dynamic = 'force-dynamic';

/**
 * KIS API를 통해 실제 체결 내역을 가져옵니다.
 */
async function fetchRealHistory(startDate?: string): Promise<RealHistoryResult> {
    try {
        return await getRealTradeHistory(startDate);
    } catch (e: any) {
        console.error('[HistoryAPI] KIS 실거래 조회 실패:', e.message);
        return { ok: false, from: '', to: '', rows: [] };
    }
}

/**
 * GitHub에서 특정 시뮬레이터의 CSV 파일을 가져와 파싱합니다.
 */
async function fetchSimHistory(fileInfo: { type: string, name: string }) {
    try {
        const res = await fetch(dbDataUrl(fileInfo.name), { cache: 'no-store' });
        if (!res.ok) return [];

        // 파싱은 lib이 한다(테스트 있음). 여기 있던 split(',') 파서는 따옴표 안의
        // 콤마를 구분자로 봐서 판단 사유를 첫 콤마에서 잘랐다.
        return parseSimHistoryCsv(await res.text(), fileInfo.type);
    } catch (err) {
        console.error(`[HistoryAPI] Error fetching ${fileInfo.name}:`, err);
        return [];
    }
}

/**
 * 심 매매 기록(GitHub CSV 12개)만 신선도 버킷 단위로 재사용한다.
 *
 * **실거래(KIS)는 캐시하지 않는다.** 자기 체결이 화면에 늦게 뜨는 것은 다른 종류의
 * 문제라 30초라도 미룰 이유가 없다. 심 CSV는 10분마다 도는 파이프라인이 쓴다.
 */
const loadSimHistories = createBucketCache(async () => {
    // type은 매니페스트 id다 — 대시보드 카드가 이 값으로 자기 기록을 골라낸다.
    // 손으로 적던 시절 심8·심9·심9-1이 빠져 있어 그 셋의 기록 표가 늘 비어 있었다.
    // 은퇴한 심(sim_original·conservative·aggressive)도 여기서 함께 사라진다 —
    // 매니페스트에 없고 화면 어디도 그 type을 참조하지 않는 죽은 fetch였다.
    const simFiles = SIM_REGISTRY.map((s) => ({ type: s.id, name: s.csvFile }));
    const histories = await Promise.all(simFiles.map(file => fetchSimHistory(file)));
    return histories.flat();
});

export async function GET(req: NextRequest) {
    try {
        // 심 기록은 db-data(공개 브랜치)가 원본이라 누구나 봐도 되지만, 실체결은
        // 세션이 있어야 한다. 세션이 없으면 KIS 조회 자체를 하지 않는다 —
        // 공개 트래픽이 실계좌 조회 쿼터를 태우는 것도 막는다.
        const hasSession = !!(await getToken({ req, secret: process.env.NEXTAUTH_SECRET }));

        // 클라이언트 값이 KIS 파라미터로 들어가므로 YYYYMMDD가 아니면 기본 창으로 떨어뜨린다.
        const fromParam = req.nextUrl.searchParams.get('from');
        const startDate = fromParam && /^\d{8}$/.test(fromParam) ? fromParam : undefined;

        // 세션이 없으면 조회하지 않았다 = '0건 성공'이 아니라 측정하지 않음 → ok:false.
        const noSession: RealHistoryResult = { ok: false, from: '', to: '', rows: [] };
        const [realHistory, simHistory] = await Promise.all([
            hasSession ? fetchRealHistory(startDate) : Promise.resolve(noSession),
            loadSimHistories(),
        ]);

        const allHistory = visibleTradeHistory({ hasSession, real: realHistory.rows, sim: simHistory });

        // 시간순 정렬 (최신 → 과거)
        allHistory.sort((a, b) => {
            const timeA = new Date(a.time).getTime();
            const timeB = new Date(b.time).getTime();
            return isNaN(timeB) || isNaN(timeA) ? 0 : timeB - timeA;
        });

        return NextResponse.json({ 
            success: true, 
            count: allHistory.length,
            data: allHistory,
            real: { ok: realHistory.ok, from: realHistory.from, to: realHistory.to },
        });

    } catch (error: any) {
        console.error("[API History Error]", error);
        return NextResponse.json({ 
            success: false, 
            error: "Failed to fetch trade history",
            details: error.message 
        }, { status: 500 });
    }
}
