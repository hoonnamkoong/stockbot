'use client';

import { ScrollArea, Box } from '@mantine/core';
import type { ReactNode } from 'react';

/**
 * 고정 열(`position: sticky; left`)과 고정 머리글이 **실제로 붙는** `ScrollArea.Autosize`.
 *
 * Mantine의 `ScrollArea.Autosize`를 쓰면 가로로 고정한 열이 조용히 안 붙는다. 2026-12-16에
 * 보유 표 종목명 열이 390px에서 전혀 안 붙는 것을 발견하고 원인을 찾았다. CSS가 아니라
 * **스크롤러가 두 겹**인 것이 원인이다:
 *
 *     Box  display:flex; overflow:auto; max-height   ← 넘치면 여기가 스크롤한다
 *     └ Box  display:flex; flex-direction:column; flex:1 1 0%
 *       └ div .ScrollArea-root      overflow:hidden  ← sticky를 가두는 벽
 *         └ div .ScrollArea-viewport overflow:scroll ← 붙어야 할 상대
 *           └ 표 (sticky 셀)
 *
 * 가운데 Box는 `flex-basis: 0`인데도 flex item 기본값 `min-width: auto` 때문에 콘텐츠
 * 폭에서 멈춘다. 그러면 viewport는 가로로 스크롤하지 않고 넘치는 폭을 맨 바깥 Box가
 * 가져가며, sticky 셀은 사이의 `overflow: hidden`에 묶여 **영영 안 움직이는 기준**을
 * 본다. 그래서 아무 일도 안 한다 — 에러도, 경고도 없다.
 *
 * 그 가운데 Box에는 Mantine이 prop을 안 뚫어 놨다(`styles.root`·`styles.viewport`로도
 * 안 닿는 것을 실측 확인했다). 그래서 Autosize를 그대로 조립하고 `minWidth`·`minHeight`
 * 두 개만 더한다 — 둘 다 0이어야 가로·세로가 **둘 다** viewport로 간다.
 *
 * 2026-12-16 실측(390px, 거래내역표 32행):
 *
 *     구성                         고정 열   고정 머리글
 *     Autosize 그대로                 ✗          ✓
 *     바깥 Box flexDirection:column   ✓          ✗   ← 한쪽을 고치면 다른 쪽이 깨진다
 *     여기(min-width:0 + min-height:0) ✓          ✓
 *
 * 세로만 쓰는 표는 `ScrollArea.Autosize`를 그대로 써도 된다. 이 컴포넌트는 **가로로
 * 고정하는 열이 있을 때** 쓴다.
 */
export default function StickyScrollArea({
    mah, children,
}: {
    /** `ScrollArea.Autosize`의 `mah`와 같다 — Mantine 크기 변환을 그대로 탄다. */
    mah: string | number;
    children: ReactNode;
}) {
    return (
        <Box mah={mah} style={{ display: 'flex', overflow: 'auto' }}>
            <Box style={{ display: 'flex', flexDirection: 'column', flex: 1, minWidth: 0, minHeight: 0 }}>
                <ScrollArea offsetScrollbars>{children}</ScrollArea>
            </Box>
        </Box>
    );
}
