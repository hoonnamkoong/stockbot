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

// 파이썬과의 대조는 **공유 픽스처**를 읽는다. 각 언어가 입력을 따로 적으면
// 적은 사람이 고른 입력만 검사된다 — 2026-12-03에 정확히 그래서 `' '`(Number는 0)와
// `[]`(0) · `[5]`(5)가 양쪽 테스트의 사각에 있었고, TS가 결손을 금액으로 승격시키고
// 있었다. 이제 같은 표를 파이썬 쪽 tests/test_opt_int_parity.py도 읽으므로,
// 한쪽 구현만 고치면 다른 쪽이 실패한다.
const PARITY = JSON.parse(fs.readFileSync(
  path.join(process.cwd(), 'tests', 'fixtures', 'opt_int_parity.json'), 'utf-8'));

test('공유 픽스처의 표와 TS optInt가 일치한다', () => {
  assert.ok(PARITY.cases.length >= 20, `표가 ${PARITY.cases.length}건뿐이다`);
  for (const c of PARITY.cases) {
    // 픽스처의 null은 '결손'이다. TS에서는 undefined다.
    const want = c.out === null ? undefined : c.out;
    assert.strictEqual(optInt(c.in), want,
      `optInt(${JSON.stringify(c.in)}) — ${c.note}`);
  }
});

test('표가 결손과 값을 둘 다 담는다', () => {
  // 한쪽만 든 표는 한 방향 회귀를 못 잡는다. 공백이 결손으로 가는 것과
  // '0'이 값으로 남는 것은 **반대 방향**의 실패이고 둘 다 필요하다.
  const missing = PARITY.cases.filter((c: any) => c.out === null);
  const values = PARITY.cases.filter((c: any) => c.out !== null);
  assert.ok(missing.length >= 10, `결손 케이스 ${missing.length}건`);
  assert.ok(values.length >= 8, `값 케이스 ${values.length}건`);
});

// ── 호출부 가드 ───────────────────────────────────────────────────────
//
// 위 행동·대조 테스트는 optInt 자체만 본다. 그래서 누가 호출부를 다시
// parseInt(... || '0')로 되돌려도 **전부 통과한다** — 음성 검사로 실제 확인했다.
// 고치려던 자리가 바로 그 호출부라, 그 자리를 따로 고정한다.
// 전례: public-surface.test.ts 등 6개가 같은 방식으로 소스를 읽는다.

const SRC = fs.readFileSync(path.join(process.cwd(), 'src', 'lib', 'kis-api.ts'), 'utf-8');

// KIS가 예수금을 보내는 필드들. 한 자리만 검사하면 다음 필드가 추가될 때 조용히
// 빠진다 — 2026-12-04에 실제로 그랬다: `deposit_d2`만 고치고 `deposit`을 뒀더니
// 같은 결함이 다른 필드로 살아남았다. 그래서 필드를 열거하고 **전부** 검사한다.
const DEPOSIT_FIELDS = ['dnca_tot_amt', 'prvs_rcdl_excc_amt', 'nxdy_excc_amt'];

test('예수금 필드를 읽는 모든 자리가 optInt를 쓴다 — 리터럴 0 폴백 금지', () => {
  const hits: [number, string][] = [];
  SRC.split('\n').forEach((ln, i) => {
    if (DEPOSIT_FIELDS.some(f => ln.includes('output2.' + f))) hits.push([i + 1, ln]);
  });

  assert.ok(hits.length > 0,
    '예수금 필드를 읽는 줄이 0개다 — 스캔이 깨졌거나 잔고 파싱이 사라졌다. ' +
    '0건을 통과로 읽으면 이 가드가 없는 것과 같다.');

  for (const [lineNo, ln] of hits) {
    assert.ok(ln.includes('optInt('),
      `kis-api.ts:${lineNo}가 예수금을 optInt 없이 읽는다 — 결손이 0원으로 지어내진다: ${ln.trim()}`);
    assert.ok(!/\|\|\s*'0'/.test(ln) && !/\?\?\s*0/.test(ln),
      `kis-api.ts:${lineNo}에 리터럴 0 폴백이 돌아왔다: ${ln.trim()}`);
  }
});

test('예수금 선언은 옵셔널이다 — 필수로 두면 에러 경로가 0을 넣을 수밖에 없다', () => {
  // `deposit: number`(필수)로 되돌리면 조회 실패 경로가 값을 비울 수 없어 0을
  // 채우게 된다. 타입이 거짓을 **강제하는** 자리였다.
  assert.ok(/^\s*deposit\?: number;/m.test(SRC),
    'PortfolioData.deposit이 옵셔널이 아니다 — 측정 불가를 표현할 수 없다');
  assert.ok(/^\s*deposit_d2\?: number;/m.test(SRC),
    'PortfolioData.deposit_d2가 옵셔널이 아니다');
});

test('조회 실패 경로는 예수금을 채우지 않는다', () => {
  // `sync_status: 'error'`를 돌려주는 return 블록에 `deposit:`이 있으면 그 값은
  // 한 번도 측정된 적이 없는 금액이다.
  const blocks = SRC.split('return {').slice(1)
    .filter(b => b.slice(0, 400).includes("sync_status: 'error'"));
  assert.ok(blocks.length >= 2, `에러 return 블록이 2개 이상이어야 한다: ${blocks.length}개`);
  for (const b of blocks) {
    const head = b.slice(0, b.indexOf('}'));
    assert.ok(!/^\s*deposit(_d2)?:/m.test(head),
      `조회 실패 경로가 예수금을 채운다 — 지어낸 금액이다: ${head.trim().slice(0, 120)}`);
  }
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
