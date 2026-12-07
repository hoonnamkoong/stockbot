"""결정 스냅샷(`decisions_*.csv`)이 db-data까지 **실제로** 나가는지 지킨다.

2026-12-07 측정: 최근 5거래일 40파일에 `actions-trading`·`actions-scraper`
두 writer의 행만 있었다. 돈치안(심9-1)과 US 심 4종은 깔때기를 **부르는데도**
행이 0건이었다 — 그 둘은 `eod_data.yml`·`us_trading.yml`에서 도는데

  · 두 워크플로에 `STOCKBOT_RUNNER`가 없어 파일명이 `..._actions.csv`가 되고
  · 그 이름을 **어느 워크플로도 배포하지 않는다**

그래서 매 런 만들어졌다가 러너와 함께 사라졌다. 계측을 붙여 놓고 결과를 못
보는 상태이고, Actions 로그는 며칠이면 지워지므로 소급도 불가능하다.
[[deploy-list-and-restore-list-must-match]]와 같은 모양이다 — 바로 이 자리의
주석이 "심9-1이 매일 매수까지 하고도 db-data에 한 번도 반영되지 못했다"를
기록하고 있는데, 그 심의 **결정 로그**가 똑같이 빠져 있었다.

소유권 규칙: `decisions_<날짜>_<시>_<runner>.csv`는 **writer별로 파일이 갈린다.**
그래서 각 워크플로는 자기 것만 올리면 되고, 남의 것을 올리면 런 시작 시점
사본으로 되돌린다(2026-08-24 non-fast-forward 사고와 같은 축).
"""
import os
import re

from src.data import decision_log

WF_DIR = os.path.join(os.path.dirname(__file__), '..', '.github', 'workflows')

# 심을 돌리는 = 결정 로그를 만들 수 있는 실행 스크립트. 이걸 부르는 워크플로는
# 자기 runner 이름을 가져야 하고, 자기 결정 로그를 배포해야 한다.
_SIM_RUNNERS = ('scripts/trade_loop.py', 'scripts/scraper.py',
                'scripts/run_eod_sims.py', 'scripts/us_trade_loop.py')


def _read(name):
    with open(os.path.join(WF_DIR, name), encoding='utf-8') as f:
        return f.read()


def _workflows():
    return sorted(f for f in os.listdir(WF_DIR) if f.endswith('.yml'))


def _sim_workflows() -> dict:
    """심 실행 스크립트를 부르는 워크플로 → 그 워크플로의 STOCKBOT_RUNNER 값.

    **손목록이 아니라 규칙이다.** 2026-12-07에 손목록이 네 번째로 빠진 자리를
    고치면서 배운 것을 여기 적용한다 — 새 워크플로가 심을 돌리기 시작하면
    자동으로 이 검사에 들어온다.
    """
    out = {}
    for name in _workflows():
        wf = _read(name)
        if not any(s in wf for s in _SIM_RUNNERS):
            continue
        m = re.search(r'^\s*STOCKBOT_RUNNER:\s*(\S+)', wf, re.M)
        out[name] = m.group(1) if m else None
    return out


def test_파일명이_runner로_갈린다():
    """배포 목록이 맞는지 보려면 파일명 규칙이 먼저 고정돼야 한다."""
    os.environ['STOCKBOT_RUNNER'] = 'actions-eod'
    try:
        name = os.path.basename(decision_log.log_path(data_dir='data'))
    finally:
        del os.environ['STOCKBOT_RUNNER']
    assert name.endswith('_actions-eod.csv'), name
    assert name.startswith('decisions_'), name


def test_심을_돌리는_워크플로는_자기_runner_이름을_갖는다():
    """기본값 'actions'로 남으면 **writer가 구분되지 않는다.**

    그러면 두 워크플로가 같은 파일명을 쓰고, 배포에서 서로를 되돌린다.
    그림자 운전 비교도 자기 자신과 이뤄져 불일치가 영원히 0이 된다.
    """
    found = _sim_workflows()
    assert found, (
        f'심 실행 스크립트를 부르는 워크플로를 하나도 못 찾았다 — '
        f'_SIM_RUNNERS({_SIM_RUNNERS})가 낡았다. 0건을 통과로 읽으면 '
        f'이 가드가 없는 것과 같다.')
    missing = sorted(k for k, v in found.items() if not v)
    assert not missing, (
        'STOCKBOT_RUNNER가 없어 결정 로그가 기본값 `actions`로 섞인다: '
        + ', '.join(missing))

    dupes = [v for v in set(found.values()) if list(found.values()).count(v) > 1]
    assert not dupes, f'두 워크플로가 같은 runner 이름을 쓴다: {dupes} — 파일이 겹친다'


# 배포 범위를 만드는 스크립트. 이걸 쓰는 워크플로는 `git add -A data/`로
# 올리므로 본문에 파일명이 안 나타난다 — 범위에 패턴이 있으면 올라간다.
_SCOPE_SCRIPTS = ('scripts/db_data_sparse.py', 'scripts/us_db_data_files.py')


def test_자기_결정_로그를_배포한다():
    """만들기만 하고 안 올리면 러너와 함께 사라진다.

    배선 방식이 **둘**이라 둘 다 인정한다. 한쪽만 보면 정당한 방식을 쓰는
    워크플로가 거짓 양성으로 걸리고, 그러면 사람들이 형식적으로 패턴을 끼워
    넣어 통과시킨다.
      (a) 본문의 글롭 cp 루프 — `eod_data.yml`·`us_trading.yml`·`scraper.yml`
      (b) 범위 스크립트 + `git add -A data/` — `trading.yml`
    """
    missing = []
    for name, runner in sorted(_sim_workflows().items()):
        wf = _read(name)
        if re.search(rf'decisions_\*_{re.escape(runner or "")}\.csv', wf):
            continue                                        # (a)
        scoped = False
        for s in _SCOPE_SCRIPTS:
            if s not in wf:
                continue
            with open(os.path.join(os.path.dirname(__file__), '..', s),
                      encoding='utf-8') as f:
                if 'decisions_' in f.read() and 'add -A' in wf:
                    scoped = True
                    break
        if not scoped:                                      # (b)
            missing.append(f'{name}(runner={runner})')
    assert not missing, (
        '결정 로그를 만드는데 db-data로 올리는 배선이 없다 — 계측은 도는데 '
        '결과가 도착하지 않고, Actions 로그는 며칠이면 사라져 소급도 못 한다: '
        + ', '.join(missing))


def test_us_배포_범위에_결정_로그가_든다():
    """sparse 범위 밖 경로는 skip-worktree가 걸려 `git add`가 불가능하다.

    us_trading.yml은 `git add -A data/`를 쓰므로 cp만으로는 부족하다 —
    clone이 그 경로를 받아야 한다.
    """
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
    import us_db_data_files
    scope = us_db_data_files.paths(deploy_scope=True)
    assert any('decisions_' in p for p in scope), (
        f'배포 범위에 결정 로그가 없다 — cp해도 add가 안 된다. 범위: {scope}')


def test_scraper는_남의_결정_로그를_되밀지_않는다():
    """**규칙으로** 막는다. 손목록이면 다음 writer가 또 빠진다.

    scraper.yml의 cp 루프는 fail-open이다(제외 목록에 없으면 전부 나간다).
    `decisions_*_actions-trading.csv` 하나만 제외하던 구조에서는 새 writer
    (`actions-eod`·`actions-us`)가 생기는 즉시 조용히 레이스에 들어간다.
    """
    wf = _read('scraper.yml')
    blocks = [b for b in re.findall(r'case "\$\(basename "\$f"\)" in(.+?)esac', wf, re.S)
              if 'sim6_diag_*.csv' in b]
    assert len(blocks) == 1, f'CSV 제외 case문을 특정하지 못했다({len(blocks)}개)'
    block = blocks[0]

    assert re.search(r'decisions_\*\.csv\)\s*(:\s*)?continue', block), (
        'scraper 제외가 **모든** 결정 로그를 덮지 않는다 — 새 writer가 생기면 '
        '조용히 레이스에 들어간다. `decisions_*.csv) continue ;;`로 규칙화할 것')

    own = block.index('decisions_*_actions-scraper.csv')
    allv = block.index('decisions_*.csv)')
    assert own < allv, (
        'case는 첫 매치가 이긴다 — 자기 것(`actions-scraper`)을 넓은 패턴보다 '
        '**먼저** 둬야 자기 결정 로그가 올라간다')
