"""시크릿을 담은 dict를 로그에 그대로 싣는 자리를 막는다.

public 레포다. 2026-09-10에 `.env.production`이 6개월 노출된 사고가 있었고,
그 교훈은 "값은 Secrets·env에만 둔다"였다. 그런데 **값을 거기 두더라도 출력하면
같은 결과**가 된다 — 출력을 붙이거나 워크플로로 옮기는 순간 영구히 남는다.

2026-12-04에 실제로 둘 있었다(`scripts/test_kis.py`):

- `:121` 잔고 헤더를 출력하면서 `Authorization`만 잘랐다 — **`appkey`·`appsecret`은
  전문**이었다. "stripped"라고 적혀 있어서 안전해 보였다.
- `:66` 토큰 발급 **응답 본문**을 그대로 출력했다 — `access_token`이 전문이다.

GitHub Actions는 `secrets.*`로 들어온 값만 자동 마스킹한다. **런타임에 발급받은
토큰은 마스킹되지 않는다** — 그게 이 가드가 길이·이름 둘 다 보는 이유다.

## 왜 길이 기준만으로는 안 되나

`src/config_validator.py`의 `mask_sensitive`는 **40자 이상** 연속 영숫자를 가린다.
그보다 짧은 자격증명은 그대로 통과한다. 그래서 자유 텍스트(응답 본문)는
`mask_sensitive`로, **키 이름을 아는 dict는 이름으로** 가린다.

## 스캐너의 한계 (먼저 적는다)

dict **리터럴**에 시크릿 키가 적힌 경우만 본다. 키를 변수로 조립하거나
(`h[k] = v`), 다른 모듈에서 받아 온 dict는 못 본다 — 리터럴 grep의 한계다
([[literal-grep-gives-false-negatives]]). 그래서 "0건"을 "안전"으로 읽지 않도록
**스캐너가 무언가는 찾는지**를 같이 검사한다.

처음 쓴 스캐너는 dict 선언 뒤 14줄을 봐서 **옆에 있던 다른 dict의 키를 주워**
거짓양성 1건을 냈다. 자기 중괄호가 닫히는 데까지만 본다.
"""

import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
SKIP_DIRS = {'.git', 'node_modules', '_legacy_backups', '.next', '__pycache__',
             'venv', '.venv', 'output', 'data'}
SECRET_KEYS = ('appkey', 'appsecret', 'app_key', 'app_secret', 'access_token')
REDACTORS = ('redact_dict', 'mask_sensitive', 'redact(')


def _py_files():
    out = []
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            if fn.endswith('.py'):
                out.append(os.path.join(root, fn))
    return out


def _secret_dict_vars(lines):
    """dict 리터럴 **자기 중괄호 안에** 시크릿 키가 있는 변수 이름들."""
    found = set()
    for i, ln in enumerate(lines):
        m = re.match(r'\s*(\w+)\s*=\s*\{', ln)
        if not m:
            continue
        depth, blob = 0, []
        for ln2 in lines[i:]:
            blob.append(ln2)
            depth += ln2.count('{') - ln2.count('}')
            if depth <= 0:
                break
        body = '\n'.join(blob)
        if any(f'"{k}"' in body or f"'{k}'" in body for k in SECRET_KEYS):
            found.add(m.group(1))
    return found


def _scan():
    """(파일, 줄번호, 변수, 줄) 목록."""
    hits = []
    for path in _py_files():
        try:
            lines = open(path, encoding='utf-8', errors='replace').read().split('\n')
        except OSError:
            continue
        secretish = _secret_dict_vars(lines)
        if not secretish:
            continue
        for i, ln in enumerate(lines, 1):
            if 'print(' not in ln and 'logging' not in ln:
                continue
            if any(r in ln for r in REDACTORS):
                continue
            for v in secretish:
                if re.search(r'\b' + re.escape(v) + r'\b', ln):
                    hits.append((os.path.relpath(path, ROOT), i, v, ln.strip()[:100]))
    return hits


def test_시크릿_dict를_가리지_않고_출력하는_자리가_없다():
    hits = _scan()
    assert not hits, (
        '시크릿을 담은 dict를 가림 없이 출력한다:\n  '
        + '\n  '.join(f'{h[0]}:{h[1]} ({h[2]}) {h[3]}' for h in hits)
        + '\n`redact_dict`(이름 기준) 또는 `mask_sensitive`(길이 기준)를 통과시킬 것. '
          'public 레포에서 출력된 자격증명은 붙여지는 순간 영구히 남는다.'
    )


def test_스캐너가_실제로_시크릿_dict를_찾는다():
    """0건이 '안전'인지 '스캐너가 죽었다'인지 가른다.

    이 레포에는 KIS 헤더를 조립하는 dict가 여러 개 있다. 하나도 못 찾으면
    정규식이나 탐색 경로가 깨진 것이고, 그때 위 테스트는 **아무것도 안 보면서**
    초록이 된다 — 오늘 하루 고친 부류가 정확히 그것이다.
    """
    total = 0
    for path in _py_files():
        try:
            lines = open(path, encoding='utf-8', errors='replace').read().split('\n')
        except OSError:
            continue
        total += len(_secret_dict_vars(lines))
    assert total >= 3, (
        f'시크릿 키를 담은 dict 리터럴을 {total}개만 찾았다 — 스캐너가 깨졌을 가능성이 '
        '높다. KIS 호출 모듈마다 appkey/appsecret 헤더를 만든다.'
    )
