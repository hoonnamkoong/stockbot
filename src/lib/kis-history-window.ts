/**
 * 한국투자증권 체결 내역 조회의 **기간 창**. 서버(kis-api)와 화면(real-account-summary)이
 * 같은 값을 써야 한다 — 상수를 양쪽에 복제하면 조용히 갈린다(설계 §9).
 *
 * 창을 **좁히는** 쪽이라 fail-closed다: 상한 밖 구간은 '틀린 숫자'가 아니라 '측정 불가'가 된다.
 */

/**
 * `inquire-daily-ccld`(TTTC8001R)의 조회 기간 상한(일).
 *
 * **실호출로 미확인 — 배포 후 검증 지점에서 확정한다.** 사용자 실계좌에 대한 외부
 * 호출이라 이번 수정에서는 치지 않았다. 문서상 통설은 '최근 3개월'(그 이전 구간은
 * 별도 TR)이고, 3개월은 달에 따라 89~92일이라 **90일로 보수적으로 박는다**.
 * 실제 상한이 더 넓다면 손해는 '턴 앞부분을 못 봐서 측정 불가'뿐이고, 더 좁다면
 * 조회가 거절돼 체결 기록 표 전체가 비므로 — 모를 때는 좁히는 쪽이 맞다.
 */
export const REAL_HISTORY_MAX_LOOKBACK_DAYS = 90;

const YMD = /^\d{8}$/;

/** `YYYYMMDD`(또는 `YYYY-MM-DD`)를 `YYYYMMDD`로. 형식이 아니면 null. */
export function toYmd(d: string | null | undefined): string | null {
    if (typeof d !== 'string') return null;
    const s = d.slice(0, 10).replace(/-/g, '');
    return YMD.test(s) ? s : null;
}

/** 기준일(`to`)에서 조회 가능한 **가장 이른 날**. `to`가 날짜가 아니면 null. */
export function historyWindowFloor(to: string | null | undefined,
                                   maxDays: number = REAL_HISTORY_MAX_LOOKBACK_DAYS): string | null {
    const end = toYmd(to);
    if (!end) return null;
    const d = new Date(Date.UTC(
        Number(end.slice(0, 4)), Number(end.slice(4, 6)) - 1, Number(end.slice(6, 8)),
    ));
    d.setUTCDate(d.getUTCDate() - maxDays);
    return d.toISOString().slice(0, 10).replace(/-/g, '');
}

/**
 * 조회 시작일을 상한 안으로 당긴다. **돌려준 값이 실제로 조회할 창**이다.
 *
 * 당기지 않으면 둘 중 하나가 난다: 한투가 거절해 체결 기록 표가 통째로 비거나,
 * 조용히 창을 좁혀 응답해 **앞부분 청산이 빠진 합계가 '측정됨'으로** 그려진다
 * (설계 §7-7, "잘림은 결손보다 나쁘다").
 */
export function clampHistoryFrom(from: string, to: string,
                                 maxDays: number = REAL_HISTORY_MAX_LOOKBACK_DAYS): string {
    const floor = historyWindowFloor(to, maxDays);
    if (!floor) return from;            // 종료일을 모르면 당길 기준이 없다
    const start = toYmd(from);
    return !start || start < floor ? floor : start;
}
