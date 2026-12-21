# -*- coding: utf-8 -*-
"""로컬 전용 유니버스 갱신 스크립트.

나스닥이 GitHub Actions(Azure) 출발을 막아 runner에서는 스크리너에 닿을 수 없다
(2026-12-18 확정). 유니버스는 분기 1회 사람이 로컬에서 갱신한다.

**가장 중요한 계약: 조회에 실패하면 기존 파일을 건드리지 않는다.** 멀쩡한 폴백 원본을
날리면 `resolve_universe`가 폴백할 것을 잃고 워치리스트가 통째로 비는 사고가 된다.
"""
import json
from unittest import mock

from scripts import refresh_us_universe as r


def test_조회에_실패하면_기존_파일을_건드리지_않는다(tmp_path):
    """멀쩡한 폴백 원본을 날리면 워치리스트가 통째로 비는 사고가 된다."""
    p = tmp_path / 'us_universe.json'
    p.write_text(json.dumps([{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]),
                 encoding='utf-8')
    before = p.read_text(encoding='utf-8')
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('ReadTimeout')):
        rc = r.main(['--path', str(p)])
    assert rc == 1
    assert p.read_text(encoding='utf-8') == before, '실패인데 원본이 바뀌었다'


def test_빈_유니버스도_실패로_본다(tmp_path):
    """빈 유니버스를 쓰면 워치리스트 0종목이 정상처럼 보인다."""
    p = tmp_path / 'us_universe.json'
    p.write_text(json.dumps([{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]),
                 encoding='utf-8')
    before = p.read_text(encoding='utf-8')
    with mock.patch.object(r, 'fetch_us_universe', return_value=[]), \
         mock.patch.object(r, 'filter_universe', return_value=[]):
        rc = r.main(['--path', str(p)])
    assert rc == 1
    assert p.read_text(encoding='utf-8') == before, '빈 결과로 원본을 덮었다'


def test_성공하면_새_유니버스를_쓰고_차이를_보고한다(tmp_path, capsys):
    p = tmp_path / 'us_universe.json'
    p.write_text(json.dumps([{'symbol': 'OLD', 'name': 'Old', 'market_cap': 1.0}]),
                 encoding='utf-8')
    fresh = [{'symbol': 'NEW', 'name': 'New', 'market_cap': 2.0}]
    with mock.patch.object(r, 'fetch_us_universe', return_value=fresh), \
         mock.patch.object(r, 'filter_universe', side_effect=lambda x: x):
        rc = r.main(['--path', str(p)])
    assert rc == 0
    assert json.loads(p.read_text(encoding='utf-8')) == fresh
    out = capsys.readouterr().out
    assert 'NEW' in out and 'OLD' in out, '무엇이 바뀌는지 보여야 올릴지 판단한다'


def test_기존_파일이_없어도_터지지_않는다(tmp_path, capsys):
    p = tmp_path / 'us_universe.json'
    fresh = [{'symbol': 'NEW', 'name': 'New', 'market_cap': 2.0}]
    with mock.patch.object(r, 'fetch_us_universe', return_value=fresh), \
         mock.patch.object(r, 'filter_universe', side_effect=lambda x: x):
        rc = r.main(['--path', str(p)])
    assert rc == 0
    assert '비교 대상 없음' in capsys.readouterr().out


def test_성공_출력이_db_data_반영_절차를_알려준다(tmp_path, capsys):
    """이 파일은 main에 추적되지 않고 db-data에만 있다(2026-12-18 확인).

    올리지 않으면 런너는 영원히 옛 유니버스를 쓰고 분기 갱신이 통째로 no-op가 된다.
    "런 사이 창에서 직접 할 것"만으로는 무엇을 어떻게 하라는 건지 알 수 없다.
    """
    p = tmp_path / 'us_universe.json'
    fresh = [{'symbol': 'NEW', 'name': 'New', 'market_cap': 2.0}]
    with mock.patch.object(r, 'fetch_us_universe', return_value=fresh), \
         mock.patch.object(r, 'filter_universe', side_effect=lambda x: x):
        r.main(['--path', str(p)])
    out = capsys.readouterr().out
    assert 'db-data' in out and 'git' in out, 'db-data에 올리는 방법이 없다'
    assert 'main' in out, 'main에 커밋하면 안 된다는 경고가 없다'
