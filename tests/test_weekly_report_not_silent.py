"""주간 리포트가 **아무것도 안 하고 초록**으로 끝나지 못하게 한다.

2026-12-04 실측: `weekly_report.yml`은 최근 15런 **전부 success**인데, 2026-11-27
런 로그의 마지막 줄은 `[Weekly Report] No files found for this week.`였다.
매주 금요일 돌면서 리포트를 **한 번도 만들지 않았다.**

원인은 둘이고 서로 독립이다:

1. `glob.glob("trending_integrated_*.csv")`가 **레포 루트**를 본다 — 파일은
   `data/`에 있다.
2. 찾는 형식 `trending_integrated_YYYYMMDD_HHMMSS.csv`는 **2026-04-07 이후
   생산되지 않는다.** 현재 `src/strategy/record_writer.py`는
   `data/trending_integrated_{YYYYMMDD_HH}.xlsx`(시간별) ·
   `_{YYYY-MM}.xlsx`(월간) · 고정 `.csv`/`.xlsx`를 쓴다.

입력이 사라진 게 아니다 — db-data 트리에 `trending_integrated` 경로가 1,225개
있다(2026-12-04, `git/trees?recursive=1`의 `truncated: false`로 확인). 형식과
경로가 갈린 것이다.

**수리냐 폐기냐는 사람 결정이다**(리포트가 지금 무엇을 읽어야 하는지는 설계
문제다). 이 테스트가 막는 것은 그 결정이 **또 조용히 미뤄지는 것**이다 — 실패로
끝나면 `Notify on failure`가 사람에게 알린다.

관련: `CONTEXT.md` 「다음에 볼 곳」 항목 5.
"""

import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
REPORTER = os.path.join(ROOT, 'src', 'weekly_reporter.py')


def _src():
    with open(REPORTER, encoding='utf-8') as f:
        return f.read()


def test_빈_입력에서_성공으로_끝나지_않는다():
    src = _src()
    assert 'sys.exit(1)' in src, (
        'weekly_reporter.py에 `sys.exit(1)`이 없다 — 리포트를 못 만들어도 '
        'exit 0이면 워크플로가 초록이고, 아무도 모른다. '
        '2026-04-07부터 2026-12-04까지 실제로 그랬다.'
    )
    assert re.search(r'reason\s*=\s*send_weekly_report\(\)', src), (
        '`__main__`이 `send_weekly_report()`의 반환값을 보지 않는다 — '
        '함수가 실패 이유를 돌려줘도 종료코드에 반영되지 않는다'
    )


def test_조용히_끝나던_네_경로가_전부_이유를_돌려준다():
    """`return`만 하는 조기 종료가 남아 있으면 그 경로는 여전히 조용하다.

    함수 본문의 맨 `return`(값 없음)을 센다. 하나라도 있으면 그 경로가
    "아무것도 안 했는데 성공"이 된다.
    """
    bare = []
    for i, ln in enumerate(_src().split('\n'), 1):
        s = ln.strip()
        if s == 'return' or s == 'return None':
            # `return None`은 성공 경로(메일 전송 성공)에서 의도적으로 쓴다
            if s == 'return None':
                continue
            bare.append(i)
    assert not bare, (
        f'값 없는 `return`이 남아 있다 (줄 {bare}) — 그 경로는 실패를 성공으로 '
        '보고한다. 이유 문자열을 돌려줄 것.'
    )


def test_워크플로에_실패_알림_경로가_있다():
    """실패로 바꿔도 알림이 없으면 빨강이 아무도 안 보는 곳에 남는다."""
    wf = os.path.join(ROOT, '.github', 'workflows', 'weekly_report.yml')
    with open(wf, encoding='utf-8') as f:
        src = f.read()
    assert 'Notify on failure' in src, (
        'weekly_report.yml에 실패 알림 스텝이 없다 — exit 1이 사람에게 닿지 않는다'
    )
    assert "always()" in src, (
        '알림 조건에 `always()`가 없다 — 잡 타임아웃(결론 cancelled)은 '
        '`failure()`로 잡히지 않는다'
    )
