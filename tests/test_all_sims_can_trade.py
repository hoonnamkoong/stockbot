"""완벽한 후보를 줘도 못 사는 심이 있는지 잠근다.

전략 신호가 없어서 안 사는 것과, **구조 때문에 어떤 후보를 줘도 못 사는 것**은
다르다. 후자는 배포된 채 영원히 0건이 되고, 로그에는 "주문 없음"으로만 보인다.

실제로 그렇게 된 적이 있다:
  - 심5(레인지)는 버즈 후보(급등주)를 받아 "박스권 저점 매수"가 구조적으로
    불가능했다. 2026-08-14 실측: 저점에 가장 가까운 종목조차 저점 대비 +24%,
    기준은 +3% 이내. 유니버스를 시총 상위(중립)로 바꿔 풀었다.
  - 심4-1은 체결강도 게이트가 유니버스에 없는 필드를 요구해 전 종목이 막혔다.

각 심은 **전략이 다르므로 요구 입력도 다르다** — 상승 모멘텀 후보가 동시에
박스권 저점일 수는 없다. 그래서 하나의 후보를 돌려쓰지 않고 심별로 맞춘다.
여기서 실패하면 "그 심은 어떤 시장에서도 못 산다"는 뜻이다.

사이징(MAX_HOLDINGS × POSITION_WEIGHT)도 함께 확인된다 — 상수를 참조하므로
값을 바꿔도 이 파일은 깨지지 않는다.
"""
import os
import random
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
MANIFEST = os.path.join(ROOT, 'src', 'strategy', 'strategy_manifest.yaml')

NAV = 3_000_000

# 2026-12-15: 종목당 비중이 0.23이 되어 0.23 × 5 = 115%다. 균일가 후보에서는
# 주수 내림이 0이라 명목 그대로 가고, 그래서 **막내 한 칸이 현금 부족으로 잘린다**
# (`buy()`가 False를 돌려주고 `_apply`가 로그를 남긴다). 여기서 확인하는 것은
# '구조적으로 살 수 있는가'이므로 MAX_HOLDINGS - 1로 센다 — 그 한 칸이 잘리는
# 것 자체는 tests/test_sim_capital_utilization.py가 따로 고정한다.
BIG_AMOUNT = 50_000_000_000
# ADX가 20~60에 들도록 지그재그. 완전 단조 상승은 ADX 100이라 상한(60)에 걸린다.
ZIGZAG = [1000, 1080, 1000, 1080, 1120]
# 박스권 20일: 저점 900 / 고점 1100 (폭 22% >= 8%). 끝이 900으로 흘러내려
# 현재가 900에서 RSI2 과매도(약 6 < 15) — 심5 진입 조건(2026-09-29)을 만족한다.
BOX = [1000, 1100, 950, 1080, 1000, 1100, 960, 1050, 980, 1100,
       940, 1090, 1000, 1100, 1050, 1000, 960, 930, 910, 900]


def _view(cash=NAV):
    return {'nav': NAV, 'cash': cash, 'portfolio': {}, 'cooldown_codes': {}}


def _buys(orders):
    return [o for o in orders if o['action'] == 'BUY']


# ── 심4-1 단타 / 심4 모멘텀 ──────────────────────────────────────────

def _momentum(i):
    # 이력 계약: 직전 4개 종가 + 현재가(ZIGZAG[-1]) = 5값. ADX 42.9(하한 20 +22.9, 상한 60 -17.1)
    return {'code': f'{i:06d}', 'name': f'모멘텀{i}', 'price': ZIGZAG[-1],
            'amount': BIG_AMOUNT,
            'price_history': [{'date': f'202011{10 + k:02d}', 'close': c}
                              for k, c in enumerate(ZIGZAG[:-1])],
            'change_rate': '+3.00%', 'tick_power': 180.0,
            'orgn_fake_ntby_qty': 100_000, 'frgn_fake_ntby_qty': 100_000}


def test_sim4_1_daytrade_can_buy():
    from src.strategy.simulators.sim4_bull_daytrading import (
        MAX_HOLDINGS, POSITION_WEIGHT, decide_bull_daytrade,
    )
    cands = [_momentum(i) for i in range(MAX_HOLDINGS + 3)]

    b = _buys(decide_bull_daytrade(_view(), cands, {}))

    assert len(b) == MAX_HOLDINGS
    assert b[0]['quantity'] == int(NAV * POSITION_WEIGHT / ZIGZAG[-1])


def test_sim4_momentum_can_buy(tmp_path):
    """심4(모멘텀)에 이 테스트가 **없었다** — 2026-12-04에 드러났다.

    `_momentum()` 후보 메이커는 "심4-1 단타 / 심4 모멘텀"용으로 이미 있었는데
    쓰는 쪽이 심4-1 하나뿐이었다. tradeable 6개 중 5개만 커버하면서, 정작
    tradeable이 아닌 심6은 커버하고 있었다. 목록을 손으로 적은 결과다 —
    아래 `test_tradeable_심은_전부_살_수_있는지_검사된다`가 그걸 막는다.

    심4-1과 달리 순수 `decide_*` 함수가 없어 클래스를 돌린다.
    """
    from src.strategy.simulators.sim4_bull_momentum import BullMomentumSimulator
    s = _sim(BullMomentumSimulator, tmp_path)
    cands = [_momentum(i) for i in range(s.MAX_HOLDINGS + 3)]

    s.run(cands, {c['code']: ZIGZAG[-1] for c in cands})

    assert len(s.state['portfolio']) == s.MAX_HOLDINGS - 1
    held = s.state['portfolio'][cands[0]['code']]
    assert held['quantity'] == int(NAV * s.POSITION_WEIGHT / ZIGZAG[-1])


def test_sim4_2_ride_can_buy(tmp_path):
    """심4-2(라이딩). 2026-12-14에 실전 선택지로 올리면서 추가했다 —
    `test_tradeable_심은_전부_살_수_있는지_검사된다`가 요구한다.

    진입은 심4-1의 `decide_bull_daytrade`를 그대로 부르므로 같은 후보로 산다.
    여기서 확인하는 것은 **그 호출이 실제로 주문까지 이어지는지**다. 심4-2는
    청산 주문을 `_ride_filter`로 한 번 거르는데, 그 필터가 매수 주문까지
    건드리면 "신호가 없어 안 샀다"와 구분되지 않는 침묵이 된다.
    """
    from src.strategy.simulators.sim4_2_bull_ride import BullRideSimulator
    # 사이징 상수가 이 심의 클래스에 없다 — 진입을 심4-1에 위임하므로 그 **모듈**
    # 상수가 실효값이다. 심4·심4-3은 클래스 속성이라 `s.MAX_HOLDINGS`로 읽히는데
    # 여기서는 AttributeError가 난다. 세 심이 같은 값을 쓰지만 사는 곳이 다르다.
    from src.strategy.simulators.sim4_bull_daytrading import MAX_HOLDINGS, POSITION_WEIGHT
    s = _sim(BullRideSimulator, tmp_path)
    cands = [_momentum(i) for i in range(MAX_HOLDINGS + 3)]

    s.run(cands, {c['code']: ZIGZAG[-1] for c in cands})

    assert len(s.state['portfolio']) == MAX_HOLDINGS - 1
    held = s.state['portfolio'][cands[0]['code']]
    assert held['quantity'] == int(NAV * POSITION_WEIGHT / ZIGZAG[-1])


# ── 심5 레인지 (박스권 저점) ─────────────────────────────────────────

def _box(i):
    return {'code': f'{i:06d}', 'name': f'박스{i}', 'price': 900,
            'amount': BIG_AMOUNT, 'price_history': [{'date': f'202010{i + 1:02d}', 'close': c} for i, c in enumerate(BOX)],
            'change_rate': '+0.50%'}


def test_sim5_range_can_buy():
    """이 심이 2026-08-14까지 구조적으로 못 사던 자리다."""
    from src.strategy.simulators.sim5_sideways_swing import (
        MAX_HOLDINGS, POSITION_WEIGHT, decide_sideways,
    )
    cands = [_box(i) for i in range(MAX_HOLDINGS + 3)]

    b = _buys(decide_sideways(_view(), cands, {c['code']: 900 for c in cands},
                              allow_entry=True))

    assert len(b) == MAX_HOLDINGS
    assert b[0]['quantity'] == int(NAV * POSITION_WEIGHT / 900)


# ── 심6 GTAA-KR5 (10-01 재목적화: 상시 방어형 자산배분, 관찰 심) ───────────

def test_sim6_gtaa_can_buy():
    """5자산이 전부 10개월선 위면 각 20%씩 산다 — 구조적으로 못 사는 심이 아니다."""
    from src.strategy.simulators.sim6_bear_hedge import ASSETS, ASSET_WEIGHT, decide_gtaa
    prices = {a['code']: 1000 for a in ASSETS}

    b = _buys(decide_gtaa(_view(), prices, {c: 'above' for c in prices}, {}))

    assert len(b) == len(ASSETS) == 5
    assert b[0]['quantity'] == int(NAV * ASSET_WEIGHT / 1000)


# ── 심1 심리 (버즈) ──────────────────────────────────────────────────

_WORDS = ['실적', '수주', '신제품', '흑자', '증설', '계약', '수출', '특허']


def _buzz(i, hot=False, rng=None):
    rng = rng or random.Random(7)
    n = 300 if hot else 25
    # 제목이 같으면 도배(spam)로 걸린다. 1인 1글이어야 posts_per_poster가 1이다.
    posts = [{'title': f'{rng.choice(_WORDS)} {rng.randint(1, 9999)} 소식 {j}',
              'likes': rng.randint(1, 50)} for j in range(n)]
    return {'code': f'{i:06d}', 'name': f'버즈{i}', 'price': 1000,
            'amount': BIG_AMOUNT, 'sparkline_price': [980, 1000, 985, 1000, 1000],
            # 심1 진입 ADX는 날짜 붙은 직전 4종가 + 현재가(1000)를 읽는다: ADX 40(문턱 15)
            'price_history': [{'date': f'200001{k:02d}', 'close': c}
                              for k, c in enumerate([980, 1000, 985, 1000], 1)],
            'change_rate': '+0.80%',            # 아직 안 오른 상태여야 산다
            'tick_power': 180.0, 'sentiment': '긍정',
            'frgn_fake_ntby_qty': 50_000, 'orgn_fake_ntby_qty': 50_000,
            'posts': posts, 'recent_posts_count': n, 'unique_posters': n,
            'total_likes': sum(p['likes'] for p in posts),
            # 심1은 `buzz_ratio`를 입력으로 읽지 않는다 — posts/avg_posts로 직접
            # 계산한다. 전에 여기 있던 'buzz_ratio' 키는 아무도 안 읽었고, 진짜
            # 입력인 avg_posts가 빠져 있어 `or 1` 폴백이 비율을 글 수로 만들었다
            # (2026-11-24). 의도한 배수를 실제 입력으로 준다: hot 300/50=6.0x.
            'avg_posts': 50 if hot else n}


def test_sim1_psych_can_buy():
    """버즈는 후보 간 **상대 비교**(z-score)라 표본이 필요하다.
    전부 똑같으면 z가 0이라 아무도 안 튄다."""
    from src.strategy.simulators.sim1_psych import MIN_SAMPLE, POSITION_WEIGHT, decide_psych
    rng = random.Random(7)
    cands = [_buzz(i, rng=rng) for i in range(MIN_SAMPLE + 4)] + [_buzz(99, hot=True, rng=rng)]

    orders, _diags, _snap = decide_psych(_view(), cands, {c['code']: 1000 for c in cands})
    b = _buys(orders)

    assert len(b) == 1, '버즈가 튀는 한 종목만 사야 한다'
    assert b[0]['quantity'] == int(NAV * POSITION_WEIGHT / 1000)


# ── 심2 수급 / 심3 가치 / 심7 리포트 ─────────────────────────────────

def _sim(cls, tmp_path):
    os.environ['SIM_STATE_DIR'] = str(tmp_path)
    s = cls(initial_cash=NAV)
    s.save_state = lambda *a, **k: None
    s.state['cash'] = NAV
    s.state['portfolio'] = {}
    return s


def test_sim3_value_can_buy(tmp_path):
    from src.strategy.simulators.sim3_risk import SmartRiskSimulator
    s = _sim(SmartRiskSimulator, tmp_path)
    # per/pbr이 아니라 **per_ttm/pbr_ttm**을 준다. 2026-08-17에 심3의 밸류에이션
    # 기준을 연간 결산 → TTM으로 바꿨다(연간 기준은 실적 개선주를 비싸게 보이게 해
    # 저평가 필터가 반대로 작동했다). 후보에 TTM이 없으면 심3이 KIS를 조회하는데,
    # 테스트에서 네트워크를 타면 안 되므로 여기서 주입한다.
    cands = [{'code': f'{i:06d}', 'name': f'가치{i}', 'price': 1000,
              'amount': 50_000_000_000, 'per_ttm': 5.0, 'pbr_ttm': 0.5,
              'sector_name': '반도체',
              # 심3는 날짜 붙은 price_history(직전 5종가)를 읽는다. 오늘가(1000)가 5거래일
              # 전(900)보다 높아 반등 게이트를 지나고 ADX도 문턱(20)을 넘는 이력.
              'price_history': [{'date': f'202011{10 + j:02d}', 'close': 900 + 20 * j}
                                for j in range(5)]}
             for i in range(s.MAX_HOLDINGS + 3)]

    s.run(cands, {c['code']: 1000 for c in cands})

    assert len(s.state['portfolio']) == s.MAX_HOLDINGS - 1


# ── 심10 오케스트레이터 (국면별 위임) ────────────────────────────────

@pytest.mark.parametrize('regime6, maker', [('BEAR', _momentum), ('BULL', _momentum)])
def test_sim10_can_buy_in_each_regime(tmp_path, monkeypatch, regime6, maker):
    """심10은 자체 진입 로직이 없다 — 국면에 따라 하위 전략을 그대로 부른다.
    그래서 하위 전략이 막히면 심10도 같이 막힌다(8월 0건이 그랬다).

    **라우팅 축은 전일 확정 6단계다**(2026-11-24). 2026-12-10부터 하락계도
    상승계와 같은 단타다(그래서 두 칸이 같은 후보 메이커를 쓴다) — 하락계
    40거래일에서 눌림목 +2.6bp/일, 단타 +12.4bp/일이었다. 하락계가 박스권
    저점을 더는 안 산다는 회귀 방향은 test_sim10_regime_gate.py가 지킨다."""
    from src.strategy.simulators import sim10_orchestrator
    from src.strategy.simulators.sim10_orchestrator import Sim10OrchestratorSimulator
    monkeypatch.setattr(sim10_orchestrator, 'read_regime6_confirmed', lambda *a, **k: regime6)
    s = _sim(Sim10OrchestratorSimulator, tmp_path)
    s._read_regime = lambda: ('SIDEWAYS', 70.0)   # 3단계는 기록용이라 라우팅을 안 바꾼다
    cands = [maker(i) for i in range(8)]

    s.run(cands, {c['code']: c['price'] for c in cands})

    assert s.state['portfolio'], f'{regime6}에서 한 종목도 못 샀다'


@pytest.mark.parametrize('regime6', ['WEAK_SIDEWAYS', 'STRONG_SIDEWAYS'])
def test_sim10_sideways_does_not_buy(tmp_path, monkeypatch, regime6):
    """횡보계는 '살 수 있다'가 아니라 '사지 않는다'다(현금 대기, 보유분 청산 —
    10-01의 결정을 2026-11-24에 6단계 축으로 옮겼다). 구 심6 진입 조건을 완벽히
    만족하는 인버스 후보를 줘도 0건이어야 한다."""
    from src.strategy.simulators import sim10_orchestrator
    from src.strategy.simulators.sim10_orchestrator import Sim10OrchestratorSimulator
    monkeypatch.setattr(sim10_orchestrator, 'read_regime6_confirmed', lambda *a, **k: regime6)
    s = _sim(Sim10OrchestratorSimulator, tmp_path)
    s._read_regime = lambda: ('SIDEWAYS', 20.0)
    inv = {'code': '114800', 'name': 'KODEX 인버스', 'price': 1200,
           'sparkline_price': [1000, 1050, 1100, 1150, 1200], 'change_rate': '+2.00%'}

    s.run([inv] + [_momentum(i) for i in range(8)], {'114800': 1200})

    assert s.state['portfolio'] == {}


# ── 커버리지 가드 (2026-12-04 추가) ──────────────────────────────────

def _tradeable_modules():
    """매니페스트에서 `tradeable: true`인 심의 모듈 leaf 이름."""
    sims = yaml.safe_load(open(MANIFEST, encoding='utf-8'))['simulators']
    return sorted(
        s['module'].rsplit('.', 1)[-1]
        for s in sims
        if s.get('active', True) and s.get('tradeable')
    )


def test_tradeable_심은_전부_살_수_있는지_검사된다():
    """이 파일의 심 목록은 **열거**였다 — 그래서 빠진 것을 여기서 찾는다.

    2026-12-04 실측: tradeable 6개 중 `sim4_bull_momentum`에 테스트가 없었고,
    정작 tradeable이 아닌 `sim6_bear_hedge`는 커버하고 있었다. 사람이 목록을
    읽어 알아차리길 기대하는 구조였고, 그래서 몇 달을 살았다.

    이제 매니페스트에서 거꾸로 찾는다 — 새 매매심을 넣으면 여기서 걸린다.
    "어떤 후보를 줘도 못 사는 심"은 배포된 채 영원히 0건이 되고 로그에는
    "주문 없음"으로만 보이므로, 그 공백이 조용한 쪽이다.

    소스 스캔이라 주석에만 이름을 적어도 통과한다는 한계가 있다. 그 경우까지
    막으려면 테스트 함수 이름 규약을 강제해야 하는데, 심마다 요구 입력이
    달라(파일 상단 docstring 참고) 규약이 먼저 깨진다. 넓은 쪽으로 틀리는
    대신 **빠진 것은 반드시 잡는다**.
    """
    with open(__file__, encoding='utf-8') as f:
        src = f.read()
    missing = [m for m in _tradeable_modules() if m not in src]
    assert not missing, (
        'tradeable 심에 "살 수 있나" 테스트가 없다: ' + ' · '.join(missing)
        + '\n매니페스트에 tradeable: true로 넣었으면 이 파일에 테스트를 추가할 것. '
          '구조적으로 못 사는 심은 로그에서 "신호가 없어 안 샀다"와 같은 모양이다.'
    )


def test_매니페스트에서_tradeable을_실제로_읽는다():
    """위 테스트가 0건을 통과로 읽지 않게 한다.

    `tradeable` 키 이름이 바뀌거나 매니페스트 구조가 바뀌면 `_tradeable_modules()`가
    빈 목록을 돌려주고, 그러면 위 테스트는 **아무것도 검사하지 않으면서 초록**이 된다.
    이 레포에서 반복해 당한 모양이다(글롭 0매치·전부 skip·수집 0건).
    """
    mods = _tradeable_modules()
    assert len(mods) >= 5, (
        f'tradeable 심이 {len(mods)}개로 읽혔다 — 매니페스트 구조나 키 이름이 '
        f'바뀐 것으로 보인다. 읽힌 값: {mods}'
    )
