import { test } from 'node:test';
import assert from 'node:assert';
import {
  buildPriceMap, summarizeAccount, summarizeProgram, summarizeTurn, summarizeToday, summarizeTurnExits,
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

// ── 턴 ─────────────────────────────────────────────────────────────

const TURN = { id: 't1', capital: 1_000_000, basis: { A: 1_000 }, by_tag: { sim_psych: 3_000 }, active_tag: 'sim_psych' };

test('ON이면 원장 턴으로 실시간 계산한다', () => {
  const t = summarizeTurn({ turn: TURN, lastTurn: null, positions: POS, prices: { A: 1_100 }, programEnabled: true });
  assert.equal(t.isLive, true);
  assert.equal(t.measurable, true);
  // 확정 3,000 + 미실현 (1,100-1,000)*10 = 1,000
  assert.equal(t.pnl, 4_000);
  assert.equal(t.ratePct!.toFixed(2), '0.40');
  assert.deepEqual(t.tagRows, [['sim_psych', 4_000]]);
});

test('OFF면 동결된 직전 턴을 쓴다', () => {
  const last = { id: 't0', ended_at: '', sim: null, capital: 500_000, pnl: -5_000, by_tag: { sim_bull: -5_000 } };
  const t = summarizeTurn({ turn: null, lastTurn: last, positions: POS, prices: { A: 9_999 }, programEnabled: false });
  assert.equal(t.isLive, false);
  assert.equal(t.pnl, -5_000, '보유 시세가 아무리 변해도 동결된 값이다');
  assert.equal(t.measurable, true);
});

test('직전 턴의 pnl이 null이면 측정 불가다 — 진짜 0원 턴과 구분한다', () => {
  const last = { id: 't0', ended_at: '', sim: null, capital: 500_000, pnl: null, by_tag: {} };
  const t = summarizeTurn({ turn: null, lastTurn: last, positions: {}, prices: {}, programEnabled: false });
  assert.equal(t.has, true);
  assert.equal(t.measurable, false);
});

test('원금이 0이면 측정 불가다', () => {
  const last = { id: 't0', ended_at: '', sim: null, capital: 0, pnl: 0, by_tag: {} };
  assert.equal(summarizeTurn({ turn: null, lastTurn: last, positions: {}, prices: {}, programEnabled: false }).measurable, false);
});

test('턴이 아예 없으면 has가 false다 — "껐다 켜면 시작"', () => {
  const t = summarizeTurn({ turn: null, lastTurn: null, positions: {}, prices: {}, programEnabled: true });
  assert.equal(t.has, false);
});

test('파이썬이 아직 안 돈 턴은 전략별 귀속이 미확정이다', () => {
  const fresh = { ...TURN, by_tag: {}, active_tag: null };
  const t = summarizeTurn({ turn: fresh, lastTurn: null, positions: {}, prices: {}, programEnabled: true });
  assert.equal(t.pendingFirstRun, true);
});

test('ON이어도 턴이 없으면 실시간이 아니다 — 동결값으로 떨어진다', () => {
  const last = { id: 't0', ended_at: '', sim: null, capital: 100, pnl: 7, by_tag: {} };
  const t = summarizeTurn({ turn: null, lastTurn: last, positions: {}, prices: {}, programEnabled: true });
  assert.equal(t.isLive, false);
  assert.equal(t.pnl, 7);
});

test('손익 0인 태그는 목록에서 빼고 큰 순서로 세운다', () => {
  const turn = { ...TURN, basis: {}, by_tag: { a: 100, b: 0, c: -50, d: 900 }, active_tag: 'a' };
  const t = summarizeTurn({ turn, lastTurn: null, positions: {}, prices: {}, programEnabled: true });
  assert.deepEqual(t.tagRows, [['d', 900], ['a', 100], ['c', -50]]);
});

const RATES = { buy: 0.00015, sell: 0.00015, tax: 0.0018 };

test('프로그램 요약은 이제 보유 평가금액만 낸다 — 수익률은 턴이 낸다', () => {
  const p = summarizeProgram({ positions: POS, prices: { A: 1_200 } });
  assert.equal(p.holdingsValue > 0, true);
  assert.equal('ratePct' in p, false, '누적 수익률은 화면에서 사라졌다');
});

test('턴 요약이 수수료와 시작 시각을 낸다', () => {
  const turn = { id: 't1', capital: 1_000_000, basis: { A: 1000 }, by_tag: {},
                 active_tag: 'sim4', fees_realized: 300, started_at: '2026-08-12T14:20:00' } as any;
  const t = summarizeTurn({
    turn, lastTurn: null, positions: { A: { name: '가', quantity: 100, avg_price: 1000, tag: 'sim4' } },
    prices: { A: 1100 }, programEnabled: true, feeRates: RATES,
  });

  assert.equal(t.fees, 300 + 100 * 1000 * RATES.buy);
  assert.equal(t.startedAt, '2026-08-12T14:20:00');
  assert.equal(t.measurable, true);
});

test('요율을 못 받으면 수수료는 측정 불가다', () => {
  const turn = { id: 't1', capital: 1_000_000, basis: {}, by_tag: { sim4: 1000 },
                 active_tag: 'sim4' } as any;
  const t = summarizeTurn({ turn, lastTurn: null, positions: {}, prices: {},
                            programEnabled: true, feeRates: undefined });
  assert.equal(t.fees, null);
});

test('OFF로 동결된 직전 턴도 수수료와 시작 시각을 그대로 쓴다', () => {
  const lastTurn = { id: 't0', ended_at: '2026-08-12T14:20:00', started_at: '2026-08-03T10:00:00',
                     sim: 'sim4', capital: 2_000_000, pnl: 12_340, fees: 2_100, by_tag: {} };
  const t = summarizeTurn({ turn: null, lastTurn, positions: {}, prices: {},
                            programEnabled: false, feeRates: RATES });

  assert.equal(t.fees, 2_100);
  assert.equal(t.startedAt, '2026-08-03T10:00:00');
  assert.equal(t.isLive, false);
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

// ── 턴 수익률은 시세 커버리지가 온전할 때만 측정됐다고 말한다 ──────────
//
// 2026-12-16: `measurable`이 `isLive || lastTurn.pnl != null`이라, 프로그램이 ON이면
// 시세를 몇 개나 붙였는지와 무관하게 무조건 true였다. 같은 턴·같은 보유로 잔고
// 응답만 바꿔 실측한 결과:
//
//     시세 전부 있음(정답)      0.10%   measurable=true
//     2종목 중 1종목 결손       1.50%   measurable=true   ← 15배
//     잔고 조회 실패            0.50%   measurable=true
//
// 서버(freezeTurn)에는 이미 같은 취지의 가드가 있었다 — 보유가 있는데 시세를 못
// 얻으면 pnl:null + degraded:'prices_unavailable'. 브라우저 실시간 경로에만 없었다.

const 턴 = { id: 't1', capital: 1_000_000, basis: { a: 100, b: 200 },
             by_tag: { sim4: 1_000 }, active_tag: 'sim4' };
const 보유 = { a: { name: 'A', quantity: 10, avg_price: 100, tag: 'sim4' },
               b: { name: 'B', quantity: 5, avg_price: 200, tag: 'sim4' } };

test('ON이어도 보유 중 시세를 못 붙인 종목이 있으면 측정 불가다', () => {
  const s = summarizeTurn({
    turn: 턴, lastTurn: null, positions: 보유,
    prices: { a: 120 },            // b 결손
    programEnabled: true,
  });
  assert.equal(s.measurable, false);
});

test('시세가 전부 붙으면 측정 가능하다', () => {
  const s = summarizeTurn({
    turn: 턴, lastTurn: null, positions: 보유,
    prices: { a: 120, b: 180 },
    programEnabled: true,
  });
  assert.equal(s.measurable, true);
});

test('잔고 조회가 통째로 실패하면 측정 불가다 — 확정분만으로 수익률을 내지 않는다', () => {
  const s = summarizeTurn({
    turn: 턴, lastTurn: null, positions: 보유,
    prices: {},                    // buildPriceMap(undefined)의 결과
    programEnabled: true,
  });
  assert.equal(s.measurable, false);
});

test('보유가 없으면 시세가 없어도 측정 가능하다 — 확정분이 곧 전체다', () => {
  const s = summarizeTurn({
    turn: 턴, lastTurn: null, positions: {}, prices: {}, programEnabled: true,
  });
  assert.equal(s.measurable, true);
  assert.equal(s.pnl, 1_000);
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
