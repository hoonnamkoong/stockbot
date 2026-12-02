# -*- coding: utf-8 -*-
"""런 도중 대시보드 리셋이 들어오면 배포가 리셋을 되돌리지 않는가.

2026-09-17 14:04 리셋(1c34cebcf)을 14:06 trading 배포(dd1810e52)가 런 시작 시점
사본으로 덮어 14개 심 중 10개가 리셋 전 값으로 돌아갔다. 가드는 세 writer
(trading·scraper·eod_data) 모두의 배포 경로에 있어야 한다.
"""
import json
import os
import re

import pytest
import yaml

from scripts.reset_epoch_guard import MARKER, guard

WF_DIR = os.path.join(os.path.dirname(__file__), '..', '.github', 'workflows')


def _write(d, name, obj):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(obj), encoding='utf-8')


def _setup(tmp_path, local_id, remote_id):
    local, remote = tmp_path / 'local', tmp_path / 'remote'
    files = ['sim_bull_state.json', 'trade_history_sim_bull.csv']
    for n in files + ['money_2026-09-17.csv']:
        _write(local, n, {})
    if local_id:
        _write(local, MARKER, {'reset_id': local_id, 'files': files})
    if remote_id:
        _write(remote, MARKER, {'reset_id': remote_id, 'files': files})
    else:
        remote.mkdir(parents=True, exist_ok=True)
    return local, remote


def test_런_도중_리셋이면_리셋된_파일만_뺀다(tmp_path):
    local, remote = _setup(tmp_path, 'A', 'B')
    dropped = guard(str(remote), str(local))
    assert sorted(dropped) == ['sim_bull_state.json', 'trade_history_sim_bull.csv']
    assert not (local / 'sim_bull_state.json').exists()
    # 리셋 대상이 아닌 산출물은 그대로 올라가야 한다.
    assert (local / 'money_2026-09-17.csv').exists()


def test_첫_리셋도_잡는다(tmp_path):
    """마커가 생기기 전에 시작한 런 — 로컬에는 마커가 없다."""
    local, remote = _setup(tmp_path, None, 'B')
    assert guard(str(remote), str(local))


@pytest.mark.parametrize('ids', [('A', 'A'), (None, None)])
def test_리셋이_없었으면_아무것도_안_뺀다(tmp_path, ids):
    local, remote = _setup(tmp_path, *ids)
    assert guard(str(remote), str(local)) == []
    assert (local / 'sim_bull_state.json').exists()


def test_경로가_든_파일명은_거부한다(tmp_path):
    local, remote = _setup(tmp_path, 'A', 'B')
    _write(remote, MARKER, {'reset_id': 'B', 'files': ['../x.json']})
    with pytest.raises(ValueError):
        guard(str(remote), str(local))


def _source(name):
    with open(os.path.join(WF_DIR, name), encoding='utf-8') as f:
        return '\n'.join(l for l in f.read().splitlines()
                         if not l.strip().startswith('#'))


@pytest.mark.parametrize('wf, clone_dir', [
    ('trading.yml', 'db_data_repo/data'),
    ('scraper.yml', 'db_data_repo/data'),
    ('eod_data.yml', 'db_repo/data'),
])
def test_KR_심_writer가_모두_cp_전에_가드를_부른다(wf, clone_dir):
    src = _source(wf)
    call = f'scripts/reset_epoch_guard.py {clone_dir}'
    assert call in src, f'{wf}: 배포 경로에 리셋 가드가 없다'
    # clone 뒤, 심 파일 cp 앞이어야 한다.
    at = src.index(call)
    clone = src.rfind('git clone', 0, at)
    assert clone != -1, f'{wf}: 가드가 clone보다 앞에 있다'
    assert re.search(r'cp .*(sim_|\$name|\$f)', src[at:]), f'{wf}: 가드 뒤에 cp가 없다'


def test_eod는_런_시작_마커를_받아둔다():
    """배포 때 최신 마커와 비교하려면 런 시작 시점 마커가 러너에 있어야 한다.

    2026-12-02에 복원이 sparse 범위로 바뀌었다 — 마커를 리터럴 cp로 찾지 않고
    "복원 범위에 드는가"로 묻는다(tests/eod_restore_scope.py).
    """
    from tests.eod_restore_scope import assert_restores
    assert_restores(MARKER, '배포 때 리셋을 감지할 기준이 없어진다')


def test_scraper는_마커를_올리지_않는다():
    """마커의 writer는 리셋 API뿐이다. 옛 사본을 올리면 다음 런의 비교 기준이 틀어진다."""
    assert MARKER in _source('scraper.yml')


# ── 미국 심 ──────────────────────────────────────────────────────────
# 국내는 2026-09-17 사고 뒤 두 겹(리셋이 표지를 쓰고, 배포 직전 가드가 비교)이
# 생겼는데 **미국에는 그 보호가 전무했다**(2026-12-02 확인). 표지는 별도 파일이다 —
# 공유하면 한 런 창에 KR·US 리셋이 연달아 올 때 마커가 마지막 것만 기억해
# 앞 시장이 보호를 잃는다.
#
# 국내와 달리 배선할 자리가 **한 곳**이다: US 심의 state·csv를 쓰는 워크플로는
# us_trading.yml뿐이고, us_eod_watchlist.yml은 감시목록·유니버스만 올린다
# (리셋 대상은 state+csv라 되돌릴 수 없다).

US_MARKER = 'us_sim_reset_epoch.json'
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def test_US_writer가_cp_전에_가드를_부른다():
    src = _source('us_trading.yml')
    call = 'scripts/reset_epoch_guard.py db_data_repo/data'
    assert call in src, 'us_trading.yml 배포 경로에 리셋 가드가 없다'
    at = src.index(call)
    # 마커 이름이 **그 호출의 인자로** 붙어야 한다. 파일 어딘가에 있는 것으로는
    # 부족하다 — 안 넘기면 가드가 기본값(KR 마커)을 읽고, 그러면 US 배포가 KR
    # 리셋에 반응하고 US 리셋에는 침묵한다. 오류 없이 보호만 뒤바뀐다.
    cmd = src[at:at + 200].split('||')[0]
    assert US_MARKER in cmd, (
        f'가드 호출에 US 마커를 넘기지 않는다 — KR 마커를 읽는다: {cmd.strip()!r}')
    clone = src.rfind('git clone', 0, at)
    assert clone != -1, '가드가 clone보다 앞에 있다'
    assert re.search(r'cp "\$p"', src[at:]), '가드 뒤에 cp가 없다'


def test_US_마커는_복원에만_있고_배포에는_없다():
    """배포에 넣으면 런 시작 시점 사본이 최신 마커를 덮어, 다음 런의 비교 기준이
    틀어진다. 마커의 writer는 리셋 API뿐이다."""
    from scripts import us_db_data_files as gen
    restore, deploy = set(gen.paths()), set(gen.paths(deploy=True))
    assert f'data/{US_MARKER}' in restore, (
        '복원에 없으면 로컬이 항상 None이라 리셋 한 번 뒤 **매 런**이 상태를 버린다')
    assert f'data/{US_MARKER}' not in deploy, '마커를 올리면 비교 기준이 되돌아간다'


def test_US_배포_범위에_마커가_들어온다():
    """배포 clone의 sparse 범위는 배포 목록에서 파생된다. 마커가 범위 밖이면
    clone에 그 파일이 없고, guard()는 원격 None·로컬 값에서 터진다 → 매 런 rc=4."""
    from scripts import us_db_data_files as gen
    assert f'data/{US_MARKER}' in set(gen.paths(deploy_scope=True))


def test_가드는_마커_이름을_받는다(tmp_path):
    """KR 마커를 읽으면 US 배포가 KR 리셋에 반응한다(그리고 그 반대)."""
    local, remote = tmp_path / 'local', tmp_path / 'remote'
    _write(local, 'sim_us1minervini_state.json', {})
    _write(local, US_MARKER, {'reset_id': 'A', 'files': ['sim_us1minervini_state.json']})
    _write(remote, US_MARKER, {'reset_id': 'B', 'files': ['sim_us1minervini_state.json']})
    # KR 마커는 양쪽에 없다 — 이름을 안 넘기면 둘 다 None이라 []가 나온다.
    assert guard(str(remote), str(local)) == []
    dropped = guard(str(remote), str(local), marker=US_MARKER)
    assert dropped == ['sim_us1minervini_state.json']
    assert not (local / 'sim_us1minervini_state.json').exists()


# ── 두 언어의 상수가 갈리지 않는가 ────────────────────────────────────
# 마커 이름은 TS(리셋 라우트가 쓴다)와 파이썬(가드가 읽는다) 양쪽에 있다.
# 한쪽만 바꾸면 **리셋은 표지를 쓰고 가드는 다른 파일을 본다** — 아무 오류 없이
# 보호만 사라진다. 애초에 US 공백이 생긴 이유가 이 결속의 부재다.

@pytest.mark.parametrize('ts_file, const, expected', [
    ('sim-reset-targets.ts', 'RESET_EPOCH_FILE', MARKER),
    ('us-sim-reset-targets.ts', 'US_RESET_EPOCH_FILE', US_MARKER),
])
def test_마커_이름이_TS와_파이썬에서_같다(ts_file, const, expected):
    with open(os.path.join(ROOT, 'src', 'lib', ts_file), encoding='utf-8') as f:
        src = f.read()
    m = re.search(rf"{const}\s*=\s*'([^']+)'", src)
    assert m, f'{ts_file}에 {const} 상수가 없다'
    assert m.group(1) == expected, (
        f'{ts_file}의 {const}={m.group(1)!r}인데 파이썬은 {expected!r}를 읽는다')


@pytest.mark.parametrize('route, const', [
    ('reset', 'RESET_EPOCH_FILE'),
    ('reset-us', 'US_RESET_EPOCH_FILE'),
])
def test_리셋_라우트가_표지를_같은_커밋에_싣는다(route, const):
    """표지가 리셋과 **다른 커밋**에 가면 그 사이 배포가 리셋을 되돌릴 수 있다.

    이 검사가 없어서 US 라우트는 개설 이래 표지를 안 쓰고 있었다.
    """
    p = os.path.join(ROOT, 'src', 'app', 'api', 'simulation', route, 'route.ts')
    with open(p, encoding='utf-8') as f:
        src = f.read()
    assert const in src, f'{route}/route.ts가 {const}를 쓰지 않는다 — 표지가 없다'
    assert 'buildResetEpoch' in src, f'{route}/route.ts가 표지를 만들지 않는다'
    # 표지 push가 심 파일과 같은 commitFilesAtomically 호출에 실려야 한다.
    at = src.index(const)
    assert src.index('commitFilesAtomically') > at, (
        f'{route}/route.ts: 표지를 커밋 뒤에 만든다 — 같은 커밋이 아니다')
