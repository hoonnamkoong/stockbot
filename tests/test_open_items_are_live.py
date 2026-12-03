"""CONTEXT.md 「다음에 볼 곳」의 항목이 **스스로 닫힐 수 있는지** 검사한다.

왜 이 가드가 생겼나 (2026-12-04)
--------------------------------
이 레포에서 반복되는 실패는 "고치는데 목록이 안 줄어든다"였고, 하루 전수조사로
원인이 셋으로 갈렸다.

1. **고친 뒤 서술을 안 고친다.** 항목 7은 `kis-api.ts:368`이 `parseInt(...)`라고
   적고 있었는데, 그 줄은 PR #184가 없앴다. **항목이 자기가 이미 고쳐진 것을
   몰랐다.** 좌표도 코드도 둘 다 낡은 채 "⚠ 미해결"로 남아 사람을 다시 그 자리로
   보냈다.
2. **성격이 다른 셋이 한 목록에 섞여 있다.** 결함(내가 고치면 줄어든다) ·
   미관측(실런이 증명해야 한다 — 타이핑으로 못 닫는다) · 결정(사람이 정해야
   한다). 하루 종일 줄인 건 첫째뿐인데 목록 전체가 안 줄어든 것처럼 보였다.
3. **미관측 항목이 "무엇을 보면 닫히는지"를 안 적는다.** 그래서 영원히 앉아
   있는다. 닫는 방법이 없는 항목은 항목이 아니라 걱정이다.

그래서 요구하는 것
------------------
- 모든 항목은 통 표시로 시작한다 — `[결함]` `[미관측]` `[결정]` `[닫힘]`.
  통이 보이면 "결함 1개 · 미관측 2개 · 결정 3개"가 기계적으로 세어지고,
  미관측이 배포마다 늘어나는 것이 **정상**이라는 게 드러난다.
- `[결함]` 항목은 `증거:` 줄을 갖는다 — `<파일> 에 /<정규식>/ 있음|없음`.
  **이 가드가 그 grep을 실제로 돌린다.** 어긋나면 실패한다. 즉 결함을 고치면
  이 테스트가 깨지고, 깨진 것을 고치는 유일한 방법은 항목을 갱신하거나 닫는
  것이다 — 원인 1을 코드로 막는다.
- `[미관측]`·`[결정]` 항목은 `닫는 조건:` 줄을 갖고, 거기에 **구체적 대상**(파일 ·
  로그 문자열 · 워크플로 이름, 백틱으로 적는다)이 있어야 한다. 원인 3을 막는다.

한계 (적어 둔다)
----------------
`[미관측]`·`[결정]`의 **내용이 참인지는 검사하지 않는다.** 닫는 조건이 쓰여
있는지만 본다. 거짓을 막는 게 아니라 **침묵을 막는** 가드다. `[결함]`만 내용까지
기계가 판정한다.
"""

import io
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
CONTEXT = os.path.join(ROOT, 'CONTEXT.md')

BUCKETS = ('[결함]', '[미관측]', '[결정]', '[닫힘]')
HEADING = '## 다음에 볼 곳'
TERMINATOR = '**닫힌 것:**'


def _section():
    s = io.open(CONTEXT, encoding='utf-8').read()
    assert HEADING in s, f'CONTEXT.md에 「{HEADING}」 절이 없다 — 미결 목록이 사라졌다'
    start = s.index(HEADING)
    assert TERMINATOR in s[start:], (
        f'「{HEADING}」 절 뒤에 `{TERMINATOR}` 마감줄이 없다 — 절 범위를 잡을 수 없다'
    )
    return s[start:s.index(TERMINATOR, start)]


def _bucket_of(item):
    """항목의 통을 뽑는다. 없으면 None.

    굵게(`**[결함]**`)를 벗긴다 — 문서는 굵게 쓰는 쪽이 읽기 좋고, 가드가 자기
    입력을 못 읽으면 가드가 아니다. 처음 쓸 때 실제로 이걸로 전부 실패했다.
    """
    body = item.split('.', 1)[1].strip().lstrip('*').strip()
    for b in BUCKETS:
        if body.startswith(b):
            return b
    return None


def _items():
    sec = _section()
    items = re.split(r'\n(?=\d+\. )', sec)[1:]
    assert items, (
        f'「{HEADING}」에 항목이 0개다. 비워서 통과시키는 건 이 가드를 없애는 것과 '
        '같다 — 정말 다 닫혔으면 「닫힌 것」으로 옮기고 이 가드도 같이 지울 것.'
    )
    return items


def test_모든_항목이_통_표시로_시작한다():
    bad = []
    for it in _items():
        if _bucket_of(it) is None:
            bad.append(it.split('\n')[0][:70])
    assert not bad, (
        '통 표시가 없는 항목: ' + ' · '.join(bad)
        + f'\n{" ".join(BUCKETS)} 중 하나로 시작해야 한다. 결함·미관측·결정은 '
          '줄어드는 방식이 다르다 — 섞으면 "고치는데 안 줄어든다"로 보인다.'
    )


def _labeled_blocks(item, label):
    """`- <label>` 줄과 **그 뒤에 감긴 줄들**을 한 덩어리로 묶는다.

    처음 쓸 때 첫 줄만 읽어서, 여러 줄로 감긴 닫는 조건의 뒷줄에 있던 파일
    경로를 못 보고 "구체적 대상이 없다"로 내 항목 둘을 잡았다. 문서를 한 줄에
    밀어넣게 만드는 대신 파서를 고쳤다 — 가드가 문서 모양을 망치면 사람이
    가드를 끈다.
    """
    blocks, cur = [], None
    for ln in item.split('\n'):
        st = ln.strip()
        if st.startswith(label):
            if cur is not None:
                blocks.append(cur)
            cur = st
        elif cur is not None:
            if not st or st.startswith('- '):
                blocks.append(cur)
                cur = None
            else:
                cur += ' ' + st
    if cur is not None:
        blocks.append(cur)
    return blocks


def test_결함_항목의_증거가_아직_참이다():
    """결함을 고치면 이 테스트가 깨진다 — 그게 목적이다.

    깨뜨린 사람이 할 일은 둘 중 하나다: 항목을 `[닫힘]`으로 바꾸거나, 결함이
    모양만 바뀐 것이면 증거 정규식을 갱신하는 것. 어느 쪽이든 **서술이 코드를
    따라간다.**
    """
    checked = 0
    for it in _items():
        if _bucket_of(it) != '[결함]':
            continue
        head = it.split('\n')[0][:70]
        lines = _labeled_blocks(it, '- 증거:')
        assert lines, f'[결함] 항목에 `- 증거:` 줄이 없다: {head}'
        for ln in lines:
            m = re.match(r'- 증거:\s*`([^`]+)`\s*에\s*`/(.+)/`\s*(있음|없음)\s*$', ln)
            assert m, (
                f'증거 줄을 해석할 수 없다: {ln}\n'
                '형식: - 증거: `경로` 에 `/정규식/` 있음|없음\n'
                '(해석 못 한 줄을 건너뛰면 검사 안 한 것이 통과가 된다 — fail-closed다)'
            )
            path, pattern, expect = m.group(1), m.group(2), m.group(3)
            full = os.path.join(ROOT, path)
            assert os.path.exists(full), f'증거가 가리키는 파일이 없다: {path} ({head})'
            src = io.open(full, encoding='utf-8', errors='replace').read()
            hit = re.search(pattern, src) is not None
            checked += 1
            if expect == '있음':
                assert hit, (
                    f'결함 패턴이 사라졌다 — `{path}`에 `/{pattern}/`가 없다.\n'
                    f'항목: {head}\n'
                    '**고쳐진 것이라면 항목을 `[닫힘]`으로 바꿔라.** 2026-12-04에 '
                    '항목 7이 바로 이 상태로 남아, 이미 고친 자리로 사람을 다시 보냈다.'
                )
            else:
                assert not hit, (
                    f'없어야 할 패턴이 돌아왔다 — `{path}`에 `/{pattern}/`가 있다.\n'
                    f'항목: {head}'
                )
    # 결함이 0개인 것은 정상이다(오늘 전부 닫은 상태). 다만 증거 줄이 있는데
    # 한 건도 안 돌았다면 파싱이 깨진 것이다 — 그건 위 assert가 잡는다.
    print(f'[결함] 증거 {checked}건 검사')


def test_미관측과_결정_항목이_닫는_조건을_적는다():
    bad = []
    for it in _items():
        if _bucket_of(it) not in ('[미관측]', '[결정]'):
            continue
        head = it.split('\n')[0][:70]
        lines = _labeled_blocks(it, '- 닫는 조건:')
        if not lines:
            bad.append(f'{head} → `- 닫는 조건:` 줄 없음')
            continue
        text = ' '.join(lines)
        if '`' not in text:
            bad.append(f'{head} → 닫는 조건에 구체적 대상(백틱)이 없다')
        elif len(text) < 30:
            bad.append(f'{head} → 닫는 조건이 너무 짧다: {text}')
    assert not bad, (
        '닫는 조건이 없거나 구체적이지 않은 항목:\n  ' + '\n  '.join(bad)
        + '\n**무엇을 어디서 보면 닫히는지**를 파일·로그문자열·워크플로 이름으로 '
          '적어야 한다. 닫는 방법이 없는 항목은 항목이 아니라 걱정이고, 그게 '
          '목록이 영원히 안 줄어드는 이유였다.'
    )


def test_통별_개수가_절_머리에_적혀_있고_맞는다():
    """목록의 **모양**을 머리에 노출시킨다.

    "미결 6건"은 겁나지만 "결함 0 · 미관측 2 · 결정 3"은 읽으면 상태가 보인다.
    숫자를 손으로 적게 하고 틀리면 실패시킨다 — 숫자를 안 적게 하면 이 구분이
    다시 사람 머릿속으로 들어가 사라진다.
    """
    sec = _section()
    counts = {b: 0 for b in BUCKETS}
    for it in _items():
        b = _bucket_of(it)
        if b:
            counts[b] += 1
    expected = (f'결함 {counts["[결함]"]} · 미관측 {counts["[미관측]"]} · '
                f'결정 {counts["[결정]"]} · 닫힘 {counts["[닫힘]"]}')
    assert expected in sec, (
        f'절 머리의 통별 개수가 실제와 다르다.\n실제: {expected}\n'
        '이 문장을 「다음에 볼 곳」 제목 바로 아래에 그대로 둘 것.'
    )
