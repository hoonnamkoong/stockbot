import { test, beforeEach } from 'node:test';
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import axios from 'axios';

// 절대 조건: **미수(외상매수) 가능성 0.** 확실히 내 돈인 금액만 주문하고,
// 확인하지 못하면 사지 않는다. 매도는 이 가드에 막히면 안 된다(손절이 안 나간다).
//
// placeRealOrder는 네트워크를 타지만 axios는 기본 export 객체라 갈아끼울 수 있다.
// 순수 함수만 재면 호출부가 빠져도 초록이므로 실제 주문 함수를 끝까지 돌린다.

process.env.KIS_ACCOUNT_NO = '1234567801';
process.env.KIS_IS_VIRTUAL = 'false';
process.env.KIS_BASE_URL = 'https://kis.test';
process.env.GH_PAT = 'x';
process.env.VERCEL = '1';   // 토큰을 (가짜) 비공개 레포에서 읽게 한다
const { placeRealOrder, missuFreeCash, missuFreeQty } = await import('./kis-api.ts');

const PSBL = { ord_psbl_cash: '100000', ruse_psbl_amt: '900000', nrcvb_buy_amt: '1000000', max_buy_amt: '9000000' };
let psbl: any, price: any, posts: any[], gets: any[];

beforeEach(() => {
  psbl = { rt_cd: '0', output: { ...PSBL } };
  price = { rt_cd: '0', output: { stck_mxpr: '13000' } };
  posts = []; gets = [];
  (axios as any).get = async (url: string, cfg: any) => {
    if (url.includes('inquire-psbl-order')) {
      gets.push({ url, cfg });
      if (psbl instanceof Error) throw psbl;
      return { data: psbl };
    }
    if (url.includes('inquire-price')) {
      gets.push({ url, cfg });
      if (price instanceof Error) throw price;
      return { data: price };
    }
    return { data: { access_token: 't', expires_at: Date.now() + 80000000 } };   // 토큰 캐시
  };
  (axios as any).post = async (url: string, body: any) => {
    posts.push({ url, body });
    return { data: { rt_cd: '0', output: { ODNO: '1' } } };
  };
});
const orders = () => posts.filter(p => p.url.includes('order-cash'));
const buy = (qty: number, px: number, type: 'limit' | 'market', reduce = false) =>
  placeRealOrder('005930', qty, px, 'buy', type, reduce);

test('내 돈 안의 지정가 매수는 그대로 나간다', async () => {
  const r = await buy(50, 10000, 'limit');
  assert.equal(orders().length, 1);
  assert.equal(orders()[0].body.ORD_QTY, '50');
  assert.equal(r.orderedQty, 50);
});

test('넘치면 프로그램 주문은 살 수 있는 만큼 줄이고, 줄인 수량을 돌려준다', async () => {
  const r = await buy(120, 10000, 'limit', true);
  assert.equal(orders()[0].body.ORD_QTY, '99');   // 100만원에서 비용 여유를 뺀 만큼
  assert.equal(r.orderedQty, 99);
});

test('넘치는 수동 주문은 몰래 줄이지 않고 거부한다', async () => {
  await assert.rejects(buy(120, 10000, 'limit'), (e: any) => e.brokerRejected === true && /99주/.test(e.message));
  assert.equal(orders().length, 0);
});

test('시장가는 상한가로 계산한다 — 현재가로 재면 체결가가 예수금을 넘을 수 있다', async () => {
  const r = await buy(99, 10000, 'market', true);
  assert.equal(r.orderedQty, 76);                 // 1,000,000 / 13,000
  assert.equal(orders()[0].body.ORD_UNPR, '0');
});

test('확인하지 못하면 사지 않는다', async () => {
  const bad: any[] = [
    new Error('timeout'),
    { rt_cd: '1', msg1: '오류' },
    { rt_cd: '0' },
    ...['nrcvb_buy_amt', 'ord_psbl_cash', 'ruse_psbl_amt'].flatMap(k =>
      [undefined, '', 'abc'].map(v => ({ rt_cd: '0', output: { ...PSBL, [k]: v } }))),
  ];
  for (const b of bad) {
    psbl = b;
    await assert.rejects(buy(1, 10000, 'limit', true), (e: any) => !e.brokerRejected);
  }
  psbl = { rt_cd: '0', output: { ...PSBL } };
  for (const b of [new Error('timeout'), { rt_cd: '1' }, { rt_cd: '0', output: { stck_mxpr: '0' } }, { rt_cd: '0', output: {} }]) {
    price = b;
    await assert.rejects(buy(1, 10000, 'market', true), (e: any) => !e.brokerRejected);
  }
  assert.equal(orders().length, 0, '확인 실패인데 주문이 나갔다');
});

test('0원·음수는 조회 실패가 아니라 살 돈이 없는 것이다', async () => {
  for (const v of ['0', '-5000']) {
    psbl = { rt_cd: '0', output: { ...PSBL, nrcvb_buy_amt: v } };
    await assert.rejects(buy(1, 10000, 'limit', true), (e: any) => e.brokerRejected === true);
  }
  assert.equal(orders().length, 0);
});

test('매도는 조회가 죽어도 나간다', async () => {
  psbl = new Error('timeout'); price = new Error('timeout');
  await placeRealOrder('005930', 10, 0, 'sell', 'market');
  assert.equal(orders().length, 1);
  assert.equal(gets.length, 0, '매도가 매수가능조회를 기다리면 손절이 늦는다');
});

test('조회 조건 — 증거금율이 반영되는 01, CMA·해외 제외, 짧은 타임아웃', async () => {
  await buy(1, 10000, 'limit');
  const { cfg } = gets[0];
  assert.equal(cfg.headers.tr_id, 'TTTC8908R');
  assert.equal(cfg.params.ORD_DVSN, '01');
  assert.equal(cfg.params.CMA_EVLU_AMT_ICLD_YN, 'N');
  assert.equal(cfg.params.OVRS_ICLD_YN, 'N');
  // 파이썬 호출부가 15초에 끊는다. 그 뒤에 주문이 나가면 번호를 잃는다.
  assert.ok(cfg.timeout > 0 && cfg.timeout <= 4000);
});

test('현금+재사용금이 더 작으면 그쪽을 쓴다. max_buy_amt는 쓰지 않는다', () => {
  assert.equal(missuFreeCash({ ...PSBL, nrcvb_buy_amt: '5000000' }), 1000000);
  assert.equal(missuFreeCash({ ...PSBL, nrcvb_buy_amt: '300000' }), 300000);
});

test('수량은 비용까지 더해도 금액을 넘지 않는다', () => {
  for (const cash of [0, 9999, 10000, 744613, 1000000]) {
    const q = missuFreeQty(cash, 2405);
    assert.ok(q >= 0 && q * 2405 * 1.00015 <= cash, `${cash} → ${q}`);
  }
});

test('라우트: 프로그램만 줄이고, 기록과 응답은 실제 주문 수량이다', () => {
  const src = readFileSync('src/app/api/trade/order/route.ts', 'utf8');
  assert.match(src, /placeRealOrder\([^;]*!!isAuthorizedByWebhook && allowReduce === true\)/s);
  assert.match(src, /qty:\s*result\.orderedQty,\s*price/);
  assert.match(src, /orderedQty:\s*result\.orderedQty/);
});
