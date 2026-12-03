import { test } from 'node:test';
import assert from 'node:assert';
import fs from 'node:fs';
import path from 'node:path';
import { optInt } from './kis-api.ts';

// 실제 돈이다. KIS 응답에 필드가 없는 것과 그 값이 0인 것은 **다른 사실**이고,
// 이 함수가 그 둘을 가르는 유일한 자리다.
//
// 파이썬 `src/trade/balance.py`의 `_opt_int`와 같은 규칙이어야 한다. 같은 KIS
// 필드(`prvs_rcdl_excc_amt`)를 두 언어가 읽는데 2026-12-03까지 어긋나 있었다 —
// 파이썬은 None, TS는 `parseInt(... || '0')`로 0. 그 0이 화면 예수금 머리값으로
// 올라가면서 모의계좌·구버전 응답에서 "예수금 0원"이 찍혔다.

test('필드가 없으면 undefined다 — 0을 지어내지 않는다', () => {
  assert.strictEqual(optInt(undefined), undefined);
  assert.strictEqual(optInt(null), undefined);
  assert.strictEqual(optInt(''), undefined);
});

test("'0'이 실제로 오면 0이다 — 그건 값이고 결손이 아니다", () => {
  // 이 구분이 이 함수의 존재 이유다. `|| '0'`은 둘을 합쳐 버린다.
  assert.strictEqual(optInt('0'), 0);
  assert.strictEqual(optInt(0), 0);
});

test('정상 금액은 정수로 읽는다', () => {
  assert.strictEqual(optInt('2020888'), 2020888);
  assert.strictEqual(optInt('2020888.00'), 2020888);  // KIS는 소수점을 붙여 보낼 때가 있다
  assert.strictEqual(optInt(2020888), 2020888);
});

test('숫자로 읽을 수 없으면 undefined다 — NaN을 흘리지 않는다', () => {
  // NaN이 새어 나가면 toLocaleString()이 "NaN"을 화면에 찍는다.
  assert.strictEqual(optInt('없음'), undefined);
  assert.strictEqual(optInt({}), undefined);
  assert.strictEqual(optInt(NaN), undefined);
  assert.strictEqual(optInt(Infinity), undefined);
});

test('절사는 버림이다 — 올려서 없는 돈을 만들지 않는다', () => {
  assert.strictEqual(optInt('100.9'), 100);
  assert.strictEqual(optInt('-100.9'), -100);  // Math.trunc는 0 방향이다
});

test('파이썬 _opt_int와 같은 판정을 한다', () => {
  // src/trade/balance.py:12-19와 1:1로 대응한다. 한쪽을 고치면 다른 쪽도 고친다.
  // 아래 7건은 파이썬에 실제로 물어 같은 값을 확인했다(2026-12-03).
  // 유일한 차이: Infinity에서 파이썬은 OverflowError를 **던진다**
  //   (int(float(inf))가 TypeError/ValueError가 아니다). TS는 undefined다.
  //   KIS가 inf를 보낼 일은 없어 그대로 두지만, "완전 동일"은 아니다.
  const cases: Array<[any, number | undefined]> = [
    [null, undefined], [undefined, undefined], ['', undefined],
    ['0', 0], ['123', 123], ['123.7', 123], ['abc', undefined],
  ];
  for (const [input, expected] of cases) {
    assert.strictEqual(optInt(input), expected, `optInt(${JSON.stringify(input)})`);
  }
});

// ── 호출부 가드 ───────────────────────────────────────────────────────
//
// 위 행동 테스트는 `optInt` 자체만 본다. 그래서 누가 :368을 다시
// `parseInt(... || '0')`로 되돌려도 **전부 통과한다** — 음성 검사로 실제 확인했다.
// 고치려던 자리가 바로 그 호출부라, 그 자리를 따로 고정한다.
// 전례: public-surface.test.ts 등 6개가 같은 방식으로 소스를 읽는다.

const SRC = fs.readFileSync(path.join(process.cwd(), 'src', 'lib', 'kis-api.ts'), 'utf-8');

test('deposit_d2 할당은 optInt를 쓴다 — 리터럴 0 폴백으로 돌아가지 않는다', () => {
  // 선언(`deposit_d2?: number`)이 아니라 **할당**(`deposit_d2: ...`)만 고른다.
  const assigns = SRC.split('\n').filter(ln => /^\s*deposit_d2:\s/.test(ln));
  assert.strictEqual(assigns.length, 1, `deposit_d2 할당이 1개여야 한다: ${assigns.length}개`);
  const line = assigns[0];
  assert.ok(line.includes('optInt('),
    `deposit_d2 할당이 optInt를 쓰지 않는다 — 결손이 0으로 지어내진다: ${line.trim()}`);
  assert.ok(!line.includes("|| '0'"),
    `deposit_d2 할당에 리터럴 0 폴백이 돌아왔다: ${line.trim()}`);
});

test('optInt는 export되어 있다 — 테스트가 볼 수 있는 자리에 둔다', () => {
  assert.ok(/export const optInt\b/.test(SRC),
    'optInt가 export가 아니면 이 파일의 행동 테스트가 성립하지 않는다');
});

test('optInt는 kis-api.ts 안에 있다 — 게이트가 보는 자리여야 한다', () => {
  // 별도 파일로 빼면 scripts/money_paths.py 목록에 없어 돈 경로 병합 게이트가
  // 보지 않는다. 금액이 "0"인지 "모름"인지를 정하는 함수는 게이트 안에 있어야 한다.
  const list = fs.readFileSync(path.join(process.cwd(), 'scripts', 'money_paths.py'), 'utf-8');
  assert.ok(list.includes("'src/lib/kis-api.ts'"),
    'kis-api.ts가 돈 경로 목록에서 빠졌다 — optInt 변경이 게이트를 통과해 버린다');
});
