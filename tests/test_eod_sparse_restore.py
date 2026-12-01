# -*- coding: utf-8 -*-
"""EOD 복원은 손으로 적은 목록이 아니라 sparse 범위다.

`eod_data.yml`은 db-data에서 상태를 내려받아 EOD 심을 돌린다. 2026-12-02까지
그 복원이 `cp <clone>/data/<이름> data/`를 한 줄씩 적는 방식이었고, 그 목록에
끼지 못해 **세 번** 터졌다.

  · 심9-1 매매기록 (2026-09-16) — append 파일이 매 런 잘려 8건이 2행만 남았다
  · 심11 상태     (2026-09-21) — 09-15에 넣은 50일선 이탈 청산 경로가 운영에서
                                 한 번도 돌지 않았다
  · DART 재무 캐시 (2026-12-01) — 성장률이 0/289로 비어 추세 통과분 전량이
                                 no_eps였다. db-data에는 298KB가 있었다

세 번 다 "배포는 하는데 복원이 없다"였고, 장중 경로(trading.yml)는 처음부터
`/data/*` 범위를 받아서 같은 사고가 없었다. 목록이 있는 동안은 새 상태 파일마다
같은 자리가 다시 열리므로 — 가드가 잡는 것보다 **목록 자체가 없는** 쪽이 낫다.

이 파일은 그 전환을 고정한다. 개별 파일이 복원되는지는 각 심의 테스트가
`tests/eod_restore_scope.py`로 묻는다.
"""
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from tests.eod_restore_scope import (eod_yml, restore_step, restores,
                                     uses_sparse_restore)


# --- EOD 복원 기제 -----------------------------------------------------------
#
# 2026-12-02: eod_data.yml의 복원을 손으로 적은 cp 목록에서 sparse 범위로 바꿨다.
# 그 목록에 끼지 못해 세 번 터졌다 — 심9-1 매매기록(09-16), 심11 상태(09-21),
# DART 재무 캐시(12-01). 목록이 있는 동안은 새 상태 파일마다 같은 자리가 다시
# 열리므로, 가드가 잡는 것보다 **목록 자체가 없는** 쪽이 낫다.

def test_복원이_손으로_적은_목록으로_되돌아가지_않는다():
    """`cp <clone>/data/<이름>`을 한 줄씩 적는 방식으로 회귀하면 빨강.

    되돌아가는 것 자체가 버그는 아니다. 버그는 그 다음에 추가되는 상태 파일이
    조용히 빠지는 것이고, 그건 다음 사고 때까지 안 보인다.
    """
    step = restore_step()
    assert uses_sparse_restore(), (
        'EOD 복원이 sparse 범위를 쓰지 않는다 — scripts/db_data_sparse.py로 '
        '범위를 만들고 --no-cone --stdin으로 넘겨야 한다')
    hand_written = re.findall(r'cp \S+/data/(\S+\.(?:json|csv)) ', step)
    assert not hand_written, (
        f'복원 스텝이 파일을 하나씩 적고 있다: {hand_written}. '
        f'목록이 생기면 새 상태 파일이 거기 끼지 못해 조용히 빠진다')


def test_eod_배포_목록이_전부_복원_범위_안에_있다():
    """배포 ⊆ 복원. 세 번 터진 그 불변식을 파일명 열거 없이 고정한다.

    배포 스텝이 db-data로 올리는 `data/<이름>`을 워크플로에서 **추출**해서
    묻는다 — 테스트에 목록을 적으면 그 목록이 또 갈린다.
    """
    wf = eod_yml()
    deploy = wf.split('Deploy CSV to db-data', 1)
    assert len(deploy) == 2, '배포 스텝을 못 찾았다 — 워크플로 구조가 바뀌었다'
    body = deploy[1]

    names = set(re.findall(r'db_repo/data/(\S+\.(?:json|csv))', body))
    names |= set(re.findall(r'add data/(\S+\.(?:json|csv))', body))
    assert names, '배포 스텝에서 data/ 파일명을 하나도 못 찾았다 — 추출이 깨졌다'

    outside = sorted(n for n in names if not restores(n))
    assert not outside, (
        f'{outside}는 배포되는데 복원 범위 밖이다. 러너의 백지 사본이 db-data를 '
        f'덮는다 — 누적 파일은 잘리고(심9-1 매매기록 2026-09-16) 상태 파일은 '
        f'어제를 잊는다')


def test_복원_실패가_심만_건너뛴다():
    """복원 실패는 hard exit이 아니다 — 이 잡은 CSV 배포도 같이 한다.

    끊으면 2026-08-05 사고(심9-1이 매일 매수하고도 db-data에 한 번도 반영 못 함)를
    복원이 실패한 날마다 재현한다. 실패는 맨 끝에서 sims_ok으로 낸다.
    """
    step = restore_step()
    assert 'sims_ok=0' in step, '복원 실패를 sims_ok으로 표시하지 않는다'
    assert 'exit 1' not in step, (
        '복원 실패에 hard exit이 들어갔다 — 그 날의 종가·OHLCV 배포가 통째로 사라진다')


def test_복원이_비었는지_검사한다():
    """clone·sparse·cp가 각자 성공해도 결과가 빌 수 있다.

    빈 data/로 심을 돌리면 base_simulator가 `os.path.exists(state_file)`이라
    전 심이 초기 자본 템플릿으로 리셋되고, 그 백지가 배포돼 db-data의 진짜
    이력을 덮는다.
    """
    step = restore_step()
    assert "name 'sim_*_state.json'" in step, (
        '복원 결과가 비었는지(심 상태 0개) 검사하지 않는다')
    assert '[ -s "$PAT" ]' in step, (
        'sparse 패턴이 비었는지 검사하지 않는다 — git이 빈 목록을 받아 성공하면 '
        'data/가 통째로 빈다')
