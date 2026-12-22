import { test } from 'node:test';
import assert from 'node:assert';
import {
  buildPriceMap, summarizeAccount, summarizeProgram, summarizeToday, summarizeTurnExits,
  resolveHistoryWindowFrom, isHistoryPending, resolveTodayDisplay, resolveTurnDisplay,
} from './real-account-summary.ts';

// 실제 돈이다. 못 구한 값은 0이 아니라 null로 올라와야 한다.

// ── 계좌 전체 ───────────────────────────────────────────────────────

test('보유 종목의 평가금액·평가손익·수익률을 만든다', () => {
  const s = summarizeAccount({
    deposit: 500_000,
    holdings: [
      { code: 'A', qty: 10, price: 11_000, pl_amount: 10_000 },
      { code: 'B', qty: 5, price: 2_000, pl_amount: -1_000 },
    ],
  });
  assert.equal(s.deposit, 500_000);
  assert.equal(s.totalEval, 120_000);
  assert.equal(s.totalPL, 9_000);
  // 원가 = 120,000 - 9,000 = 111,000
  assert.equal(s.roiPct!.toFixed(2), '8.11');
});

test('0주 종목은 표에서 뺀다 — 매도 체결 직후 잔고에 잠깐 남는다', () => {
  const s = summarizeAccount({ holdings: [{ code: 'A', qty: 0, price: 1000 }, { code: 'B', quantity: 0, price: 1000 }] });
  assert.deepEqual(s.holdings, []);
  assert.equal(s.totalEval, 0);
});

test('보유가 없으면 수익률 0% — 포지션이 없으니 수익도 없다', () => {
  assert.equal(summarizeAccount({ holdings: [] }).roiPct, 0);
  assert.equal(summarizeAccount(null).roiPct, 0);
});

test('보유는 있는데 원가가 0이면 측정 불가다 — Infinity%를 그리지 않는다', () => {
  // 평가금액 == 평가손익 이면 원가가 0이다. 예전에는 그대로 나눠 Infinity가 나왔다.
  const s = summarizeAccount({ holdings: [{ code: 'A', qty: 1, price: 1000, pl_amount: 1000 }] });
  assert.equal(s.roiPct, null);
});

// ── 시세 맵 ─────────────────────────────────────────────────────────

test('잔고에서 종목코드→현재가를 뽑는다', () => {
  assert.deepEqual(buildPriceMap([{ code: 'A', price: '1500' }, { code: 'B', price: 2000 }]), { A: 1500, B: 2000 });
});

test('code 없는 행과 빈 잔고를 견딘다', () => {
  assert.deepEqual(buildPriceMap([{ price: 100 }, null]), {});
  assert.deepEqual(buildPriceMap(null), {});
});

// ── 프로그램 매매 ───────────────────────────────────────────────────

const POS = { A: { name: 'A', quantity: 10, avg_price: 1_000 } };

test('보유 평가금액은 시세 기준이다', () => {
  const p = summarizeProgram({ positions: POS, prices: { A: 1_200 } });
  assert.equal(p.holdingsValue, 12_000);
});

test('시세를 못 붙인 종목은 평단으로 평가한다 — 없는 시세를 지어내지 않는다', () => {
  for (const prices of [{ A: 0 }, {}, { A: -1 }]) {
    const p = summarizeProgram({ positions: POS, prices });
    assert.equal(p.holdingsValue, 10_000, JSON.stringify(prices));
  }
});

test('포지션이 있으면 프로그램 지표를 띄운다', () => {
  const none = summarizeProgram({ positions: {}, prices: {} });
  assert.equal(none.hasData, false);
  assert.equal(summarizeProgram({ positions: POS, prices: {} }).hasData, true);
});

test('프로그램 요약은 이제 보유 평가금액만 낸다 — 수익률은 턴이 낸다', () => {
  const p = summarizeProgram({ positions: POS, prices: { A: 1_200 } });
  assert.equal(p.holdingsValue > 0, true);
  assert.equal('ratePct' in p, false, '누적 수익률은 화면에서 사라졌다');
});

// ── 예수금 세 갈래 (2026-12-04) ──────────────────────────────────────
// `?? 0`이 '필드 없음'과 '예수금 0원'을 한 값으로 합치고 있었다. 실패한 조회가
// 화면에 "0 원"으로 찍혔다 — 이 레포의 절대 금지 항목이다.

test('예수금을 못 구하면 null이다 — 0원이 아니다', () => {
  assert.strictEqual(summarizeAccount({ holdings: [] }).deposit, null);
  assert.strictEqual(summarizeAccount(null).deposit, null);
  assert.strictEqual(summarizeAccount({ deposit: undefined, holdings: [] }).deposit, null);
});

test('예수금이 진짜 0원이면 0이다 — 계좌를 비운 상태는 측정된 사실이다', () => {
  assert.strictEqual(summarizeAccount({ deposit: 0, holdings: [] }).deposit, 0);
});

test('숫자가 아닌 예수금은 null이다 — NaN을 금액으로 흘리지 않는다', () => {
  assert.strictEqual(summarizeAccount({ deposit: NaN as any, holdings: [] }).deposit, null);
  assert.strictEqual(summarizeAccount({ deposit: '  ' as any, holdings: [] }).deposit, null);
  assert.strictEqual(summarizeAccount({ deposit: [] as any, holdings: [] }).deposit, null);
});

// ── 오늘 ────────────────────────────────────────────────────────────
// 턴은 ON할 때마다 새로 열린다. 그래서 하루 중간에 심을 바꾸면 그 전에 번 돈이
// 화면에서 사라진다. '오늘'은 턴 경계와 무관한 별도 축이다.
// 수치는 전부 가짜다 — 실계좌 값을 픽스처에 적으면 public 레포에 영구히 남는다
// ([[test-fixtures-leak-account-data]]).

const 오늘 = '2026-03-04';
const 매도 = (time: string, roiAmount: number | null, type = 'real') => ({
  time, type, action: 'SELL', roi: roiAmount == null ? '-' : '+1.0',
  ...(roiAmount == null ? {} : { roiAmount }),
});

test('오늘 매도의 확정 실현손익을 합산하고, 오늘 시작 자본으로 나눈다', () => {
  const s = summarizeToday({
    history: [매도(`${오늘} 09:30:00`, 30_000), 매도(`${오늘} 14:10:00`, -10_000)],
    realizedPnl: 120_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.pnl, 20_000);
  assert.equal(s.sellCount, 2);
  // 오늘 번 20,000은 누적 120,000에 이미 들어 있다 → 오늘 시작은 1,100,000.
  assert.equal(s.capital, 1_100_000);
  assert.ok(s.ratePct != null && Math.abs(s.ratePct - (20_000 / 1_100_000) * 100) < 1e-9);
  assert.equal(s.measurable, true);
});

test('매도 한 건이라도 실현손익을 못 붙이면 전체가 측정 불가다 — 남은 건만 더하지 않는다', () => {
  const s = summarizeToday({
    history: [매도(`${오늘} 09:30:00`, 30_000), 매도(`${오늘} 14:10:00`, null)],
    realizedPnl: 120_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.measurable, false);
  assert.equal(s.pnl, null);        // 30,000만 더한 값이 조용히 뜨면 안 된다
  assert.deepEqual(s.missingRoi, [`${오늘} 14:10:00`]);
});

test('오늘 매도가 없으면 0원이다 — 측정 불가가 아니라 확정된 사실이다', () => {
  const s = summarizeToday({
    history: [매도('2026-03-03 14:10:00', 50_000)],
    realizedPnl: 120_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.pnl, 0);
  assert.equal(s.sellCount, 0);
  assert.equal(s.measurable, true);
  assert.equal(s.capital, 1_120_000);   // 오늘 움직임이 없으니 누적이 그대로 시작값
});

test('매수 행과 심 기록은 세지 않는다', () => {
  const s = summarizeToday({
    history: [
      { time: `${오늘} 09:30:00`, type: 'real', action: 'BUY', roiAmount: 999 },
      { ...매도(`${오늘} 10:00:00`, 777), type: 'sim_psych' },
      매도(`${오늘} 11:00:00`, 5_000),
    ],
    realizedPnl: 120_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.pnl, 5_000);
  assert.equal(s.sellCount, 1);
});

test('원장을 못 읽으면 측정 불가다 — 분모를 지어내지 않는다', () => {
  const s = summarizeToday({
    history: [매도(`${오늘} 09:30:00`, 30_000)],
    realizedPnl: null, budget: 1_000_000, ledgerOk: false, today: 오늘,
  });
  assert.equal(s.measurable, false);
  assert.equal(s.capital, null);
  assert.equal(s.ratePct, null);
});

test('오늘 시작 자본이 0 이하면 측정 불가다', () => {
  const s = summarizeToday({
    history: [매도(`${오늘} 09:30:00`, 30_000)],
    realizedPnl: -1_030_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.measurable, false);   // 시작 자본 0원 → 나눗셈 불성립
  assert.equal(s.ratePct, null);
});

test('실현손익 조회가 통째로 실패하면 측정 불가다 — 매도 행은 있는데 값이 하나도 없다', () => {
  // getRealizedProfitBuckets가 실패하면 matchRealizedRoi가 어느 행에도 roi를 못 붙인다.
  // 그 상태를 '오늘 0원'으로 그리면 손실이 난 날이 평온한 날로 보인다.
  const s = summarizeToday({
    history: [매도(`${오늘} 09:30:00`, null), 매도(`${오늘} 14:10:00`, null)],
    realizedPnl: 120_000, budget: 1_000_000, ledgerOk: true, today: 오늘,
  });
  assert.equal(s.measurable, false);
  assert.equal(s.pnl, null);
  assert.equal(s.missingRoi.length, 2);
});

// ── 턴 확정 청산 손익 ───────────────────────────────────────────────

// 기본 픽스처: 턴 2026-12-22 09:05 ~ 진행 중, scope = [005930, 000660], 원금 300만
const T = { historyOk: true, windowFrom: '20261201', scope: ['005930', '000660'],
            startedAt: '2026-12-22T09:05:00', endedAt: null, capital: 3_000_000 };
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

test('같은 날 같은 종목 다건 매도는 이중계상 없이 합산한다', () => {
  const s = summarizeTurnExits({ ...T, history: [
    sell('005930', '2026-12-22 10:00:00', 30_000),
    sell('005930', '2026-12-22 14:00:00', 20_000),
  ]});
  assert.equal(s.pnl, 50_000);
  assert.equal(s.exitCount, 2);
  assert.equal(s.reason, null);
});

test('진행 중 턴은 상한이 없다 — 미래 시각 매도도 센다', () => {
  const s = summarizeTurnExits({ ...T, history: [sell('005930', '2026-12-22 23:59:00', 10_000)] });
  assert.equal(s.pnl, 10_000);
});

test('history가 배열이 아니면 historyOk여도 측정 불가다', () => {
  assert.equal(summarizeTurnExits({ ...T, history: null }).reason, 'fetch_failed');
  assert.equal(summarizeTurnExits({ ...T, history: undefined }).measurable, false);
});

// ── 조회 창 ────────────────────────────────────────────────────────
// 창을 좁게 잡으면 `지난 턴` 20건이 영구 측정 불가가 되고, 상한 밖까지 넓히면
// 한투가 거절해 체결 기록 표가 통째로 죽는다. 둘 다 돈 표시 사고다.

test('보여 주는 턴 전부를 덮도록 가장 이른 시작일을 쓴다', () => {
  const from = resolveHistoryWindowFrom(
    ['2026-12-20T09:00:00', '2026-12-15T09:00:00', '2026-12-18T09:00:00'],
    '2026-12-22',
  );
  assert.equal(from, '20261215');
});

test('한투 기간 상한 밖으로는 넓히지 않는다 — 그 턴만 측정 불가로 남는다', () => {
  const from = resolveHistoryWindowFrom(['2026-01-05T09:00:00'], '2026-12-22');
  assert.equal(from, '20260923');   // 90일 상한
  // 그 턴은 창 밖이므로 window_short가 정상 발화해야 한다(0으로 채우지 않는다).
  const s = summarizeTurnExits({
    history: [], historyOk: true, windowFrom: from,
    scope: ['005930'], startedAt: '2026-01-05T09:00:00', endedAt: '2026-01-06 15:00:00',
    capital: 3_000_000,
  });
  assert.equal(s.measurable, false);
  assert.equal(s.reason, 'window_short');
  assert.equal(s.pnl, null);
});

test('쓸 만한 시작일이 없으면 null — 서버 기본 창을 쓴다', () => {
  assert.equal(resolveHistoryWindowFrom([null, undefined, '언제'], '2026-12-22'), null);
});

test('아직 필요한 창으로 못 받았으면 조회 중이다 — 실패가 아니다', () => {
  assert.equal(isHistoryPending(undefined, '20261215'), true);   // 한 번도 안 받음
  assert.equal(isHistoryPending('20261220', '20261215'), true);  // 다른 창으로 받은 응답
  assert.equal(isHistoryPending('20261215', '20261215'), false);
  assert.equal(isHistoryPending(null, null), false);             // 기본 창으로 받았다
});

// ── 화면 판정 ──────────────────────────────────────────────────────

const todayOk = { pnl: 1, capital: 2, ratePct: 3, measurable: true, sellCount: 1, missingRoi: [] };

test('오늘 패널: 조회 중이면 실패 문구를 지어내지 않는다', () => {
  assert.equal(resolveTodayDisplay({ pending: true, historyOk: false, today: todayOk }), 'loading');
  assert.equal(resolveTodayDisplay({ pending: false, historyOk: true, today: todayOk }), 'measured');
  assert.equal(resolveTodayDisplay({ pending: false, historyOk: false, today: todayOk }), 'unmeasurable');
  assert.equal(resolveTodayDisplay({
    pending: false, historyOk: true,
    today: { ...todayOk, measurable: false, pnl: null, capital: null, ratePct: null },
  }), 'unmeasurable');
});

const liveTurn = { id: 't2', capital: 3_000_000, basis: {}, by_tag: {}, active_tag: null,
                   started_at: '2026-12-22T09:05:00', scope: ['005930'] };
const D = { history: [sell('005930', '2026-12-22 10:00:00', 30_000)],
            historyOk: true, windowFrom: '20261201', pending: false };

test('턴이 없으면 none — 측정 불가가 아니다', () => {
  assert.equal(resolveTurnDisplay({ ...D, liveTurn: null, lastTurn: null }).kind, 'none');
});

test('진행 중 턴은 확정 청산으로 센다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn, lastTurn: null });
  assert.equal(d.kind, 'measured');
  assert.equal(d.legacy, false);
  assert.equal(d.live, true);
  assert.equal(d.pnl, 30_000);
  assert.equal(d.ratePct!.toFixed(2), '1.00');
});

test('조회 중에는 측정 불가라고 말하지 않는다', () => {
  const d = resolveTurnDisplay({ ...D, pending: true, liveTurn, lastTurn: null });
  assert.equal(d.kind, 'loading');
  assert.equal(d.pnl, null);
});

test('scope 없는 턴은 측정 불가 — 이유를 들고 온다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn: { ...liveTurn, scope: undefined }, lastTurn: null });
  assert.equal(d.kind, 'unmeasurable');
  assert.equal(d.reason, 'no_scope');
  assert.equal(d.pnl, null);
});

test('옛 기준으로 동결된 직전 턴은 그때 기록된 pnl을 쓰되 구 기준으로 표시한다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn: null, lastTurn: {
    id: 't1', ended_at: '2026-12-21 15:30:00', started_at: '2026-12-21T09:00:00',
    sim: 'sim4', capital: 1_000_000, pnl: -5_000, by_tag: {},
  } });
  assert.equal(d.kind, 'measured');
  assert.equal(d.legacy, true);
  assert.equal(d.live, false);
  assert.equal(d.pnl, -5_000);
  assert.equal(d.ratePct!.toFixed(2), '-0.50');
});

test('옛 기준인데 pnl이 null이면 측정 불가다 — 0으로 채우지 않는다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn: null, lastTurn: {
    id: 't1', ended_at: '2026-12-21 15:30:00', sim: 'sim4', capital: 1_000_000,
    pnl: null, by_tag: {}, degraded: 'timeout' as const,
  } });
  assert.equal(d.kind, 'unmeasurable');
  assert.equal(d.legacy, true);
  assert.equal(d.pnl, null);
});

test('새 기준으로 동결된 직전 턴은 화면이 다시 센다 — 동결된 null을 실패로 읽지 않는다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn: null, lastTurn: {
    id: 't2', ended_at: '2026-12-22 15:30:00', started_at: '2026-12-22T09:05:00',
    sim: 'sim4', capital: 3_000_000, pnl: null, by_tag: {},
    scope: ['005930'], basis_kind: 'exits' as const,
  } });
  assert.equal(d.kind, 'measured');
  assert.equal(d.legacy, false);
  assert.equal(d.live, false);
  assert.equal(d.pnl, 30_000);
});

test('끝난 턴의 ended_at 이후 매도는 그 턴 것이 아니다', () => {
  const d = resolveTurnDisplay({ ...D, liveTurn: null, lastTurn: {
    id: 't2', ended_at: '2026-12-22 09:50:00', started_at: '2026-12-22T09:05:00',
    sim: 'sim4', capital: 3_000_000, pnl: null, by_tag: {},
    scope: ['005930'], basis_kind: 'exits' as const,
  } });
  assert.equal(d.pnl, 0);        // 10:00 매도는 창 밖 — 0건이지 측정 불가가 아니다
  assert.equal(d.kind, 'measured');
});
