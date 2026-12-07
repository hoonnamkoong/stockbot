# -*- coding: utf-8 -*-
"""결정 스냅샷 — 폰 워커와 옛 경로를 비교할 유일한 재료.

이 파일이 없으면 3단계(그림자 운전)의 "결정 불일치 0"을 **잴 수가 없다.**
그리고 잴 수 없는 게이트는 게이트가 아니다.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.data import decision_log as dl


# ── input_hash: "같은 입력이었나"를 판정하는 근거 ──────────────────

def test_같은_입력은_같은_지문이다():
    a = {'code': '005930', 'price': 70000, 'tick_power': 103.4}
    b = {'code': '005930', 'price': 70000, 'tick_power': 103.4}
    assert dl.input_hash(a) == dl.input_hash(b)


def test_결정에_쓰이는_값이_바뀌면_지문이_바뀐다():
    a = {'price': 70000, 'tick_power': 103.4}
    b = {'price': 70100, 'tick_power': 103.4}
    assert dl.input_hash(a) != dl.input_hash(b)


def test_무관한_필드는_지문을_바꾸지_않는다():
    """**전체 키를 해싱하면 안 되는 이유.** 이름이나 섹터가 달라졌다고
    '입력이 달랐다'가 되면 게이트가 모든 불일치를 면제해 버린다."""
    a = {'price': 70000, 'name': '삼성전자', 'sector_name': '반도체'}
    b = {'price': 70000, 'name': 'SAMSUNG', 'sector_name': 'semi'}
    assert dl.input_hash(a) == dl.input_hash(b)


def test_결손과_0은_다른_입력이다():
    """이 레포가 반복해서 당한 혼동이라 해시에서도 가른다."""
    missing = {'price': 70000}
    zero = {'price': 70000, 'tick_power': 0}
    assert dl.input_hash(missing) != dl.input_hash(zero)


# ── build_rows: 결정 셋을 가른다 ─────────────────────────────────

CANDS = [{'code': 'A', 'price': 100}, {'code': 'B', 'price': 200},
         {'code': 'C', 'price': 300}]


def _rows(**kw):
    kw.setdefault('runner', 'actions')
    return {r['code']: r for r in dl.build_rows('Sim4-1', CANDS, **kw)}


def test_산_종목은_entry다():
    r = _rows(funnel=[], orders=[{'code': 'A', 'action': 'BUY'}])
    assert r['A']['decision'] == 'entry'


def test_탈락한_종목은_이유와_함께_skip이다():
    r = _rows(funnel=[{'code': 'B', 'reason': 'adx_high'}], orders=[])
    assert r['B']['decision'] == 'skip'
    assert r['B']['reason'] == 'adx_high'


def test_기록이_없는_후보는_seen이다():
    """조기종료(max_holdings에서 break)로 평가에 도달하지 못한 후보다.
    skip에 섞으면 '탈락했다'가 되어 불일치 판정이 오염된다."""
    r = _rows(funnel=[{'code': 'B', 'reason': 'adx_high'}],
              orders=[{'code': 'A', 'action': 'BUY'}])
    assert r['C']['decision'] == 'seen'
    assert r['C']['reason'] == ''


def test_한_종목은_한_행만_받는다():
    """탈락 기록과 매수가 함께 있으면 매수가 이긴다 — 실제로 일어난 일이다."""
    rows = dl.build_rows('Sim4-1', CANDS, [{'code': 'A', 'reason': 'x'}],
                         [{'code': 'A', 'action': 'BUY'}], runner='actions')
    a = [r for r in rows if r['code'] == 'A']
    assert len(a) == 1 and a[0]['decision'] == 'entry'


def test_매도는_결정으로_세지_않는다():
    """이 스냅샷이 재는 것은 **진입 판단**이다. 청산은 보유분에서 나오므로
    후보 목록과 축이 다르고, 섞으면 같은 code가 두 축에서 비교된다."""
    r = _rows(funnel=[], orders=[{'code': 'A', 'action': 'SELL'}])
    assert r['A']['decision'] == 'seen'


def test_모든_행이_같은_사이클과_runner를_받는다():
    rows = dl.build_rows('Sim4-1', CANDS, [], [], runner='phone', cycle_id=42)
    assert {r['cycle_id'] for r in rows} == {42}
    assert {r['runner'] for r in rows} == {'phone'}


def test_후보가_없으면_행도_없다():
    assert dl.build_rows('Sim4-1', [], [], [], runner='actions') == []


# ── runner ──────────────────────────────────────────────────────

def test_runner는_환경변수로_정해지고_기본은_actions(monkeypatch):
    monkeypatch.delenv('STOCKBOT_RUNNER', raising=False)
    assert dl.runner_name() == 'actions'
    monkeypatch.setenv('STOCKBOT_RUNNER', 'phone')
    assert dl.runner_name() == 'phone'


def test_빈_문자열도_actions로_떨어진다(monkeypatch):
    """폰에서 `export STOCKBOT_RUNNER=`로 비워두면 빈 값이 온다. 그대로 쓰면
    runner 열이 비어 비교가 안 된다."""
    monkeypatch.setenv('STOCKBOT_RUNNER', '  ')
    assert dl.runner_name() == 'actions'


# ── 파일 이름이 소유권이다 ──────────────────────────────────────

def test_파일이_runner별로_갈린다():
    """심은 두 워크플로에 나뉘어 돈다. 파일이 하나면 뒤에 끝난 쪽이 앞의 것을
    db-data에서 되돌린다 — 워크플로가 초록인 채로 일어나는 고장이다."""
    a = dl.log_path('20260909', runner='actions-trading', hour_='11')
    b = dl.log_path('20260909', runner='actions-scraper', hour_='11')
    c = dl.log_path('20260909', runner='phone', hour_='11')
    assert len({a, b, c}) == 3
    assert a.endswith('decisions_20260909_11_actions-trading.csv')


def test_시간별로_갈려_한_푸시가_하루치가_되지_않는다():
    """2분 격자가 매 사이클 이 파일을 통째로 db-data에 민다. 일별이면 마감
    무렵 한 푸시가 하루치 전체(~3.6MB 추정)가 되고, 배포 스텝이 3분 잡 예산에
    잘리면 그 사이클의 심 상태가 통째로 안 올라간다."""
    h10 = dl.log_path('20260909', runner='phone', hour_='10')
    h11 = dl.log_path('20260909', runner='phone', hour_='11')
    assert h10 != h11


def test_읽는_쪽은_글롭으로_찾는다(tmp_path):
    """리터럴 파일명이 든 목록은 분할 규칙이 바뀌는 순간 조용히 죽는다."""
    d = str(tmp_path)
    for h in ('09', '10', '11'):
        open(dl.log_path('20260909', data_dir=d, runner='phone', hour_=h), 'w').close()
    open(dl.log_path('20260909', data_dir=d, runner='actions-trading', hour_='09'), 'w').close()
    got = dl.files_for('20260909', data_dir=d, runner='phone')
    assert len(got) == 3, got
    assert all('phone' in g for g in got)


# ── 파일 ────────────────────────────────────────────────────────

def test_헤더는_한_번만_쓴다(tmp_path):
    p = str(tmp_path / 'decisions.csv')
    rows = dl.build_rows('Sim4-1', CANDS, [], [], runner='actions')
    assert dl.append(rows, path=p) == 3
    assert dl.append(rows, path=p) == 3
    with open(p, encoding='utf-8') as f:
        body = f.read()
    assert body.count('cycle_id,ts,runner') == 1


def test_기록_실패는_심을_죽이지_않는다(tmp_path):
    """진단이 매매를 죽이면 그건 진단이 아니다."""
    said = []
    n = dl.append([{'code': 'A'}], path=str(tmp_path / 'no' / 'x' / '\0bad'),
                  log=said.append)
    assert n == 0
    assert said, '조용히 삼켰다 — 실패가 안 보이면 파일 0개를 못 찾는다'


def test_input_hash_changes_when_history_window_changes():
    """이력이 청산 임계값을 정하는데 해시가 그걸 안 보면, 폰/그림자 비교가
    '같은 입력, 다른 결정'(또는 그 반대)을 거짓으로 보고한다 — 그 해시가 유일한 파리티 증거다."""
    a = {'price': 100, 'hist_fp': 'aaaa'}
    b = {'price': 100, 'hist_fp': 'bbbb'}
    assert dl.input_hash(a) != dl.input_hash(b)


def test_input_hash_unchanged_when_history_absent():
    """hist_fp가 없는 stock은 옛 공식 그대로의 해시를 낸다 — 이미 쌓인 행과 비교가 깨지지 않는다.
    기대값은 현행 INPUT_FIELDS 규칙을 손으로 재현해 고정한다(구현을 되부르지 않는다)."""
    import hashlib
    stock = {'price': 100, 'amount': 5}
    raw = "price=100|amount=5".encode('utf-8')
    assert dl.input_hash(stock) == hashlib.sha256(raw).hexdigest()[:12]


def test_hist_fp_is_the_only_field_added():
    """INPUT_FIELDS는 짧은 명시 목록이어야 한다 — 무관한 필드 하나가 모든 불일치를 면제시킨다."""
    assert dl.INPUT_FIELDS[-1] == 'hist_fp'
    assert len(dl.INPUT_FIELDS) == 15


# ── detail: 차단 **실값**을 남긴다 ──────────────────────────────────
#
# 2026-12-07 심3 진단에서 막혔다. 최근 5일 차단 사유 1위가 `amount`
# 10,501/17,160(61%)인데, 그게 "유동성 문턱이 조건으로 걸렀다"인지 "유니버스에
# amount가 안 채워져 0으로 전량 탈락"인지 **로그만으로는 알 수 없었다.**
# `_fn(funnel, code, 'amount', amount=amount)`가 값을 넘기는데 `build_rows`가
# `reason`만 담고 kwargs를 버렸기 때문이다. 같은 `amount` 함정이 심5를 배포
# 이래 0건으로 만든 전례가 있어(sim-field-plumbing-audit) 두 갈래를 가르는 것이
# 곧 진단이다.

def test_차단_실값이_남는다():
    funnel = [{'code': '005930', 'reason': 'amount', 'amount': 4_900_000_000.0}]
    rows = dl.build_rows('Sim3', [{'code': '005930', 'price': 70000}],
                         funnel, [], runner='actions-trading')
    row = next(r for r in rows if r['code'] == '005930')
    assert row['reason'] == 'amount'
    assert 'amount=4900000000' in row['detail'].replace('.0', ''), (
        f"차단 실값이 버려졌다: {row.get('detail')!r} — '문턱이 걸렀다'와 "
        "'값이 0으로 안 채워졌다'를 구분할 수 없다")


def test_detail은_code와_reason을_중복하지_않는다():
    """같은 값을 두 번 실으면 하루 3.6MB 파일이 그만큼 커진다."""
    funnel = [{'code': '005930', 'reason': 'amount', 'amount': 1}]
    rows = dl.build_rows('Sim3', [], funnel, [], runner='r')
    d = rows[0]['detail']
    assert 'code' not in d and 'reason' not in d, d


def test_추가값이_없으면_detail은_빈_칸이다():
    """대부분의 심은 kwargs를 안 넘긴다 — 거기까지 글자를 늘리지 않는다."""
    rows = dl.build_rows('Sim5', [], [{'code': '005930', 'reason': 'regime_gate'}],
                         [], runner='r')
    assert rows[0]['detail'] == ''


def test_entry와_seen에도_detail_칸이_있다():
    """컬럼이 행 종류마다 다르면 CSV가 깨진다."""
    rows = dl.build_rows('Sim5', [{'code': '000660', 'price': 1}], [],
                         [{'action': 'BUY', 'code': '005930'}], runner='r')
    assert {r['decision'] for r in rows} == {'entry', 'seen'}
    for r in rows:
        assert 'detail' in r, r


def test_옛_헤더_파일에_덧붙여도_읽기가_깨지지_않는다():
    """전환 창 — db-data에서 복원한 같은 시간대 파일은 옛 헤더(detail 없음)다.

    그 파일에 새 행을 덧붙이면 헤더보다 열이 하나 많아진다. `DictReader`는
    남는 값을 `None` 키로 모으므로 **기존 8열은 그대로 읽힌다** — 새 값만
    못 읽는다. 데이터가 깨지거나 읽기가 터지면 안 된다.
    """
    import csv
    import tempfile

    old = [c for c in dl.COLUMNS if c != 'detail']
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, 'decisions_20261207_15_actions-eod.csv')
        with open(p, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=old)
            w.writeheader()
            w.writerow({c: 'x' for c in old})

        rows = dl.build_rows('Sim3', [], [{'code': '005930', 'reason': 'amount',
                                           'amount': 1}], [], runner='r')
        assert dl.append(rows, path=p, log=lambda *_: None) == 1

        with open(p, newline='', encoding='utf-8') as f:
            got = list(csv.DictReader(f))
    assert len(got) == 2
    assert got[0]['reason'] == 'x'
    assert got[1]['reason'] == 'amount', got[1]
