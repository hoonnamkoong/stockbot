import { test } from 'node:test';
import assert from 'node:assert';
import { fetchAllPages, type KisPage } from './kis-api.ts';

test('여러 페이지를 전부 합친다', async () => {
    const pages: KisPage[] = [
        { rows: [1, 2], nextNk: 'NK1', trCont: 'M' },
        { rows: [3], nextNk: '', trCont: 'D' },
    ];
    let i = 0;
    const r = await fetchAllPages(async () => pages[i++]);
    assert.deepEqual(r.rows, [1, 2, 3]);
    assert.equal(r.truncated, false);
});

test('한 페이지에서 끝나면 한 번만 부른다', async () => {
    let calls = 0;
    const r = await fetchAllPages(async () => {
        calls++;
        return { rows: ['a'], nextNk: '', trCont: 'D' };
    });
    assert.equal(calls, 1);
    assert.deepEqual(r.rows, ['a']);
});

test('같은 NK가 계속 와도 상한에서 멈추고 truncated를 올린다', async () => {
    let calls = 0;
    const r = await fetchAllPages(async () => {
        calls++;
        return { rows: [calls], nextNk: 'SAME', trCont: 'M' };
    }, 3);
    assert.equal(calls, 3);
    assert.equal(r.truncated, true);
});
