import { test } from 'node:test';
import assert from 'node:assert';
import { basisFromPositions, isExitsBasis } from './program-turn.ts';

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
