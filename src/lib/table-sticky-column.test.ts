import { test } from 'node:test';
import assert from 'node:assert';
import fs from 'node:fs';
import path from 'node:path';

/**
 * **가로로 고정하는 열이 있는 표는 `ScrollArea.Autosize`에 넣으면 안 된다.**
 *
 * 2026-12-16에 보유 표 종목명 열이 `position: sticky; left: 0`인데도 390px에서 전혀
 * 안 붙는 것을 발견했다. 원인은 CSS가 아니라 Autosize의 DOM이 **스크롤러를 두 겹**으로
 * 만드는 것이다 — 자세한 구조와 실측은 `src/app/trade/StickyScrollArea.tsx` 주석에 있다.
 * 핵심만: sticky 셀이 `overflow: hidden`인 중간 벽에 묶여, 실제로 스크롤되는 바깥
 * 요소를 못 본다. 그래서 **아무 일도 안 한다 — 에러도, 경고도 없다.**
 *
 * 조용히 틀리는 종류라서 사람 눈으로는 안 잡힌다. 실제로 이 표는 그 상태로 한참을
 * 살았고, 바로 전날 열 순서를 바꾸는 작업을 하면서도 못 봤다.
 *
 * 손목록이 아니라 **규칙**으로 센다: 가로 sticky를 쓰는 .tsx 전부가 대상이고, 그중
 * 누구도 `ScrollArea.Autosize`를 쓰면 안 된다. 새 표가 같은 실수를 해도 여기서 걸린다.
 * (고정 높이 `ScrollArea`는 viewport가 실제로 스크롤하므로 문제가 없다 — 2026-12-16에
 * `ResearchTables.tsx`로 실측 확인했다. 그래서 금지 대상은 Autosize뿐이다.)
 */

const ROOT = process.cwd();

/** `src/` 아래 모든 .tsx 경로. */
function tsxFiles(dir: string): string[] {
    const out: string[] = [];
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        if (e.name.startsWith('.') || e.name === 'node_modules') continue;
        const full = path.join(dir, e.name);
        if (e.isDirectory()) out.push(...tsxFiles(full));
        else if (e.name.endsWith('.tsx')) out.push(full);
    }
    return out;
}

/** 가로로 고정되는 셀이 있나 — 한 style 안에 `position: 'sticky'`와 `left:`가 같이 있다. */
function hasHorizontalSticky(src: string): boolean {
    return /position:\s*'sticky'[^}]*\bleft:/.test(src)
        || /\bleft:[^}]*position:\s*'sticky'/.test(src);
}

/** 실제로 쓰는가 — 여는 태그만 센다. 주석이 이름을 언급하는 건 쓰는 게 아니다. */
function usesAutosize(src: string): boolean {
    return /<ScrollArea\.Autosize\b/.test(src);
}

const rel = (f: string) => path.relative(ROOT, f).replace(/\\/g, '/');

test('가로 sticky 열을 ScrollArea.Autosize에 넣지 않는다', () => {
    const files = tsxFiles(path.join(ROOT, 'src'))
        .filter((f) => hasHorizontalSticky(fs.readFileSync(f, 'utf-8')));

    // 0건이면 이 테스트가 조용히 아무것도 안 지킨다. 대상이 정말 사라졌다면 테스트를
    // 지울지 사람이 판단해야 하므로 여기서 멈춘다.
    assert.ok(files.length > 0, '가로 sticky를 쓰는 .tsx가 한 건도 안 잡혔다 — 스캔이 깨졌다');

    for (const f of files) {
        assert.ok(
            !usesAutosize(fs.readFileSync(f, 'utf-8')),
            `${rel(f)}: 가로로 고정하는 열이 있는데 ScrollArea.Autosize를 쓴다. `
            + 'sticky가 조용히 안 붙는다 — StickyScrollArea를 써라.',
        );
    }
});

test('StickyScrollArea는 양쪽 축의 min 제약을 0으로 푼다', () => {
    const src = fs.readFileSync(path.join(ROOT, 'src/app/trade/StickyScrollArea.tsx'), 'utf-8');

    // 이 두 개가 이 컴포넌트의 존재 이유 전부다. minWidth만 있으면 고정 열은 붙지만
    // 고정 머리글이 죽고, minHeight만 있으면 그 반대다 — 2026-12-16 실측.
    assert.match(src, /minWidth:\s*0/, 'minWidth: 0이 없다 — 가로 고정 열이 안 붙는다');
    assert.match(src, /minHeight:\s*0/, 'minHeight: 0이 없다 — 고정 머리글이 안 붙는다');

    // 자기가 Autosize를 쓰면 같은 함정에 다시 빠진다.
    assert.ok(!usesAutosize(src),
        'StickyScrollArea가 ScrollArea.Autosize를 쓴다 — 고치려던 구조를 다시 들였다');
});
