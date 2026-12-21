# -*- coding: utf-8 -*-
"""보유 이력 공급 실패 알림은 **사유**를 들고 간다.

2026-12-03, 326030 한 종목의 일봉 공급이 실패해 적응형 청산이 한 사이클 퇴화했다
(런 47002682727, 09:22 KST). 알림은 "KIS가 이력을 주지 않아"라고만 말했고, 실제
사유는 같은 런의 다른 줄에 있었다 — `[KIS 거부] FHKST03010100 HTTP 500`.

그 줄에는 종목코드도 '공급'도 '실패'도 없다. 그래서 진단하던 사람(나)이 틀린
표현으로 두 번 찾고 "사유를 버린다"고 잘못 결론 내렸다. 사유는 버려진 적이 없고
**알림에 실려 있지 않았을 뿐**이다. 알림이 사유를 들고 가면 그 길을 다시 걷지 않는다.

같은 날 확인한 사실 둘(둘 다 고칠 것이 없다):
- 재시도는 `KISDataProvider._get`에 이미 있다. 단 **연결 계열에만** 하고
  HTTP 500·rt_cd!=0에는 일부러 안 한다("서버가 대답한 것이고, 그걸 다시 던지면
  유량제한만 키운다"). 326030은 HTTP 500이라 재시도 대상이 아니었다.
- HTTP 4xx 1건은 **모든 런**에 있다 — 2026-11에 죽은 종목분석 엔드포인트고 별건이다.
  그래서 이 요약은 일봉 TR만 걸러야 한다.
"""
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.trade.kis_data_provider import KISDataProvider
import src.trade.holding_history as hh


def _fresh():
    """거부 집계와 공급 집계는 클래스·모듈 레벨이라 테스트가 샌다."""
    KISDataProvider.reject_counts.clear()
    hh._supply_fetched = 0
    hh._supply_failed.clear()
    hh._finalized = False


def _capture(codes=('326030',)):
    sent = []
    with mock.patch('src.alerts.send_alert_once', lambda **kw: sent.append(kw)):
        hh._alert_supply_failed(list(codes), lambda *a, **k: None)
    assert len(sent) == 1, sent
    return sent[0]['text']


def test_사유가_알림_본문에_들어간다():
    _fresh()
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'HTTP 500')] += 1
    text = _capture()
    assert 'HTTP 500' in text, '사유가 빠지면 사람이 런 로그를 뒤져야 한다'
    assert '326030' in text


def test_다른_TR의_거부는_섞지_않는다():
    """`FHKST66430300 HTTP 404`는 모든 런에 있는 별건이다. 섞으면 매번 그게
    원인처럼 보여서, 사유를 적는 것이 오히려 오진을 만든다."""
    _fresh()
    KISDataProvider.reject_counts[('FHKST66430300', 'HTTP 404')] += 7
    text = _capture()
    assert 'HTTP 404' not in text
    assert '기록 없음' in text, '일봉 TR 기록이 없으면 "기록 없음"이어야 한다'


def test_기록이_없으면_없다고_말한다():
    """'사유 없음'과 '기록 없음'은 다르다. 연결 차단기가 걸리면 `_get`이
    네트워크에 나가지 않고 거부를 남기지 않는다 — 그때 '문제 없음'으로 읽히면
    '측정 불가'를 0으로 채우는 것과 같은 잘못이 된다."""
    _fresh()
    text = _capture()
    assert '기록 없음' in text
    assert '차단기' in text, '왜 기록이 없을 수 있는지도 같이 말해야 쓸모가 있다'


def test_여러_거부가_있으면_모두_싣는다():
    _fresh()
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'HTTP 500')] += 3
    KISDataProvider.reject_counts[(KISDataProvider.TR_DAILY_HISTORY, 'EGW00201')] += 2
    text = _capture()
    assert 'HTTP 500x3' in text and 'EGW00201x2' in text, text


def test_TR_상수가_한_곳에만_있다():
    """일봉 TR 문자열을 공급자와 이 요약이 각자 적으면, 한쪽이 바뀔 때 다른 쪽은
    조용히 0건을 센다. 그래서 상수 하나를 공유한다."""
    import io
    root = os.path.join(os.path.dirname(__file__), '..')
    with io.open(os.path.join(root, 'src', 'trade', 'holding_history.py'),
                 encoding='utf-8') as f:
        hh_src = f.read()
    # 주석·독스트링에는 적혀 있어도 되지만 **코드가** 리터럴을 쓰면 안 된다.
    code = '\n'.join(ln for ln in hh_src.split('\n')
                     if not ln.strip().startswith('#'))
    assert 'TR_DAILY_HISTORY' in code, '상수를 안 쓰고 있다'
    assert KISDataProvider.TR_DAILY_HISTORY == 'FHKST03010100'


def test_알림_자체가_터져도_매매를_막지_않는다():
    """알림 경로의 실패를 매매 경로로 올리면 알리려던 문제보다 나빠진다."""
    _fresh()
    def boom(**kw):
        raise RuntimeError('텔레그램 죽음')
    logged = []
    with mock.patch('src.alerts.send_alert_once', boom):
        hh._alert_supply_failed(['326030'], lambda m: logged.append(m))
    assert any('알림 자체가 실패' in m for m in logged), logged


def test_한_런에서_한_번만_판정한다():
    """사이클당 심 17개가 각자 공급을 부르지만 판정은 런당 한 번이다.

    심마다 보내면 텔레그램 장애 때 심 사이에서 잘려 주문은 나가고 심 상태가 안
    올라간다. 그리고 **두 번 세면 한 런이 혼자 연속 문턱을 넘어** blip 억제가
    통째로 무력화된다 — 그래서 발송 수뿐 아니라 카운터 증가도 한 번이어야 한다.
    """
    _fresh()
    hh._record_supply(3, ['326030'])
    bumped, sent = [], []
    with mock.patch('src.alerts.bump_outage_streak',
                    lambda key, outage, **kw: (bumped.append(outage), 9)[1]), \
         mock.patch('src.alerts.send_alert_once', lambda **kw: sent.append(kw)):
        for _ in range(5):
            hh.finalize_supply_alert(log=lambda *a, **k: None)
    assert len(sent) == 1, '런당 한 번이어야 한다'
    assert bumped == [True], '카운터도 한 번만 세야 한다'


def test_문구가_제거된_상수_폴백을_약속하지_않는다():
    """동작 가드는 `test_sim4_atr_fallback.py::test_no_atr_stop_without_history`에
    이미 있다 — 이력이 없으면 ATR 손절을 **내지 않는다**(2026-11-28 `36ea69439`가
    `atr_pct=3.0` 상수 폴백을 제거했다). 그런데 알림 문구는 2026-12-21까지
    "적응형 청산이 고정 %로 퇴화합니다"라고 말했다.

    두 서술은 **위험의 방향이 반대다**. 고정 %라면 손절선이 남지만, 실제로는 그
    사이클에 ATR 손절선이 없다 — 문구가 위험을 과소 표현한다. 동작이 가드돼 있어도
    사람이 읽는 문구가 어긋나면 사람의 판단이 틀린다. 그래서 둘을 묶어 둔다.
    """
    _fresh()
    text = _capture()
    assert '고정 %로 퇴화' not in text, '제거된 상수 폴백을 약속하면 안 된다'
    assert '꺼집니다' in text, '실제 동작(판정이 꺼진다)이 본문에 있어야 한다'
    assert '<b>없습니다</b>' in text, '손절선이 없다는 사실이 강조돼야 한다'


def test_본문에_마크다운_강조를_쓰지_않는다():
    """발송은 텔레그램 HTML(`<b>`)이다. `**굵게**`를 쓰면 사람이 별표를 눈으로 본다
    — 2026-12-17 `906d91661`이 같은 부류(서식 깨짐)를 고쳤다."""
    _fresh()
    assert '**' not in _capture()


# ── 연속 문턱(2026-12-21) ────────────────────────────────────────
#
# 한 런짜리 blip이 🚨를 울렸다(런 50737229196, 14:43 KST — KIS 일봉 TR HTTP 500 1회,
# 장중 120런 중 1런, 2분 뒤 자가복구). 아래는 **실제 카운터**를 쓴다 — mock으로
# 세면 bump_outage_streak의 리셋 의미를 내가 오해해도 초록이 된다.

def _run(tmp_path, fetched, failed, sent):
    """런 하나를 흉내 낸다. 모듈 집계는 프로세스 수명이라 런마다 비운다."""
    _fresh()
    hh._record_supply(fetched, list(failed))
    with mock.patch('src.alerts.send_alert_once', lambda **kw: sent.append(kw)):
        hh.finalize_supply_alert(log=lambda *a, **k: None, data_dir=str(tmp_path))


def test_한_런짜리_실패는_알리지_않는다(tmp_path):
    sent = []
    _run(tmp_path, 3, ['000155'], sent)
    assert sent == [], '2분 뒤 스스로 복구되는 blip이다'


def test_억제했다는_사실은_로그에_남는다(tmp_path):
    """안 보낸 것과 안 돈 것이 같은 모양이면, 다음 사람이 '알림이 없었으니 문제도
    없었다'로 읽는다 — 2026-12-17 선례가 같은 이유로 억제 로그를 요구했다."""
    _fresh()
    hh._record_supply(3, ['000155'])
    logged = []
    hh.finalize_supply_alert(log=lambda m: logged.append(m), data_dir=str(tmp_path))
    assert any('억제' in m and '000155' in m for m in logged), logged


def test_연속_두_런째에_발송한다(tmp_path):
    sent = []
    _run(tmp_path, 3, ['000155'], sent)
    _run(tmp_path, 3, ['000155'], sent)
    assert len(sent) == 1, '문턱을 넘으면 보낸다'
    assert '연속 2런째' in sent[0]['text'], sent[0]['text']
    assert '000155' in sent[0]['text']


def test_정상_런이_끼면_카운터가_리셋된다(tmp_path):
    """실패 → 정상 → 실패는 '연속 2런'이 아니다. 지속 장애만 골라야 한다."""
    sent = []
    _run(tmp_path, 3, ['000155'], sent)
    _run(tmp_path, 3, [], sent)          # 정상 런
    _run(tmp_path, 3, ['000155'], sent)
    assert sent == [], '다시 1런째여야 한다'


def test_조회_0인_런은_카운터를_건드리지_않는다(tmp_path):
    """보유가 없거나 후보 이력이 전부 충분하면 조회가 0이다 — '정상'이 아니라
    **측정 불가**다. 정상으로 접으면 그런 런마다 리셋돼 문턱에 영영 닿지 못한다."""
    sent = []
    _run(tmp_path, 3, ['000155'], sent)
    _run(tmp_path, 0, [], sent)          # 측정 불가 — 리셋하면 안 된다
    _run(tmp_path, 3, ['000155'], sent)
    assert len(sent) == 1, '측정 불가가 연속을 끊으면 안 된다'


def test_판정_실패는_매매로_올라오지_않는다(tmp_path):
    _fresh()
    hh._record_supply(3, ['000155'])
    logged = []
    with mock.patch('src.alerts.bump_outage_streak',
                    mock.Mock(side_effect=RuntimeError('db-data 없음'))):
        hh.finalize_supply_alert(log=lambda m: logged.append(m))
    assert any('판정 자체가 실패' in m for m in logged), logged


def test_에필로그가_판정을_부른다():
    """fail-open 가드. 이 호출이 빠지면 알림이 **영영** 안 나가고, 지금보다 나쁘다.

    손목록으로 막지 않는다 — `attach_holding_history`를 부르는 모듈을 AST로 찾고,
    그 전수가 아는 둘인지까지 고정한다. 셋째가 생기면(다른 프로세스일 수 있다)
    이 테스트가 먼저 터져서 판정 지점을 다시 보게 만든다.
    """
    import ast
    import io
    root = os.path.join(os.path.dirname(__file__), '..')

    def _calls(rel):
        with io.open(os.path.join(root, rel), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                out.add(fn.attr if isinstance(fn, ast.Attribute) else
                        getattr(fn, 'id', ''))
        return out

    callers = []
    for sub in ('src', 'scripts'):
        for dirpath, _dirs, files in os.walk(os.path.join(root, sub)):
            for name in files:
                if not name.endswith('.py'):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                if 'attach_holding_history' in _calls(rel):
                    callers.append(rel.replace('\\', '/'))

    assert callers, '공급 호출자를 하나도 못 찾았다 — 탐색이 고장났다'
    assert sorted(callers) == ['src/pipeline/workers/program_trader.py',
                               'src/pipeline/workers/trade_engine.py'], callers
    assert 'finalize_supply_alert' in _calls('scripts/trade_loop.py'), \
        '두 호출자를 품는 프로세스(trade_loop)가 판정을 불러야 한다'
