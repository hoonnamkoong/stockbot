import { test } from 'node:test';
import assert from 'node:assert';
import {
  REAL_HISTORY_MAX_LOOKBACK_DAYS, clampHistoryFrom, historyWindowFloor, toYmd,
} from './kis-history-window.ts';

// 창을 당기는 쪽이 fail-closed다. 안 당기면 한투가 거절해 체결 기록 표가 통째로 죽거나,
// 조용히 좁혀 응답해 **앞부분이 빠진 합계가 '측정됨'으로** 그려진다.

test('상한보다 이른 from은 상한으로 당긴다', () => {
  // 2026-12-22 − 90일 = 2026-09-23
  assert.equal(clampHistoryFrom('20260101', '20261222'), '20260923');
  assert.equal(historyWindowFloor('20261222'), '20260923');
  assert.equal(REAL_HISTORY_MAX_LOOKBACK_DAYS, 90);
});

test('상한 안의 from은 그대로 둔다 — 쓸데없이 넓히지 않는다', () => {
  assert.equal(clampHistoryFrom('20261201', '20261222'), '20261201');
  assert.equal(clampHistoryFrom('20260923', '20261222'), '20260923');
});

test('from이 날짜가 아니면 상한으로 떨어뜨린다 — 그대로 흘려 보내지 않는다', () => {
  assert.equal(clampHistoryFrom('', '20261222'), '20260923');
  assert.equal(clampHistoryFrom('2026-12', '20261222'), '20260923');
});

test('종료일을 모르면 당길 기준이 없으므로 from을 그대로 돌려준다', () => {
  assert.equal(clampHistoryFrom('20260101', ''), '20260101');
  assert.equal(historyWindowFloor(''), null);
});

test('toYmd는 두 표기를 같은 자로 맞춘다', () => {
  assert.equal(toYmd('2026-12-22T09:05:00'), '20261222');
  assert.equal(toYmd('20261222'), '20261222');
  assert.equal(toYmd(null), null);
  assert.equal(toYmd('언제'), null);
});

test('월 경계를 넘어도 달력대로 센다', () => {
  // 2026-03-01 − 90일 = 2025-12-01 (2026은 평년)
  assert.equal(historyWindowFloor('20260301'), '20251201');
});
