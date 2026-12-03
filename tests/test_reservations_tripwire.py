"""C4(예약 주문) 경로의 트립와이어 — 그리고 **이 가드가 못 보는 것**.

C4는 예약 주문 경로다(`CONTEXT.md` §3-2):

    scraper.yml → orchestrator.py:231 → notifier.py:61 → :157
                → trade_executor.py:295 main → :369 (실제 POST)

**이 경로는 원장 락·pending·realized_pnl을 전부 안 거친다.** 여기서 나간 주문은
프로그램 매매 원장에 안 남고 사이징의 분모에도 안 들어간다. 2026-07 진흥기업
5연속매수 사고와 같은 종류의 구조다.

지금 발화하지 않는 이유는 입력이 비어서다 — `trade_executor.py:314-315`가 예약
목록이 비면 즉시 리턴한다.

## 이 테스트의 한계 (먼저 적는다)

**런이 실제로 읽는 값은 이 레포의 파일이 아니다.** `scraper.yml:85`가
`git checkout db-data -- data/`로 `data/` 폴더를 db-data에서 통째로 덮어쓴다.
그래서 정본은 **db-data 브랜치의 `data/reservations.json`**이고, 이 테스트는 그걸
볼 수 없다(테스트를 네트워크에 의존시키지 않는다).

2026-12-04 수동 확인: db-data 사본도 `[]`(2바이트)다. **그 값을 계속 지켜보는
장치는 없다** — `CONTEXT.md` 항목 4의 닫는 조건에 그렇게 적어 뒀다.

이 파일이 지키는 것은 둘뿐이다:
1. main 스냅샷이 비어 있다 — db-data에 그 파일이 없을 때 쓰이는 폴백 값이다
2. 빈 목록이 안전한 **근거**(`if not reservations: return`)가 코드에 살아 있다

처음에 이 docstring에 "db-data에서 복원되지 않는다"고 적었는데 **틀렸다.**
`scraper.yml`을 읽기 전에 `scraper.yml:89`의 `|| echo "[]"` 폴백만 보고 단정했다.
한 줄 위에 복원 스텝이 있었다.
"""

import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
RESERVATIONS = os.path.join(ROOT, 'data', 'reservations.json')
EXECUTOR = os.path.join(ROOT, 'src', 'trade_executor.py')
SCRAPER = os.path.join(ROOT, '.github', 'workflows', 'scraper.yml')


def test_main_스냅샷의_예약_목록이_비어_있다():
    """db-data에 파일이 없을 때 쓰이는 폴백 값이다 — 정본은 아니다."""
    assert os.path.exists(RESERVATIONS), (
        'data/reservations.json이 없다 — `[]`로 두고 이 테스트를 살려 둘 것'
    )
    with open(RESERVATIONS, encoding='utf-8') as f:
        data = json.load(f)
    assert data in ([], {}), (
        f'main의 data/reservations.json에 항목 {len(data)}건이 들어왔다 — '
        '**원장을 안 거치는 실주문 경로(C4)의 폴백 입력이 켜진다.**\n'
        '의도한 것이면 trade_executor.py가 원장을 거치게 먼저 고치고 그 다음에 '
        '이 테스트를 지울 것. 순서를 바꾸면 감사 없는 주문이 먼저 나간다.'
    )


def test_빈_목록이면_즉시_리턴하는_가드가_살아_있다():
    """빈 목록이 안전한 **근거**다. 사라지면 이 파일의 전제가 무너진다."""
    with open(EXECUTOR, encoding='utf-8') as f:
        src = f.read()
    assert 'reservations = load_reservations()' in src, (
        'trade_executor가 예약 목록을 읽는 자리가 사라졌다 — '
        '트립와이어의 대상이 바뀌었으니 두 파일을 같이 볼 것'
    )
    window = src[src.index('reservations = load_reservations()'):][:300]
    assert 'if not reservations' in window, (
        '예약 목록을 읽은 직후의 빈 목록 가드가 사라졌다 — '
        '목록이 비어 있다는 사실만으로는 더 이상 안전하지 않다'
    )


def test_db_data가_data_폴더를_덮어쓴다는_전제가_유효하다():
    """위 docstring의 한계 설명이 아직 참인지 본다.

    복원 스텝이 사라지면(또는 좁아지면) 정본이 main으로 바뀌고, 그때는 첫 번째
    테스트가 폴백이 아니라 **정본**을 지키게 된다 — 그 전환을 모르고 지나가면
    이 파일의 설명 전체가 거짓이 된다. 2026-12-04에 내가 반대 방향으로 틀렸던
    자리라 특히 고정한다.
    """
    with open(SCRAPER, encoding='utf-8') as f:
        src = f.read()
    assert 'git checkout db-data -- data/' in src, (
        'scraper.yml의 `git checkout db-data -- data/` 복원이 사라졌다.\n'
        '이 파일 docstring의 "정본은 db-data 사본" 설명이 더 이상 맞지 않는다 — '
        '설명과 가드를 같이 갱신할 것.'
    )
