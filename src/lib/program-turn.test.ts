import { test } from 'node:test';
import assert from 'node:assert';
import { basisFromPositions, isExitsBasis, resolveLiveTurn } from './program-turn.ts';

// 턴 기준가와 턴 기준(옛 MTM / 확정 청산) 판별. 턴 손익은 화면이 체결 내역에서 센다
// (real-account-summary.ts의 summarizeTurnExits).

test('턴 기준가는 매입 평단이다 — ON 시점 시세로 리셋하지 않는다', () => {
  // 파이썬 new_turn과 같은 규칙. 갈리면 파이썬 첫 런 전후로 턴 손익이 점프한다.
  const positions = {
    A: { name: '가', quantity: 10, avg_price: 1000 },
    B: { name: '나', quantity: 5, avg_price: 2000 },
  };
  assert.deepEqual(basisFromPositions(positions), { A: 1000, B: 2000 });
});

test('평단이 없거나 0인 종목은 기준가를 만들지 않는다', () => {
  // 0을 넣으면 (현재가 - 0) * 수량 = 시가총액 전체가 턴 수익이 된다.
  const positions = { A: { name: '가', quantity: 10, avg_price: 0 } } as any;
  assert.deepEqual(basisFromPositions(positions), {});
});

test('보유가 없으면 빈 기준가다', () => {
  assert.deepEqual(basisFromPositions({}), {});
});

test('기준 마커가 없는 옛 턴 이력과 새 턴을 구분할 수 있다', () => {
  // 옛 항목은 미실현 포함 MTM 기준이라 새 값과 같은 자로 비교하면 안 된다.
  const old = { id: 't0', ended_at: '2026-12-01T15:30:00', capital: 3e6, pnl: 12345, by_tag: {} };
  const neu = { id: 't1', ended_at: '2026-12-22T15:30:00', capital: 3e6, pnl: null,
                by_tag: {}, scope: ['005930'], basis_kind: 'exits' as const };
  assert.equal(isExitsBasis(old as any), false);
  assert.equal(isExitsBasis(neu), true);
});

// ── 진행 중인 턴의 신원 ────────────────────────────────────────────────
// 이 함수가 없던 시절 route GET이 인라인으로 턴을 만들었고, `started_at`을 싣지 않아
// 진행 중인 턴이 **항상** `window_short`(조회 창 미달)로 떨어졌다 — scope를 제대로
// 심어도, 껐다 켜도 영원히 측정 불가였다(2026-12-22). 원장 턴에는 started_at이
// 아예 없다(파이썬 new_turn이 쓰지 않는다) — ON 시각의 권위 있는 출처는 config다.

const POS = {
  '005930': { name: '삼성전자', quantity: 10, avg_price: 70000 },
  '000660': { name: '하이닉스', quantity: 5, avg_price: 200000 },
};
const CFG = { id: 't1', capital: 3e6, started_at: '2026-12-22 14:42:30',
              opening_basis: { '005930': 70000 } };

test('원장 턴을 채택해도 ON 시각이 실린다', () => {
  // 원장 턴에는 started_at이 없다. 그대로 쓰면 화면이 턴의 시작을 모른다.
  const ledger = { id: 't1', capital: 3e6, basis: { '005930': 70000 },
                   by_tag: {}, active_tag: 'sim4_2_bull_ride', scope: ['005930', '000660'] };
  const t = resolveLiveTurn({ enabled: true, cfgTurn: CFG, ledgerTurn: ledger, positions: POS });
  assert.equal(t?.started_at, '2026-12-22 14:42:30');
  assert.deepEqual(t?.scope, ['005930', '000660']);   // 원장 scope를 덮어쓰지 않는다
  assert.equal(t?.active_tag, 'sim4_2_bull_ride');
});

test('파이썬이 아직 안 돈 턴에도 ON 시각이 실린다', () => {
  const t = resolveLiveTurn({ enabled: true, cfgTurn: CFG, ledgerTurn: null, positions: POS });
  assert.equal(t?.started_at, '2026-12-22 14:42:30');
  assert.equal(t?.active_tag, null);                  // '아직 파이썬 미실행'의 신호
});

test('원장 턴 id가 config와 다르면 채택하지 않는다', () => {
  // 원장 turn은 OFF 시 지워지지 않는다 — 옛 턴을 진행 중으로 그리면 안 된다.
  const stale = { id: 't0', capital: 1e6, basis: {}, by_tag: {}, active_tag: 'x', scope: ['999999'] };
  const t = resolveLiveTurn({ enabled: true, cfgTurn: CFG, ledgerTurn: stale, positions: POS });
  assert.equal(t?.id, 't1');
  assert.deepEqual(t?.scope, ['005930', '000660']);   // 옛 턴의 scope가 새 턴에 새지 않는다
});

test('폴백 scope는 원장 보유다 — opening_basis로 메우지 않는다', () => {
  // opening_basis는 avg_price>0만 담아 더 좁다. 원장을 못 읽으면 positions가 비어
  // scope는 []가 되고 화면이 no_scope(측정 불가)로 받는다 — 그게 맞다. 여기서
  // opening_basis로 메우면 턴 도중 매수분의 청산이 빠진 채 '측정됨'으로 그려진다(PR #229·#230).
  const t = resolveLiveTurn({ enabled: true, cfgTurn: CFG, ledgerTurn: null, positions: {} });
  assert.deepEqual(t?.scope, []);
});

test('ON 시각이 config에도 없으면 지어내지 않는다', () => {
  // fail-closed: 화면은 window_short(측정 불가)로 떨어진다. 0이나 오늘로 메우면
  // 턴 앞부분 청산이 빠진 합계가 '측정됨'으로 그려진다.
  const t = resolveLiveTurn({ enabled: true, cfgTurn: { id: 't1', capital: 3e6 },
                              ledgerTurn: null, positions: POS });
  assert.equal(t?.started_at, undefined);
});

test('OFF거나 턴이 없으면 진행 중인 턴도 없다', () => {
  assert.equal(resolveLiveTurn({ enabled: false, cfgTurn: CFG, ledgerTurn: null, positions: POS }), null);
  assert.equal(resolveLiveTurn({ enabled: true, cfgTurn: null, ledgerTurn: null, positions: POS }), null);
  assert.equal(resolveLiveTurn({ enabled: true, cfgTurn: {}, ledgerTurn: null, positions: POS }), null);
});
