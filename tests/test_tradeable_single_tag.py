"""매매 가능한 심은 턴 내내 태그가 하나여야 한다.

턴당 계좌가 '확정 청산 기준'이려면 `switch_tag`의 MTM 락인(아직 안 판 종목의
평가손익을 by_tag에 확정 귀속)이 발화하면 안 된다. 그 락인은 `_resolve_active_tag`가
sim_id가 아닌 값을 돌려줄 때만 걸린다 — 심10이 그랬고, 그래서 실전 선택지에서 뺐다.
이 테스트가 깨지면 라벨과 계산이 갈린 것이다.
"""


def test_매매가능_심은_전부_자기_id를_태그로_쓴다():
    from src.strategy.registry import get_tradeable_simulator_ids
    from src.pipeline.workers.program_trader import _resolve_active_tag
    for sim_id in get_tradeable_simulator_ids():
        for snap in ({}, {'active_slot': 'daytrade'}, {'active_regime': 'BULL'},
                     {'active_slot': 'daytrade', 'active_regime': 'BULL'}):
            assert _resolve_active_tag(sim_id, snap) == sim_id, sim_id
