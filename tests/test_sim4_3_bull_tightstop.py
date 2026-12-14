"""[심4-3] 심4에서 손절 폭 **하나만** 다르다는 것을 고정한다.

이 심의 존재 이유가 "심4 vs 심4-3 = 손절 폭 효과"이므로, 다른 축이 하나라도
갈리면 비교가 무엇을 재는지 알 수 없게 된다. 그래서 여기서 검사하는 것은
동작 하나(배수)와 **나머지 전부가 같다는 사실**이다.

2026-12-14 신설. 반사실 t=2.49가 본페로니 2.57에 미달해 심4를 고치지 않고
따로 띄웠다 — docs/SIM_LESSONS.md의 심4-3 절 참고.
"""
import csv
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.strategy.simulators.sim4_bull_momentum import BullMomentumSimulator
from src.strategy.simulators.sim4_3_bull_tightstop import BullTightStopSimulator

NAV = 3_000_000
# 인접 차이가 전부 20 → calculate_atr 20 → 평단 1000에서 atr_pct 2.0%.
# 손절선은 심4 −6.0%, 심4-3 −3.0%. 지그재그인 것은 기존 심4 테스트와 같은
# 픽스처를 쓰기 위해서다(docs/SIM_LESSONS.md 픽스처 레슨).
ZIGZAG = [1000, 1020, 1000, 1020, 1000]


def _sim(cls, tmp_path, portfolio=None):
    s = cls(initial_cash=NAV)
    s.state_file = str(tmp_path / f"{cls.__name__}.json")
    s.csv_file = str(tmp_path / f"{cls.__name__}.csv")
    s.log_file = str(tmp_path / f"{cls.__name__}.log")
    s.state = {'initial_cash': NAV, 'cash': NAV, 'invested': 0, 'portfolio': portfolio or {},
               'peak_nav': NAV, 'total_fees': 0, 'history': [NAV], 'daily_trades': [],
               'cooldown_codes': {}}
    return s


def _held(code='H1', avg=1000):
    return {code: {'name': code, 'quantity': 10, 'avg_price': avg, 'peak_price': avg}}


def _rows(closes):
    return [{'date': f'202011{10 + i:02d}', 'close': c} for i, c in enumerate(closes)]


# ── 바꾼 것: 손절 폭 ────────────────────────────────────────────

def test_같은_가격에서_심4_3만_손절한다(tmp_path):
    """공급 이력을 붙여 두 심을 같은 입력으로 돌린다."""
    hist = _rows(ZIGZAG)                                    # ATR 20 → atr_pct 2.0%

    for cls, should_sell in ((BullMomentumSimulator, False), (BullTightStopSimulator, True)):
        sim = _sim(cls, tmp_path, _held())
        sim.price_history = {'H1': hist}
        sim.run([], {'H1': 960})                            # −4%
        sold = 'H1' not in sim.state['portfolio']
        assert sold is should_sell, (
            f"{cls.__name__}: −4%에서 매도 {sold} (기대 {should_sell}). "
            f"손절선 = ATR {cls.ATR_STOP_MULT}배 × 2.0% = −{cls.ATR_STOP_MULT * 2:.1f}%"
        )


def test_둘_다_파는_깊은_손실은_그대로다(tmp_path):
    """심4-3이 더 많이 파는 심이지 다르게 파는 심이 아니다 — 심4가 자르는 구간은
    심4-3도 자른다. 포함 관계가 깨지면 비교가 단조롭지 않다."""
    hist = _rows(ZIGZAG)

    for cls in (BullMomentumSimulator, BullTightStopSimulator):
        sim = _sim(cls, tmp_path, _held())
        sim.price_history = {'H1': hist}
        sim.run([], {'H1': 900})                            # −10%: 양쪽 손절선 아래
        assert 'H1' not in sim.state['portfolio'], f'{cls.__name__}가 −10%를 안 잘랐다'


# ── 바꾸지 않은 것 ──────────────────────────────────────────────

def test_손절_배수와_태그_말고는_전부_상속한다(tmp_path):
    """클래스 속성을 전수 대조한다. 새 상수가 심4에 생겨도 심4-3이 자동으로
    따라가고, 누가 심4-3에만 값을 덮으면 여기서 걸린다."""
    diff = {
        k for k in vars(BullTightStopSimulator)
        if not k.startswith('__') and k not in ('ATR_STOP_MULT', 'TAG')
    }

    assert diff == {'__init__'} - {'__init__'} or diff == set(), (
        f'심4-3이 손절 배수·태그 말고 다른 것을 덮었다: {sorted(diff)} — '
        f'비교가 손절 폭 효과를 못 재게 된다'
    )


def test_진입과_불타기_상수가_심4와_같다():
    """상속이면 자동이지만, 누가 심4-3에 값을 복사해 넣는 순간 조용히 갈린다."""
    for attr in ('MAX_HOLDINGS', 'POSITION_WEIGHT', 'ADX_MAX'):
        assert getattr(BullTightStopSimulator, attr) == getattr(BullMomentumSimulator, attr), attr


def test_배수는_심4보다_조이는_쪽이다():
    """완화 방향으로 뒤집히면 이 심의 근거(반사실 단조 개선)와 반대가 된다."""
    assert BullTightStopSimulator.ATR_STOP_MULT < BullMomentumSimulator.ATR_STOP_MULT
    assert BullTightStopSimulator.ATR_STOP_MULT == 1.5


# ── 구분 가능성 ─────────────────────────────────────────────────

def test_태그가_달라_기록에서_구분된다(tmp_path):
    """CSV는 심별로 나뉘지만 reason 문자열이 같으면 **합쳐 분석할 때 섞인다.**
    실제로 12-14 검토에서 세 심의 매매기록을 한데 모아 청산 사유별로 집계했고,
    그때 reason이 유일한 구분자였다.

    `daily_trades`에는 reason이 없다(날짜·승패뿐) — 기록은 CSV로 간다."""
    assert BullTightStopSimulator.TAG != BullMomentumSimulator.TAG

    sim = _sim(BullTightStopSimulator, tmp_path, _held())
    sim.price_history = {'H1': _rows(ZIGZAG)}
    sim.run([], {'H1': 900})                                # −10%: 손절

    assert 'H1' not in sim.state['portfolio'], '전제가 깨졌다 — 손절이 안 났다'
    rows = [r for r in csv.DictReader(io.open(sim.csv_file, encoding='utf-8-sig'))]
    sells = [r for r in rows if r.get('action') == 'SELL']
    assert sells, f'CSV에 매도 기록이 없다: {rows}'
    assert all(BullTightStopSimulator.TAG in r['reason'] for r in sells), sells
    assert not any('상승모멘텀' in r['reason'] for r in sells), sells


def test_상태_파일이_심4와_겹치지_않는다():
    """같은 파일을 쓰면 두 심이 서로의 포트폴리오를 덮어쓴다."""
    a = BullMomentumSimulator()
    b = BullTightStopSimulator()

    assert a.state_file != b.state_file
    assert a.csv_file != b.csv_file
    assert 'bulltight' in b.state_file.lower()
