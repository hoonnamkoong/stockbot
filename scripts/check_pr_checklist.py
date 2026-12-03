# -*- coding: utf-8 -*-
"""PR이 '배포 후 검증 지점'을 비운 채 올라오는 걸 막는다.

2026-08-30 조사에서 나온 이유:

- PR #60은 trading.yml의 rebase 재시도 루프를 프리마켓에 복사하면서 그게 성립하는
  전제(전용 클론 격리)를 안 가져왔다. "고쳤다"고 기록됐지만 프리마켓은 그 뒤로도
  2주를 더 실패했다.
- PR #60이 붙인 EOD 미발화 감지기는 감시 대상인 장중 루프 **안에** 있었다.
  미발화가 그 루프 자신에게 일어나자 감지기도 같이 안 돌아 08-27~28 사고를 놓쳤다.

두 경우 다 "고쳤다"의 근거가 *코드를 바꿨다*였지 *다음 런에서 실제로 통과했다*가
아니었다.

빠져나갈 문은 있다 — `검증 지점 없음: <이유>`라고 적으면 통과한다. 못 적을 이유가
있는 변경도 있고, **모른다고 적는 것이 모르는 채로 두는 것보다 낫다.** 다만 빈 칸은
안 된다.

## 2026-12-02: 변경 경로도 본다

그전까지 이 게이트는 **PR 본문만** 봤다. 그래서 돈 경로를 고치는 PR과 오타를 고치는
PR이 게이트에서 같은 모양이었다. 프로젝트 규칙의 절대 금지 항목("돈 경로 변경을
사용자 확인 없이 병합하지 않는다")을 강제하는 장치가 **하나도 없었다** — `main`에
브랜치 보호가 없고 rulesets가 `[]`이고 `CODEOWNERS`도 없었다.

이제 diff가 `scripts/money_paths.py`의 목록에 걸리면 본문에 `돈 경로 변경: <이유>`를
요구한다. 이건 막는 장치가 아니라 **드러내는 장치**다 — 돈 경로를 건드렸다는 사실이
PR 본문에 글로 남아야 사람이 그걸 보고 판정할 수 있다.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from money_paths import touched  # noqa: E402

HEADING = '배포 후 검증 지점'
OPT_OUT = '검증 지점 없음:'
MONEY_ACK = '돈 경로 변경:'
EMPTY_ROW = re.compile(r'^\|\s*(\|\s*)+$')


def check(body: str) -> str | None:
    """통과면 None, 아니면 사람에게 보여줄 사유."""
    if not body or not body.strip():
        return 'PR 본문이 비어 있다.'
    if OPT_OUT in body:
        reason = body.split(OPT_OUT, 1)[1].strip().splitlines()
        if reason and reason[0].strip():
            return None
        return f'`{OPT_OUT}` 뒤에 이유가 없다.'
    if HEADING not in body:
        return f'`{HEADING}` 절이 없다.'

    section = body.split(HEADING, 1)[1]
    section = re.split(r'\n##\s', section, 1)[0]
    # 주석(<!-- -->)은 템플릿 안내문이라 내용으로 치지 않는다.
    section = re.sub(r'<!--.*?-->', '', section, flags=re.S)

    rows = [ln for ln in section.splitlines()
            if ln.strip().startswith('|') and not re.match(r'^\|[\s:|-]+\|$', ln.strip())]
    filled = [ln for ln in rows
              if not EMPTY_ROW.match(ln.strip())
              and '무엇이 보이면' not in ln]
    if not filled:
        return (f'`{HEADING}` 표가 비어 있다. 언제·어디서·무엇이 보이면 '
                '고쳐진 것인지 한 줄이라도 적을 것.')
    return None


def check_money_paths(changed, body: str) -> str | None:
    """돈 경로가 바뀌었으면 본문에 `돈 경로 변경: <이유>`가 있어야 한다.

    빠져나갈 문을 두지 않는다 — `검증 지점 없음:`과 다르다. 여기서 빠져나간다는 것은
    "돈 경로를 건드렸지만 적지 않겠다"는 뜻이고, 그러면 게이트가 없는 것과 같다.
    한 줄 쓰는 것이 어려운 변경은 없다.
    """
    hit = touched(changed)
    if not hit:
        return None
    if MONEY_ACK in body:
        reason = body.split(MONEY_ACK, 1)[1].strip().splitlines()
        if reason and reason[0].strip():
            return None
        return f'`{MONEY_ACK}` 뒤에 이유가 없다.'
    return (f'돈 경로가 바뀌었는데 본문에 `{MONEY_ACK}`가 없다: '
            + ' · '.join(hit))


def main() -> int:
    body = os.environ.get('PR_BODY', '')
    problem = check(body)
    if problem:
        print(f'::error::{problem}')
        print()
        print('초록 런은 의도한 경로를 탔다는 증거가 아니다 — 스킵된 런과 게이트가')
        print('깨진 런은 로그에서 같은 모양이다. 다음 런에서 무엇이 보이면 고쳐진')
        print(f'것인지 적거나, `{OPT_OUT} <이유>`로 명시적으로 빠져나갈 것.')
        return 1
    print('[PR] 배포 후 검증 지점 확인됨')

    # 변경 목록이 비어 있으면 **검사를 안 한 것이지 통과한 것이 아니다.** 조용히
    # 지나가면 게이트가 있는데 없는 것과 같아진다(워크플로 배선이 끊긴 경우가
    # 정확히 이 모양이다).
    #
    # 2026-12-04까지 여기가 `return 0`이었다 — 바로 위 두 줄이 "통과한 것이 아니다"라고
    # 적어 두고 코드가 통과시켰다. 주석과 코드가 정면으로 어긋나 있었고, 어긋난 쪽이
    # 조용한 쪽이었다.
    #
    # 막는 쪽으로 돌린다. PR은 파일을 최소 한 개 바꾸므로 **정상 PR에서는 이 분기가
    # 돌지 않는다** — 돈다면 배선이 끊긴 것이고, 그때 모든 PR이 막히는 것이 맞다.
    # 상류(`pr_checklist.yml`)가 base·head 수신 실패와 `git diff` 실패는 이미 `exit 1`로
    # 잡는다. 남은 구멍은 "diff가 성공하고 빈 목록을 내는" 경우뿐이었다.
    changed = [ln for ln in os.environ.get('PR_FILES', '').splitlines() if ln.strip()]
    if not changed:
        print('::error::변경 파일 목록이 비었다 — 돈 경로 검사를 할 수 없다')
        print()
        print('PR은 최소 한 파일을 바꾼다. 목록이 비었다는 것은 게이트 배선이')
        print('끊겼다는 뜻이다(PR_FILES 환경변수 · pr_files.txt 생성 스텝을 볼 것).')
        print('검사를 못 한 채로 통과시키면 게이트가 없는 것과 같다.')
        return 1

    problem = check_money_paths(changed, body)
    if problem:
        print(f'::error::{problem}')
        print()
        print('이 레포의 절대 금지 항목이다 — 돈 경로 변경은 사용자 확인 없이')
        print('병합하지 않는다. 막으려는 것이 아니라 **드러내려는** 것이다:')
        print(f'본문에 `{MONEY_ACK} <무엇을 왜 바꿨고 판정을 받았는가>`를 한 줄 적을 것.')
        return 1

    hit = touched(changed)
    if hit:
        print(f'[PR] 변경 {len(changed)}개 · 돈 경로 {len(hit)}개가 걸렸고 '
              f'본문에 확인 줄이 있다: {" · ".join(hit)}')
    else:
        print(f'[PR] 변경 {len(changed)}개 · 돈 경로 해당 없음')
    return 0


if __name__ == '__main__':
    sys.exit(main())
