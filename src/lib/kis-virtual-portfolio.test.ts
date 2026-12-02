import { test } from 'node:test';
import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { getVirtualPortfolio } from './kis-api.ts';

// 페이퍼 포트폴리오 조회다. 조회가 실패했을 때 **300만원을 지어내고 있었다** —
// 게다가 `sync_status: 'ok'`를 붙여서 호출부가 그 값을 정상으로 읽게 했다.
// 바로 위 `getRealPortfolio`는 같은 실패에서 `sync_status: 'error'`를 세우므로
// 실전 경로만 규칙을 지키고 있었던 셈이다.
//
// 지어낸 값이 위험한 이유는 그게 **초기자본과 같은 값**이라는 데 있다
// (`SIM_INITIAL_CASH = 3000000`). 조회 실패가 화면에서 "현금 100%로 쉬는 중"과
// 구별되지 않는다. 심 수익률을 그 위에서 비교하면 실패한 런이 "무매매"로 집계된다.
//
// 그래서 여기서 보는 것은 값이 아니라 **실패가 실패로 보이는지**다.

/** 임시 cwd에서 돌린다 — `getVirtualPortfolio`가 `process.cwd()/data`를 읽는다. */
async function withCwd<T>(write: (dataDir: string) => void, fn: () => Promise<T>): Promise<T> {
  const prev = process.cwd();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vp-'));
  try {
    const dataDir = path.join(dir, 'data');
    fs.mkdirSync(dataDir);
    write(dataDir);
    process.chdir(dir);
    return await fn();
  } finally {
    process.chdir(prev);
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const FABRICATED = 3000000;

test('파일이 없으면 실패를 명시한다 — 300만을 지어내지 않는다', async () => {
  const p = await withCwd(() => {}, getVirtualPortfolio);

  assert.equal(p.sync_status, 'error', "조회 실패에 'ok'가 붙으면 호출부가 그 값을 신뢰한다");
  assert.ok(p.error, '실패 이유가 응답에 없으면 화면이 원인을 못 보여준다');
  // 초기자본과 같은 값이 섞여 들어오면 "실패"와 "쉬는 중"이 구별되지 않는다.
  for (const [k, v] of Object.entries({ deposit: p.deposit, cash: p.cash, total_asset: p.total_asset })) {
    assert.notEqual(v, FABRICATED, `${k}에 지어낸 ${FABRICATED}이 들어왔다`);
  }
});

test('cash가 숫자가 아니면 손상으로 판정한다', async () => {
  // 과거엔 `json.cash ?? 3000000`이라 **파일이 깨져 있어도 초록이었다.**
  const p = await withCwd((d) => {
    fs.writeFileSync(path.join(d, 'portfolio_virtual.json'), JSON.stringify({ holdings: {}, trade_log: [] }));
  }, getVirtualPortfolio);

  assert.equal(p.sync_status, 'error', 'cash 없는 파일을 정상으로 읽으면 결손이 조용해진다');
  assert.notEqual(p.cash, FABRICATED);
});

test('정상 파일은 값을 그대로 돌려준다', async () => {
  const p = await withCwd((d) => {
    fs.writeFileSync(path.join(d, 'portfolio_virtual.json'), JSON.stringify({
      cash: 1234567,
      holdings: { '005930': { qty: 10, avg_price: 70000 } },
      trade_log: [{ code: '005930' }],
    }));
  }, getVirtualPortfolio);

  assert.equal(p.sync_status, 'ok');
  assert.equal(p.cash, 1234567);
  assert.equal(p.deposit, 1234567);
  // 평가액이 아니라 매입원가 합(qty × avg_price)을 더한다 — 기존 동작이다.
  assert.equal(p.total_asset, 1234567 + 700000);
  assert.equal(p.error, undefined, '성공에 error가 붙으면 화면이 실패로 읽는다');
});
