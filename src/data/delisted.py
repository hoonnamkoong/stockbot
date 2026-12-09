# -*- coding: utf-8 -*-
"""폐지 종목 목록 — KIND. **일봉 패널의 생존편향을 고치기 위한 모집단이다.**

## 왜 필요한가

`scripts/collect_daily_bars.py`는 **현재 상장 목록**으로 모집단을 잡는다. 그래서
패널에 생존편향이 남는다 — 떨어지다 폐지된 종목이 빠지므로 과거 횡단면이
실제보다 좋게 보인다. 연구 창이 3개월일 때는 영향이 작아 미뤘고, 창을 넓히는
지금 먼저 해결해야 한다.

## 야후로는 못 고친다 (실측)

2026-12-09에 폐지 12종목을 야후 v8 chart로 조회해 **0/12**를 받았다(현재 상장은
같은 호출로 2000년부터 6,733행 + adjclose). 야후는 폐지된 한국 종목의 티커를
남기지 않는다. 그래서 가격은 다른 원천이 필요하고, 이 모듈은 **목록만** 맡는다.

## 갱신은 사람이 명령한다

폐지 목록은 연 단위로만 의미 있게 변하고(2026-12-09 실측 1,891종목), 자동
갱신은 KIND 응답 포맷이 바뀌었을 때 조용히 빈 목록을 쓰게 될 위험이 있다.
그래서 **갱신 시점을 사람이 정한다** — `refresh_delisted.py --check`가 1년이
지났을 때 텔레그램으로 알리고, 갱신은 `workflow_dispatch`로 받는다.
"""
from __future__ import annotations

import csv
import os
import re
from datetime import date

from src.core import net

URL = ('https://kind.krx.co.kr/corpgeneral/corpList.do'
       '?method=download&searchType=14')

# KIND 시장구분 → 레포 표기. 코넥스는 보관만 한다(일봉 원천이 커버하지 않는다).
MARKET = {'유가': 'KOSPI', '코스닥': 'KOSDAQ', '코넥스': 'KONEX'}

COLUMNS = ('generated', 'code', 'name', 'market', 'listed')

# 1년. 이 값이 "사람에게 물어보는 주기"다.
STALE_DAYS = 365

# 응답이 이보다 적으면 KIND 포맷이 바뀐 것으로 본다 — 2026-12-09 실측 1,891종목.
# 짧은 목록을 그대로 저장하면 생존편향을 "고쳤다"고 기록한 채 실제로는 안 고친
# 상태가 된다. 조용히 틀린 쪽이 더 오래 산다.
MIN_ROWS = 1_500


def fetch(*, reasons=None) -> str | None:
    """KIND 폐지 목록 HTML(euc-kr). 실패하면 None — 빈 문자열로 떨어뜨리지 않는다."""
    res = net.get(URL, policy=net.BULK, target='kind', reasons=reasons)
    if res is None:
        return None
    return res.content.decode('euc-kr', 'replace')


def parse(html: str) -> list[dict]:
    """HTML 테이블 → [{'code','name','market','listed'}]. 코드가 6자리인 행만 쓴다.

    KIND는 확장자만 `.xls`이고 내용은 HTML 테이블이다(2026-12-09 실측 792KB).
    열 순서: 회사명·시장구분·종목코드·업종·주요제품·상장일·결산월·대표자명·홈페이지·지역.
    """
    out, header_seen = [], False
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        cells = [re.sub(r'<[^>]+>', '', c).replace('&nbsp;', ' ').strip()
                 for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.S)]
        if len(cells) < 6:
            continue
        if not header_seen:
            header_seen = True
            continue
        name, mkt, code, listed = cells[0], cells[1], cells[2], cells[5]
        if not re.fullmatch(r'\d{6}', code or ''):
            continue
        out.append({'code': code, 'name': name,
                    'market': MARKET.get(mkt, mkt), 'listed': listed})
    return out


def save(rows: list[dict], path: str, generated: str) -> int:
    """`generated` 열을 모든 행에 반복해 넣는다 — 메타를 **같은 파일 안**에 둔다.

    별도 메타 파일로 나누면 복원 목록과 배포 목록이 갈리는 사고를 하나 더
    만든다(이 레포에 그 이력이 있다). 1,891행 × 11바이트면 20KB다.
    """
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([generated, r['code'], r['name'], r['market'], r['listed']])
    os.replace(tmp, path)        # 비원자 저장으로 반쪽 파일을 남기지 않는다
    return len(rows)


def load(path: str) -> tuple[str | None, list[dict]]:
    """(generated, rows). 파일이 없거나 비면 (None, [])."""
    if not os.path.exists(path):
        return None, []
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None, []
    gen = (rows[0].get('generated') or '').strip()
    return (gen or None), rows


def age_days(generated: str | None, today: date) -> int | None:
    """생성일로부터 지난 일수. 생성일이 없거나 형식이 틀리면 None."""
    if not generated:
        return None
    try:
        y, m, d = (int(x) for x in generated.split('-'))
        return (today - date(y, m, d)).days
    except (ValueError, TypeError):
        return None
