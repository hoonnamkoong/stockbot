# -*- coding: utf-8 -*-
"""가상 주문 경로를 제거했다 — 그 제거가 실주문을 늘리지 않았는지 고정한다.

2026-12-03. `/api/trade/order`에는 요청 본문의 `isVirtual` 플래그로 갈리는 분기가
있었고, 참이면 `data/portfolio_virtual.json`을 GitHub API로 고쳤다. 그 장부는
2026-04-04 이후 거래 0건이었고(main·db-data 양쪽이 같은 값) 읽는 화면도 0건이라
지웠다. 살아 있는 페이퍼 장부는 파이썬 쪽 `data/virtual_portfolio.json`이다
(이름이 뒤집혀 있다 — 평행한 두 시스템이었다).

**이 테스트가 지키는 것은 삭제 자체가 아니라 삭제의 안전성이다.** 분기만 지우고
플래그를 조용히 무시하면 `isVirtual: true`로 온 요청이 실주문 분기로 떨어진다 —
"가상"이라고 보낸 주문이 실제 체결된다. 지금은 0건이 보내지만, 플래그를 아는
옛 클라이언트·스크립트·사람이 다시 보낼 수 있다. 그래서 **거부가 실주문보다
앞에 있는지**를 줄 순서로 못 박는다.

소스를 읽는 이유: 이 라우트는 `node --test`에서 import되지 않는다
(next/server·next-auth 의존). 행동 테스트를 못 쓰는 자리라 소스 스캔이 유일한 가드다.
"""
import io
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
ORDER_ROUTE = os.path.join(ROOT, 'src', 'app', 'api', 'trade', 'order', 'route.ts')
KIS_API = os.path.join(ROOT, 'src', 'lib', 'kis-api.ts')
TYPE_ROUTE = os.path.join(ROOT, 'src', 'app', 'api', 'portfolio', '[type]', 'route.ts')


def _lines(path):
    with io.open(path, encoding='utf-8') as f:
        return f.read().split('\n')


def _code_lines(path):
    """주석을 걷어낸다 — 설명 줄에도 `isVirtual`·`placeRealOrder`가 적혀 있어서
    그대로 세면 줄 순서 판정이 틀린다(같은 함정을 2026-12-02 PR 게이트에서 겪었다)."""
    out = []
    for ln in _lines(path):
        s = ln.strip()
        if s.startswith('//') or s.startswith('*') or s.startswith('/*'):
            continue
        out.append(ln)
    return out


def test_가상_장부를_더_쓰지_않는다():
    src = '\n'.join(_code_lines(ORDER_ROUTE))
    assert 'portfolio_virtual.json' not in src, \
        '주문 라우트가 아직 죽은 페이퍼 장부를 쓴다'


def test_isVirtual은_거부되고_그_거부가_실주문보다_앞이다():
    """이 파일에서 제일 중요한 단언이다. 순서가 뒤집히거나 거부가 사라지면
    `isVirtual: true`가 실주문이 된다."""
    code = _code_lines(ORDER_ROUTE)

    guard_at = next((i for i, ln in enumerate(code)
                     if 'if (isVirtual)' in ln), None)
    assert guard_at is not None, \
        'isVirtual을 검사하는 줄이 없다 — 플래그가 조용히 무시되면 실주문이 된다'

    # 가드 블록 안에서 **빠져나가야** 한다. 로그만 찍고 흘려보내면 의미가 없다.
    block = '\n'.join(code[guard_at:guard_at + 8])
    assert 'return' in block, \
        'isVirtual 가드가 return하지 않는다 — 아래 실주문 분기로 떨어진다'

    real_at = next((i for i, ln in enumerate(code)
                    if 'placeRealOrder(' in ln), None)
    assert real_at is not None, '실주문 호출이 사라졌다 — 이 테스트의 전제가 깨졌다'
    assert guard_at < real_at, \
        'isVirtual 거부가 실주문 호출보다 뒤에 있다 — 가상 주문이 실제로 체결된다'


def test_페이퍼_조회_함수가_없다():
    with io.open(KIS_API, encoding='utf-8') as f:
        src = f.read()
    assert 'getVirtualPortfolio' not in src, 'kis-api에 죽은 조회 함수가 남아 있다'
    assert 'getVirtualPath' not in src, 'kis-api에 죽은 경로 헬퍼가 남아 있다'


def test_조회_라우트의_virtual_분기가_없다():
    with io.open(TYPE_ROUTE, encoding='utf-8') as f:
        src = f.read()
    assert 'getVirtualPortfolio' not in src, '조회 라우트가 없는 함수를 부른다'
    assert "type === 'virtual'" not in src, 'virtual 분기가 남아 있다'


def test_죽은_장부_파일이_레포에_없다():
    assert not os.path.exists(os.path.join(ROOT, 'data', 'portfolio_virtual.json')), \
        '죽은 장부 파일이 남아 있다'


def test_살아_있는_파이썬_장부는_건드리지_않았다():
    """이름이 뒤집힌 **다른** 파일이다. 같이 지우면 보유 6종목이 사라진다."""
    assert os.path.exists(os.path.join(ROOT, 'src', 'strategy', 'virtual_portfolio.py')), \
        '파이썬 페이퍼 장부 모듈이 사라졌다 — 이건 지우는 대상이 아니었다'
