"""시총 top100을 **한 사이클 안에서 공유**한다.

2026-12-07 측정에서 한 사이클에 `fetch_top100(100)`이 최대 4회 돌았다:

    C3 실전   program_trader._resolve_candidates → sim.get_universe()
    C3 페이퍼 trade_engine이 **비EOD 심 전부**에 get_universe()
    심5·심10  둘 다 진입 허용 횡보에서 fetch_top100(100)을 부른다
    (+ _fetch_top100_breadth는 같은 네이버 엔드포인트지만 목적·정책이 달라
      `fetch_top100`을 안 거친다 — 공유 범위 **밖**이다)

공유하는 이유는 낭비가 아니라 **파리티**다. 한 번의 `fetch_top100(100)`은
HTTP 요청 **2회**로 조립되는 비스냅샷이라 호출마다 순서가 달라지고(15초 간격
7/7 불일치), 장중에는 100/101위 경계(시총 차 약 0.6%)가 움직일 수 있다.
실전과 페이퍼가 다른 목록을 보면 **실전이 본 적 없는 종목을 페이퍼만 사는**
상태가 가능하다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import ast

from src.data import market_cap_universe as mcu


def _row(code, price=1000.0, volume=10, rate=1.0):
    return {'code': code, 'name': f'종목{code}', 'price': price, 'change_rate': rate,
            'volume': volume, 'amount': None, 'market_cap': 1.0}


class _Source:
    """네이버 목록 조회를 세는 가짜 원천."""

    def __init__(self, rows=None):
        self.calls = 0
        self.rows = rows if rows is not None else [_row('005930'), _row('000660')]

    def __call__(self, kind, market, limit):
        self.calls += 1
        return list(self.rows)


def _patch(monkeypatch, src):
    monkeypatch.setattr(mcu.naver_api, 'stock_list', src)
    mcu.reset_top100_cache()


def test_한_사이클의_두_호출이_원천을_한_번만_때린다(monkeypatch):
    """이 테스트가 변경의 핵심이다 — 실전·페이퍼가 같은 목록을 본다.

    원천이 **호출마다 경계 종목을 바꾼다.** 장중 100/101위 경계가 움직이는
    것을 그대로 흉내낸 것이고(시총 차 약 0.6%), 그래서 아래 두 단언은 서로
    독립이다 — 호출 수만 보면 "공유했다"까지고, 목록이 같은지까지 봐야
    "파리티가 섰다"가 된다. 고치기 전 코드는 원천 2회 · 목록 불일치였다.
    """
    calls = []

    def churning(kind, market, limit):
        calls.append(1)
        tail = '353200' if len(calls) % 2 else '138930'
        return [_row('005930'), _row('000660'), _row(tail)]

    _patch(monkeypatch, churning)

    real = mcu.fetch_top100(limit=100)       # C3 실전 경로가 먼저 돈다
    paper = mcu.fetch_top100(limit=100)      # C3 페이퍼 경로

    assert len(calls) == 1, f'원천을 {len(calls)}회 때렸다 — 공유가 안 됐다'
    assert [r['code'] for r in real] == [r['code'] for r in paper], (
        '실전과 페이퍼가 다른 목록을 본다 — 실전이 못 본 종목을 페이퍼가 살 수 있다')


def test_리셋하면_다음_사이클은_새로_받는다(monkeypatch):
    """C1은 한 프로세스에서 바퀴를 반복한다. 안 끊으면 지난 바퀴로 매매한다."""
    src = _Source()
    _patch(monkeypatch, src)

    mcu.fetch_top100(limit=100)
    mcu.reset_top100_cache()
    mcu.fetch_top100(limit=100)

    assert src.calls == 2, '리셋이 공유를 끊지 않았다'


def test_캐시_적중은_사본을_준다(monkeypatch):
    """`_enrich_universe`가 넘겨받은 dict를 제자리에서 변이시킨다.

    같은 객체를 두 경로에 주면 먼저 돈 쪽의 보강이 뒤에 도는 쪽의 후보를
    오염시킨다 — `trade_engine`이 이미 같은 이유로 심마다 사본을 만든다.
    """
    src = _Source()
    _patch(monkeypatch, src)

    first = mcu.fetch_top100(limit=100)
    first[0]['_needs_live_price'] = True     # 보강이 하는 짓
    first[0]['price'] = 999_999

    second = mcu.fetch_top100(limit=100)

    assert '_needs_live_price' not in second[0], '앞 경로의 변이가 뒤 경로로 번졌다'
    assert second[0]['price'] == 1000, '앞 경로가 덮은 가격이 뒤 경로에 보인다'
    assert first[0] is not second[0]


def test_조회_실패는_캐시하지_않는다(monkeypatch):
    """실패를 캐시하면 한 번의 장애가 TTL 동안 연장된다."""
    state = {'fail': True}

    def flaky(kind, market, limit):
        if state['fail']:
            raise OSError('naver down')
        return [_row('005930')]

    _patch(monkeypatch, flaky)

    assert mcu.fetch_top100(limit=100) is None
    state['fail'] = False
    assert mcu.fetch_top100(limit=100) is not None, '실패가 캐시돼 복구를 막았다'


def test_빈_응답도_캐시하지_않는다(monkeypatch):
    state = {'empty': True}

    def flaky(kind, market, limit):
        return [] if state['empty'] else [_row('005930')]

    _patch(monkeypatch, flaky)

    assert mcu.fetch_top100(limit=100) is None
    state['empty'] = False
    assert mcu.fetch_top100(limit=100) is not None


def test_TTL이_지나면_새로_받는다(monkeypatch):
    src = _Source()
    _patch(monkeypatch, src)

    clock = {'t': 1000.0}
    monkeypatch.setattr(mcu.time, 'monotonic', lambda: clock['t'])

    mcu.fetch_top100(limit=100)
    clock['t'] += mcu._TTL_SEC - 1
    mcu.fetch_top100(limit=100)
    assert src.calls == 1, 'TTL 안인데 새로 받았다'

    clock['t'] += 2
    mcu.fetch_top100(limit=100)
    assert src.calls == 2, 'TTL이 지났는데 묵은 목록을 줬다'


def test_fetch_주입은_캐시를_우회한다(monkeypatch):
    """주입 경로는 호출부가 원천을 정한다 — 공유 대상이 아니다."""
    shared = _Source()
    _patch(monkeypatch, shared)
    injected = _Source(rows=[_row('035420')])

    mcu.fetch_top100(limit=100, fetch=injected)
    mcu.fetch_top100(limit=100, fetch=injected)

    assert injected.calls == 2, '주입했는데 캐시가 가로챘다'
    assert shared.calls == 0


def test_TTL은_C1_바퀴_간격보다_길다():
    """그래서 C1은 TTL에 의존하면 안 되고 **바퀴마다 리셋**해야 한다.

    바퀴는 실측 70~95초다(`scripts/trade_loop.py` 머리말). 이 단언이 깨지면
    "TTL이 알아서 끊어 준다"는 오해가 생길 수 있으므로 수치를 고정한다.
    """
    assert mcu._TTL_SEC > 95


# ── 배선 가드 ──
#
# 이 레포는 "배선 누락"으로 반복해 데였다(배포 목록 vs 복원 목록, 재시도 루프의
# 격리). 리셋이 빠지면 **지난 사이클 유니버스로 매매한다** — 조용히 틀린다.

def _calls_reset(path, finder):
    tree = ast.parse(open(path, encoding='utf-8').read())
    node = finder(tree)
    assert node is not None, f'{path}에서 대상 노드를 못 찾았다'
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == 'reset_top100_cache'
               for n in ast.walk(node))


def test_C3_사이클_시작에_리셋이_걸려_있다():
    def find(tree):
        for n in ast.walk(tree):
            if isinstance(n, ast.ClassDef):
                for m in n.body:
                    if isinstance(m, ast.FunctionDef) and m.name == 'run':
                        return m
        return None

    assert _calls_reset('src/pipeline/workers/trade_engine.py', find), (
        'C3 사이클 시작의 reset_top100_cache()가 사라졌다 — 다음 사이클이 '
        '지난 유니버스를 본다')


def test_C1_바퀴_루프_안에_리셋이_걸려_있다():
    def find(tree):
        for n in ast.walk(tree):
            # 바퀴 루프는 `while True:` 하나뿐이다.
            if (isinstance(n, ast.While) and isinstance(n.test, ast.Constant)
                    and n.test.value is True):
                return n
        return None

    assert _calls_reset('scripts/trade_loop.py', find), (
        'C1 바퀴 루프 **안**의 reset_top100_cache()가 사라졌다 — 한 프로세스가 '
        '바퀴를 반복하므로 지난 바퀴 유니버스로 매매한다')
