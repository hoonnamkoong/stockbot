# -*- coding: utf-8 -*-
"""KIS에 못 닿는 러너는 매매를 시작하지 않고 새 런에 넘긴다."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import gh_dispatch, kis_preflight as pf

ROOT = Path(__file__).resolve().parent.parent
WF = (ROOT / '.github/workflows/trading.yml').read_text(encoding='utf-8')


def _run(reachable, retry='0', dispatched=True):
    calls = []

    def fake_dispatch(wf, log=print, inputs=None):
        calls.append((wf, inputs))
        return dispatched

    out = pf.decide(retry, 'false', probe=lambda: reachable,
                    dispatch=fake_dispatch, log=lambda *_: None)
    return out, calls


def test_닿으면_넘기지_않는다():
    assert _run(True) == (False, [])


def test_못_닿으면_횟수를_올려_넘긴다():
    out, calls = _run(False, '0')
    assert out is True
    assert calls == [('trading.yml', {'force_run': 'false', 'kis_retry': '1'})]


@pytest.mark.parametrize('retry', [str(pf.MAX_RETRY), '99', '-1', 'abc'])
def test_상한이거나_횟수를_모르면_넘기지_않고_기존대로_진행한다(retry):
    assert _run(False, retry) == (False, [])


def test_빈_횟수는_첫_시도다():
    """repository_dispatch에는 inputs가 없어 빈 문자열이 온다."""
    out, calls = _run(False, '')
    assert out is True and calls[0][1]['kis_retry'] == '1'


def test_넘기기에_실패하면_기존대로_진행한다():
    out, calls = _run(False, dispatched=False)
    assert out is False and len(calls) == 1


def test_force_run을_물려준다():
    seen = {}
    pf.decide('0', 'true', probe=lambda: False,
              dispatch=lambda wf, log=print, inputs=None: seen.update(inputs) or True,
              log=lambda *_: None)
    assert seen['force_run'] == 'true'


def test_한_번이라도_연결되면_닿은_것이다():
    results = iter([OSError('timed out'), None])

    class _Sock:
        def close(self):
            pass

    def connect(addr, timeout):
        assert addr == ('openapi.koreainvestment.com', 9443)
        r = next(results)
        if r:
            raise r
        return _Sock()

    assert pf.kis_reachable(connect=connect, sleep=lambda _: None, log=lambda *_: None)


def test_전부_실패하면_못_닿은_것이다():
    n = []

    def connect(addr, timeout):
        n.append(1)
        raise OSError('timed out')

    assert not pf.kis_reachable(connect=connect, sleep=lambda _: None, log=lambda *_: None)
    assert len(n) == pf.ATTEMPTS


def test_출발_IP_조회_실패는_매매를_막지_않는다():
    def boom(*a, **k):
        raise OSError('x')
    assert pf.egress_ip(opener=boom) == '확인 못 함'


def test_dispatch가_inputs를_본문에_싣는다(monkeypatch):
    sent = {}

    class _Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setenv('GITHUB_TOKEN', 'x')
    monkeypatch.setattr(gh_dispatch.request, 'urlopen',
                        lambda req, timeout: sent.update(json.loads(req.data)) or _Res())
    assert gh_dispatch.dispatch('trading.yml', log=lambda *_: None, inputs={'kis_retry': '1'})
    assert sent['inputs'] == {'kis_retry': '1'}
    sent.clear()
    assert gh_dispatch.dispatch('x.yml', log=lambda *_: None)
    assert 'inputs' not in sent


def test_표준_라이브러리만으로_import된다():
    """이 스텝은 pip install 앞에 있다."""
    code = ("import sys; import scripts.kis_preflight; "
            "sys.exit(1 if {'requests','pandas','yaml'} & set(sys.modules) else 0)")
    assert subprocess.run([sys.executable, '-c', code], cwd=ROOT).returncode == 0


def test_워크플로_배선():
    steps = re.split(r'\n      - name: ', WF)
    names = [s.split('\n', 1)[0] for s in steps[1:]]
    body = dict(zip(names, steps[1:]))
    assert names.index('KIS preflight') < names.index('Set up Python')
    pre = body['KIS preflight']
    assert 'continue-on-error: true' in pre
    assert 'inputs.kis_retry' in pre and 'inputs.force_run' in pre
    assert re.search(r'^      kis_retry:', WF, re.M)
    # 넘긴 런이 매매·배포를 하면 두 런이 같은 일을 한다. 한 스텝도 빠지면 안 된다.
    after = names[names.index('KIS preflight') + 1:]
    gated = [n for n in after if "steps.route.outputs.kr == 'true'" in body[n]]
    assert len(gated) == 6
    for n in gated:
        assert "steps.preflight.outputs.handoff != 'true'" in body[n], n
