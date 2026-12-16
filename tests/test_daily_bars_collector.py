"""비선택 일봉 패널 수집기 — 가드가 **정상 경로를 막지 않으면서** 조용한 오염을 막는다.

이 산출물의 목적은 하나다: 횡단면 벤치마크로 쓸 수 있는 **비선택** 모집단.
그래서 지키는 것이 셋이다.

① **모집단이 줄면 쓰지 않는다.** 줄어든 패널은 다른 날과 횡단면 비교가 안 되므로
   쓰고 넘어가는 것이 안 쓰는 것보다 나쁘다(프리마켓에서 같은 규칙을 썼다).
② **덮어쓰기다.** `ohlcv_top100`은 가격을 선착순으로 확정해(PR #126) 잠정 바가
   하룻밤 남은 이력이 있다. 여기서는 늦게 온 값이 이기고, 그래야 cron 드롭·
   장중 부분 봉이 다음 런에 정정된다.
③ **확정 전 당일 봉을 쓰지 않는다.** 2026-12-08 11:36 실측에서 야후가 삼성전자
   당일 종가 185,000 · 거래량 485만(정규장 전량의 약 1/3)을 줬다.
"""
import csv
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'scripts')))

import collect_daily_bars as cdb

KST = timezone(timedelta(hours=9))


def _read(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def _row(date, code, close, *, market='KOSPI', high=None, low=None, volume=None):
    return {'date': date, 'code': code, 'market': market, 'open': 100.0,
            'close': float(close), 'high': high, 'low': low, 'volume': volume}


# ── ② 덮어쓰기와 누적

def test_같은_날_같은_종목은_늦게_온_값이_이긴다(tmp_path):
    d = str(tmp_path)
    cdb.merge_write(d, [_row('20261204', '005930', 188800)])
    cdb.merge_write(d, [_row('20261204', '005930', 190900)])
    rows = _read(os.path.join(d, 'daily_bars_2026-12.csv'))
    assert len(rows) == 1
    assert rows[0]['close'] == '190900', '선착순이면 이 테스트가 빨강이다'


def test_병합은_기존_행을_지우지_않는다(tmp_path):
    """실패는 일시적이다 — 같은 창을 세 번 돌리니 매번 3종목이 404였는데 매번
    다른 종목이었다. 둘째 런이 첫 런을 지우면 커버리지가 영원히 안 찬다."""
    d = str(tmp_path)
    cdb.merge_write(d, [_row('20261204', '005930', 100),
                        _row('20261204', '000660', 200)])
    cdb.merge_write(d, [_row('20261204', '088390', 300)])
    rows = _read(os.path.join(d, 'daily_bars_2026-12.csv'))
    assert {r['code'] for r in rows} == {'005930', '000660', '088390'}


def test_월별로_갈라_쓴다(tmp_path):
    d = str(tmp_path)
    cdb.merge_write(d, [_row('20261130', '005930', 100),
                        _row('20261201', '005930', 110)])
    assert os.path.exists(os.path.join(d, 'daily_bars_2026-11.csv'))
    assert os.path.exists(os.path.join(d, 'daily_bars_2026-12.csv'))
    assert len(_read(os.path.join(d, 'daily_bars_2026-11.csv'))) == 1


def test_결손은_빈_칸이고_0이_아니다(tmp_path):
    """0으로 채우면 '측정 불가'와 '값이 0'이 같은 값이 된다."""
    d = str(tmp_path)
    cdb.merge_write(d, [_row('20261204', '005930', 100,
                             high=None, low=None, volume=None)])
    r = _read(os.path.join(d, 'daily_bars_2026-12.csv'))[0]
    assert r['high'] == '' and r['low'] == '' and r['volume'] == ''
    assert r['open'] == '100' and r['close'] == '100'


def test_산출물은_date_code로_유일하다(tmp_path):
    d = str(tmp_path)
    cdb.merge_write(d, [_row('20261204', '005930', 1), _row('20261204', '005930', 2),
                        _row('20261207', '005930', 3)])
    rows = _read(os.path.join(d, 'daily_bars_2026-12.csv'))
    keys = [(r['date'], r['code']) for r in rows]
    assert len(keys) == len(set(keys)) == 2


# ── ③ 확정 전 당일 봉

def test_확정_전에는_당일_봉을_버린다():
    rows = [_row('20261207', 'A', 1), _row('20261208', 'A', 2)]
    keep, dropped = cdb.drop_unsettled(rows, datetime(2026, 12, 8, 11, 36, tzinfo=KST))
    assert dropped == 1
    assert [r['date'] for r in keep] == ['20261207']


def test_확정_뒤에는_당일_봉을_남긴다():
    rows = [_row('20261207', 'A', 1), _row('20261208', 'A', 2)]
    keep, dropped = cdb.drop_unsettled(rows, datetime(2026, 12, 8, 16, 10, tzinfo=KST))
    assert dropped == 0 and len(keep) == 2


def test_확정_시각은_정규장_마감_뒤다():
    """15:30 종료 동시호가가 반영될 여유가 있어야 한다. 15:30 이하로 내리면
    장 마감 직전 값이 그날 종가로 박제된다."""
    assert cdb.SETTLE_HHMM > 1530


# ── ① 모집단 가드

# 시장당 모집단 크기. 두 시장 합이 MIN_POPULATION을 넘어야 "정상 경로"다.
# 리터럴로 두면 하한을 올릴 때 이 테스트만 조용히 깨진다 — 실제로 깨졌다.
_ENOUGH = cdb.MIN_POPULATION // 2 + 50


def _patch(monkeypatch, *, n_kospi, n_kosdaq, fail=0, bar_date='20261204'):
    def stock_list(kind, market, limit, **kw):
        n = n_kospi if market == 'KOSPI' else n_kosdaq
        pre = 'A' if market == 'KOSPI' else 'B'
        return [{'code': f'{pre}{i:05d}', 'name': f'{pre}{i}'} for i in range(n)]
    monkeypatch.setattr(cdb.naver_api, 'stock_list', stock_list)

    state = {'n': 0}

    def bars(code, market, since, until, **kw):
        state['n'] += 1
        if state['n'] <= fail:
            return None
        if bar_date is None:
            return []                      # 창에 거래일이 없다 — 실패가 아니다
        return [{'date': bar_date, 'open': 100.0, 'close': 110.0,
                 'high': 120.0, 'low': 90.0, 'volume': 1000}]
    monkeypatch.setattr(cdb.yahoo_daily, 'daily_bars', bars)
    return state


def test_모집단이_설계치보다_작으면_쓰지_않고_실패한다(tmp_path, monkeypatch):
    called = _patch(monkeypatch, n_kospi=100, n_kosdaq=100)
    rc = cdb.main(['--data-dir', str(tmp_path), '--since', '20261204',
                   '--until', '20261205'])
    assert rc == 1
    assert called['n'] == 0, '모집단 미달이면 수집도 하지 않는다'
    assert not list(tmp_path.glob('daily_bars_*.csv'))


def test_충분한_모집단은_통과한다(tmp_path, monkeypatch):
    """가드가 정상 경로를 막지 않는 것까지 본다 — 없으면 '항상 실패하는 가드'도
    통과한다."""
    _patch(monkeypatch, n_kospi=_ENOUGH, n_kosdaq=_ENOUGH)
    rc = cdb.main(['--data-dir', str(tmp_path), '--since', '20261204',
                   '--until', '20261205', '--workers', '2'])
    assert rc == 0
    rows = _read(str(tmp_path / 'daily_bars_2026-12.csv'))
    # ETF_CODES(매매 대상 인버스)가 목록 뒤에 더해진다
    assert len(rows) == _ENOUGH * 2 + len(cdb.ETF_CODES)


def test_성공률이_낮으면_쓰지_않는다(tmp_path, monkeypatch):
    """결손이 많은 날의 횡단면은 기울어 벤치마크가 못 된다. 그런 날을 써 두면
    그 날만 초과수익이 이상하게 나오고, 원인이 전략으로 보인다."""
    _patch(monkeypatch, n_kospi=_ENOUGH, n_kosdaq=_ENOUGH, fail=1000)
    rc = cdb.main(['--data-dir', str(tmp_path), '--since', '20261204',
                   '--until', '20261205', '--workers', '2'])
    assert rc == 1
    assert not list(tmp_path.glob('daily_bars_*.csv'))


def test_확정_전_당일만_있는_창은_실패가_아니다(tmp_path, monkeypatch):
    """2026-12-16 12:35 실측(런 49711310281): `--since 20261216`으로 장중에 돌린
    백필이 당일 봉 2,562행을 설계대로 전부 버린 뒤 '쓸 행이 없다'로 exit 1을 냈다.
    가드가 제 일을 한 결과가 🚨 알림이 됐다 — 같은 출력에서 '다음 런이 채운다'고
    말해 놓고서다. 그날의 봉은 16:10 정기 런이 멱등하게 채운다."""
    _patch(monkeypatch, n_kospi=_ENOUGH, n_kosdaq=_ENOUGH, bar_date='20261216')
    monkeypatch.setattr(cdb.clock, 'now',
                        lambda: datetime(2026, 12, 16, 12, 35, tzinfo=KST))
    rc = cdb.main(['--data-dir', str(tmp_path), '--since', '20261216',
                   '--until', '20261216', '--workers', '2'])
    assert rc == 0
    assert not list(tmp_path.glob('daily_bars_*.csv')), '잠정 봉은 쓰지 않는다'


def test_버린_것_없이_0행이면_실패다(tmp_path, monkeypatch):
    """위 완화가 '0행이면 무조건 성공'이 되면 안 된다. 버린 것이 없는데 0행이면
    원천이 조용히 빈 응답을 준 것이고, 그건 고장이다 — 이 테스트가 없으면
    '항상 성공하는 가드'도 위 테스트를 통과한다."""
    _patch(monkeypatch, n_kospi=_ENOUGH, n_kosdaq=_ENOUGH, bar_date=None)
    rc = cdb.main(['--data-dir', str(tmp_path), '--since', '20261204',
                   '--until', '20261205', '--workers', '2'])
    assert rc == 1
    assert not list(tmp_path.glob('daily_bars_*.csv'))


def test_배포는_올릴_것_없음을_실패로_세지_않는다():
    """`not rows`를 0으로 바꾼 뒤 생긴 2차 효과를 막는다.

    `커밋 (db-data)` 스텝에는 `if:`가 없어서, 수집이 실패→성공으로 바뀌면 전에
    스킵되던 그 스텝이 **실제로 돈다**. 확정 전 당일뿐인 창은 아무 행도 쓰지
    않으므로, 복원까지 빈손이면 `data/daily_bars_*.csv`가 하나도 없다.

    그 상태(`found=0`)는 이제 **"수집이 쓴 행이 없다"와 정확히 같은 말**이다 —
    행을 썼다면 파일이 반드시 있고, 다른 0행 경우는 여전히 1을 내 이 스텝이
    스킵되기 때문이다. 올릴 것이 없는 것이지 고장이 아니다.
    """
    wf = open('.github/workflows/daily_bars.yml', encoding='utf-8').read()
    hit = [ln for ln in wf.splitlines() if '올릴 파일이 없다' in ln]
    assert len(hit) == 1, '배포 스텝의 빈손 분기를 못 찾았다'
    assert 'exit 0' in hit[0], (
        '빈손을 exit 1로 세면 확정 전 당일뿐인 런이 🚨를 쏜다')


def test_모집단은_선별하지_않는다():
    """비선택이 이 산출물의 전부다. 거래대금·시총 상위 N으로 자르면 지금 고치려는
    문제(KOSPI top100 한정)를 그대로 재생산한다."""
    src = open(cdb.__file__, encoding='utf-8').read()
    body = src.split('def population', 1)[1].split('\ndef ', 1)[0]
    assert "'KOSPI'" in body and "'KOSDAQ'" in body
    assert '3000' in body, 'limit을 작게 주면 상위 N 선별이 된다'
    for bad in ('quantTop', '[:100]', '[:30]', 'nlargest'):
        assert bad not in body, f'모집단을 자르는 코드가 있다: {bad}'


# ── 1단계는 수집 전용

def test_심은_이_산출물을_읽지_않는다():
    """전략 입력 교체는 사람 판정 범위다. 1단계에 섞으면 어느 변경이 효과를
    냈는지 가릴 수 없다."""
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    hits = []
    for base in ('src/strategy', 'src/trade', 'src/pipeline'):
        for dirpath, _, names in os.walk(os.path.join(root, base)):
            for n in names:
                if not n.endswith('.py'):
                    continue
                p = os.path.join(dirpath, n)
                txt = open(p, encoding='utf-8').read()
                if 'daily_bars' in txt or 'yahoo_daily' in txt:
                    hits.append(os.path.relpath(p, root))
    assert not hits, f'1단계인데 심·돈 경로가 읽는다: {hits}'


def test_심이_선언한_ETF는_수집_목록에_있다():
    """손으로 고른 목록은 빠진다(레슨: 손목록은 네 번 빠졌다). 그래서 목록을
    넓히는 대신 **규칙을 넓힌다** — 심 코드의 모듈 레벨 상수에서 6자리 코드를
    AST로 되유도해, 하나라도 ETF_CODES에 없으면 여기서 깨진다.

    AST를 쓰는 이유: 주석·docstring의 코드를 세면 거짓 양성이 난다. 할당문의
    값만 본다. 범위를 세 심으로 좁히는 이유: ETF를 선언하는 심이 그 셋이고,
    전체를 훑으면 개별 종목 코드까지 걸려 이 가드가 무의미해진다."""
    import ast
    import re

    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    targets = [
        'src/strategy/simulators/sim6_bear_hedge.py',
        'src/strategy/simulators/sim15_adm.py',
        'src/strategy/simulators/sim16_adm_leveraged.py',
    ]
    six = re.compile(r'^\d{6}$')
    declared = {}
    files = []
    for rel in targets:
        p = os.path.join(root, rel)
        if not os.path.exists(p):
            continue
        files.append(rel)
        tree = ast.parse(open(p, encoding='utf-8').read())
        for node in tree.body:                      # 모듈 레벨만
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                        and six.match(sub.value):
                    declared.setdefault(sub.value, []).append(rel)

    # 0건 구멍을 막는다 — 경로가 바뀌어 아무것도 안 읽히면 이 테스트가 조용히 통과한다
    assert len(files) == len(targets), f'심 파일을 못 찾았다: {set(targets) - set(files)}'
    assert len(declared) >= 9, f'선언 코드가 너무 적다(되유도 실패?): {declared}'

    missing = {c: v for c, v in declared.items() if c not in cdb.ETF_CODES}
    assert not missing, f'심이 선언했는데 수집하지 않는 ETF: {missing}'
