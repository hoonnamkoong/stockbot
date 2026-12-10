# -*- coding: utf-8 -*-
"""폐지 목록 갱신·알림 — **낡은 것을 조용히 쓰지 않고, 짧은 것으로 덮지 않는다.**

이 산출물은 일봉 패널의 생존편향을 고치는 모집단이다. 그래서 지키는 것이 넷이다.

① **한 번도 안 받은 상태를 "유효"로 보지 않는다.** generated가 없으면 알린다 —
   없는 것이 "아직 안 낡았다"로 보이면 생존편향이 영구히 남는다.
② **짧은 목록으로 덮지 않는다.** KIND 포맷이 바뀌어 0행이 파싱되면 "고쳤다"는
   기록만 남고 실제로는 안 고친 상태가 된다. 조용히 틀린 쪽이 더 오래 산다.
③ **조회 실패가 기존 파일을 지우지 않는다.**
④ **복원 목록과 배포 목록이 갈리지 않는다.** 한쪽만 있으면 `generated`가 매 런
   초기화돼 알림이 매일 나간다(이 레포에 같은 모양의 사고 이력이 있다).
"""
import io
import os
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'scripts')))

from src.data import delisted
import refresh_delisted as rd

# KIND 실제 구조(열 10개, 확장자만 .xls이고 내용은 HTML)를 줄인 것.
SAMPLE = """<html><body><table>
<tr><th>회사명</th><th>시장구분</th><th>종목코드</th><th>업종</th><th>주요제품</th>
    <th>상장일</th><th>결산월</th><th>대표자명</th><th>홈페이지</th><th>지역</th></tr>
<tr><td>가가</td><td>유가</td><td>001880</td><td>건설</td><td>토목</td>
    <td>1977-12-22</td><td>12월</td><td>홍</td><td></td><td>인천</td></tr>
<tr><td>나나</td><td>코스닥</td><td>076170</td><td>영화</td><td>배급</td>
    <td>2004-01-16</td><td>12월</td><td>김</td><td></td><td>강원</td></tr>
<tr><td>다다</td><td>코넥스</td><td>123456</td><td>기타</td><td>기타</td>
    <td>2015-05-01</td><td>12월</td><td>이</td><td></td><td>서울</td></tr>
<tr><td>머리글아님</td><td>유가</td><td>ABCDEF</td><td></td><td></td>
    <td>2000-01-01</td><td></td><td></td><td></td><td></td></tr>
</table></body></html>"""


def test_parse_maps_market_and_skips_non_numeric_codes():
    rows = delisted.parse(SAMPLE)
    assert [r['code'] for r in rows] == ['001880', '076170', '123456']
    assert [r['market'] for r in rows] == ['KOSPI', 'KOSDAQ', 'KONEX']
    assert rows[0]['listed'] == '1977-12-22'


def test_save_and_load_roundtrip_keeps_generated(tmp_path):
    p = str(tmp_path / 'd.csv')
    delisted.save(delisted.parse(SAMPLE), p, '2026-12-09')
    gen, rows = delisted.load(p)
    assert gen == '2026-12-09'
    assert len(rows) == 3


def test_age_days_and_missing_generated():
    assert delisted.age_days('2026-12-01', date(2026, 12, 9)) == 8
    assert delisted.age_days(None, date(2026, 12, 9)) is None
    assert delisted.age_days('nonsense', date(2026, 12, 9)) is None


def _run_check(path, monkeypatch):
    sent = {}

    def fake(generated, age, count, now, log=print):
        sent.update(generated=generated, age=age, count=count)
        return True

    monkeypatch.setattr(rd.alerts, 'notify_delisted_stale', fake)
    rd.check(path, log=lambda *a: None)
    return sent


# ① 한 번도 안 받은 상태를 "유효"로 보지 않는다
def test_check_alerts_when_file_absent(tmp_path, monkeypatch):
    sent = _run_check(str(tmp_path / 'missing.csv'), monkeypatch)
    assert sent and sent['generated'] is None and sent['count'] == 0


def test_check_silent_while_fresh(tmp_path, monkeypatch):
    p = str(tmp_path / 'd.csv')
    today = rd.clock.now().date()
    delisted.save(delisted.parse(SAMPLE), p, today.isoformat())
    assert _run_check(p, monkeypatch) == {}


def test_check_alerts_past_threshold(tmp_path, monkeypatch):
    p = str(tmp_path / 'd.csv')
    old = date.fromordinal(rd.clock.now().date().toordinal() - delisted.STALE_DAYS)
    delisted.save(delisted.parse(SAMPLE), p, old.isoformat())
    sent = _run_check(p, monkeypatch)
    assert sent and sent['age'] >= delisted.STALE_DAYS


# ② 짧은 목록으로 덮지 않는다  ③ 조회 실패가 기존 파일을 지우지 않는다
def test_refresh_refuses_short_list_and_keeps_old_file(tmp_path, monkeypatch):
    p = str(tmp_path / 'd.csv')
    delisted.save(delisted.parse(SAMPLE), p, '2020-01-01')
    monkeypatch.setattr(delisted, 'fetch', lambda **k: SAMPLE)   # 3행 < MIN_ROWS
    assert rd.refresh(p, log=lambda *a: None) == 1
    assert delisted.load(p)[0] == '2020-01-01'                   # 안 덮였다


def test_refresh_keeps_old_file_when_fetch_fails(tmp_path, monkeypatch):
    p = str(tmp_path / 'd.csv')
    delisted.save(delisted.parse(SAMPLE), p, '2020-01-01')
    monkeypatch.setattr(delisted, 'fetch', lambda **k: None)
    assert rd.refresh(p, log=lambda *a: None) == 1
    assert delisted.load(p)[0] == '2020-01-01'


# ④ 복원 목록과 배포 목록이 갈리지 않는다
def test_workflow_restores_and_deploys_the_same_file():
    wf = io.open('.github/workflows/daily_bars.yml', encoding='utf-8').read()
    restore = [l for l in wf.splitlines()
               if 'git checkout origin/db-data' in l and 'delisted_kind.csv' in l]
    deploy = [l for l in wf.splitlines()
              if 'cp data/delisted_kind.csv' in l]
    assert restore, '복원 줄이 없다 — generated가 매 런 초기화된다'
    assert deploy, '배포 줄이 없다 — 갱신이 다음 런에 사라진다'
    # 신선도 점검은 실패한 런에서도 나가야 한다
    assert 'refresh_delisted.py --check' in wf
