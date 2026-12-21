# US 유니버스 폴백 정상상태 전환 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 유니버스 폴백이 이어지는 동안 알림을 조용히 하고, 대신 유니버스가 실제로 쓸모없어지기 시작하면(일봉 미수신 20종목) 알리도록 판정 대상을 날짜에서 내용으로 옮긴다.

**Architecture:** 세 갈래다. ① `resolve_universe`의 폴백 알림을 걷어 로그만 남긴다. ② `build_watchlists_for_universe`가 이미 세고 있던 `failures`를 주입 dict로 밖에 노출하고, 호출부가 20건 이상이면 알린다 — 같은 커밋에서 신선도 기준을 분기로 완화한다(내용 판정이 서기 전에 날짜 판정을 풀면 보호가 비는 창이 생긴다). ③ 로컬 전용 갱신 스크립트를 새로 만든다.

**Tech Stack:** Python 3.10, pytest, `src.core.net`, `src.alerts`, PyYAML

**Spec:** `docs/superpowers/specs/2026-12-18-us-universe-fallback-steady-state-design.md`

## Global Constraints

- 문턱은 **20건** — 사용자 승인값. 993종목의 약 2%이고 현재 실측 베이스라인은 0건이다.
- `max_age_sessions`는 **70**(13주 ≈ 65세션에 여유). 최종 리뷰에서 65는 발화선 바로 아래라 올렸다.
- **`send_alert_once`를 쓰지 않는다.** `us_eod_watchlist.yml`에 `alert_dedup.json` 복원·배포 배선이 없어 쿨다운 상태가 매 런 초기화된다. 이 작업은 알림 상태를 전혀 저장하지 않는다.
- **조회 실패를 0이나 지어낸 값으로 채우지 않는다.** 측정 불가는 명시한다(프로젝트 절대 금지 항목).
- 갱신 스크립트는 **git을 건드리지 않는다.** db-data 푸시는 런 사이 창에서 사람이 한다.
- 기존 `build_watchlists_for_universe`의 반환은 3-튜플로 유지한다. 호출부와 테스트 다수가 3개로 언패킹한다.

## Review Focus

- **`failures`가 정확히 20일 때** — "20건 이상"이므로 알림이 가야 한다. 경계에서 off-by-one이 나기 쉽다. → Task 2
- **갱신 스크립트가 나스닥 조회에 실패했을 때** — 기존 `us_universe.json`을 **절대 덮어쓰거나 비우면 안 된다.** 멀쩡한 폴백 원본을 날리면 워치리스트가 통째로 비는 사고가 된다. → Task 3
- **`stats` dict를 안 넘겼을 때** — 종전과 똑같이 동작해야 한다. 기존 호출부·테스트가 그 형태다. → Task 2
- **갱신 스크립트 첫 실행(기존 파일 없음)** — 비교 대상이 없을 때 터지지 않고 "비교 대상 없음"을 말해야 한다. → Task 3
- **폴백 중인데 워치리스트가 전부 빈 경우** — 폴백 알림을 걷어도 기존 "US 워치리스트가 전부 비었습니다" 알림은 살아 있어야 한다. 그게 진짜 사고 신호다. → Task 1

---

### Task 1: 폴백 알림을 걷고 로그만 남긴다

**Files:**
- Modify: `scripts/run_eod_sim_us.py:272-290` (`resolve_universe`)
- Test: `tests/test_us_universe_fallback.py`

**Interfaces:**
- Consumes: 없음
- Produces: `resolve_universe(path: str) -> tuple[list[dict], bool]` — 시그니처 불변. 폴백 시 `alerts.send_alert`를 **부르지 않는다.** PR #224가 넣은 `print(f'[EOD-US] 유니버스 조회 실패({type(e).__name__}: {e})')`는 유지한다.

- [ ] **Step 1: 기존 테스트의 알림 기대를 뒤집는다**

`tests/test_us_universe_fallback.py`의 `test_스크리너가_죽으면_직전_유니버스를_쓴다`에서 `assert len(alerts) == 1 and '직전' in alerts[0]`을 아래로 바꾼다.

```python
    assert rows == prev and stale is True
    assert alerts == [], '폴백은 이제 정상 상태다 — 매 런 알리면 도배가 된다'
```

- [ ] **Step 2: 폴백 사유가 로그에는 여전히 남는지 지키는 테스트를 추가한다**

`test_폴백_사유가_런_로그에도_남는다`가 이미 그걸 검사한다. 알림을 걷어도 이 테스트가 통과해야 한다 — 즉 **조용해지는 것은 알림뿐이고 로그는 아니다.** 새 테스트는 쓰지 않고, Step 4에서 이 테스트가 여전히 PASS인지 확인한다.

- [ ] **Step 2b: 폴백 중에도 "전부 비었다"는 여전히 알리는지 지킨다**

기존 `test_main_alerts_when_all_watchlists_empty`는 `filter_universe`를 모킹해 **폴백 경로를 타지 않는다.** 폴백과 조합된 경우를 덮는 테스트가 없으므로 `tests/test_us_universe_fallback.py`에 추가한다. 폴백 알림을 걷는 것이 이 알림까지 걷어서는 안 된다 — 그건 진짜 사고 신호다.

```python
def test_폴백_중에도_워치리스트가_전부_비면_알린다():
    """폴백 알림을 걷는 것이 사고 알림까지 걷어서는 안 된다."""
    prev = [{'symbol': 'AAPL', 'name': 'Apple', 'market_cap': 1.0}]
    with mock.patch.object(r, 'fetch_us_universe', side_effect=RuntimeError('ReadTimeout')), \
         mock.patch.object(r, 'load_universe', return_value=prev), \
         mock.patch.object(r, 'fetch_cik_map', return_value={}), \
         mock.patch.object(r, 'build_watchlists_for_universe', return_value=({}, {}, {})), \
         mock.patch.object(r, 'save_sim1_watchlist'), \
         mock.patch.object(r, 'save_sim2_watchlist'), \
         mock.patch.object(r, 'save_sim3_watchlist'), \
         mock.patch.object(r, 'refresh_sim4_watchlist'), \
         mock.patch.object(r, 'load_sim1_holdings', return_value=set()), \
         mock.patch.object(r.alerts, 'send_alert') as alert:
        r._run()
    bodies = [c.args[0] for c in alert.call_args_list]
    assert any('전부 비었' in b for b in bodies), '폴백 중 전멸을 조용히 넘겼다'
    assert not any('유니버스 조회 실패' in b for b in bodies), '폴백 알림이 아직 간다'
```

모킹 목록은 실제 `_run` 구현에 맞춰 조정한다 — Task 2에서 `stats` 인자가 생기면 `build_watchlists_for_universe` 모킹도 그걸 받아야 한다.

- [ ] **Step 3: 테스트를 돌려 실패를 확인한다**

Run: `python -m pytest tests/test_us_universe_fallback.py -q`
Expected: 두 건 FAIL — `test_스크리너가_죽으면_직전_유니버스를_쓴다`(`assert ['...'] == []`)와 `test_폴백_중에도_워치리스트가_전부_비면_알린다`(폴백 알림이 아직 감)

- [ ] **Step 4: `resolve_universe`에서 `alerts.send_alert(...)` 호출을 지운다**

`scripts/run_eod_sim_us.py`의 `except` 블록에서 `alerts.send_alert('<b>US 유니버스 조회 실패 — 직전 것으로 진행</b>...')` 한 덩어리만 지운다. `print` 줄과 `return prev, True`는 남긴다. `prev`가 비면 `RuntimeError`를 올리는 분기는 **건드리지 않는다**.

함수 docstring에서 "알림을 보내고"를 폴백이 정상 상태가 된 사정으로 고쳐 쓴다 — 서술과 코드가 어긋나면 나중에 조용히 틀린 쪽이 오래 산다.

- [ ] **Step 5: 테스트를 돌려 통과를 확인한다**

Run: `python -m pytest tests/test_us_universe_fallback.py tests/test_run_eod_sim_us.py -q`
Expected: PASS (로그 테스트 포함 전부)

- [ ] **Step 6: 커밋**

```bash
git add scripts/run_eod_sim_us.py tests/test_us_universe_fallback.py
git commit -F <메시지 파일>
```

---

### Task 2: 일봉 미수신 20건 이상이면 알리고, 신선도 기준을 분기로 옮긴다

**한 커밋이다.** 내용 판정이 서기 전에 날짜 판정을 풀면 보호가 비는 창이 생긴다.

**Files:**
- Modify: `scripts/run_eod_sim_us.py:64-65` (시그니처), `:150-151` (카운터 노출), `:322-326` (호출부), `_run` 말미(알림)
- Modify: `config/data_freshness.yaml:105-111`
- Test: `tests/test_run_eod_sim_us.py`

**Interfaces:**
- Consumes: Task 1의 `resolve_universe` (변경 없음)
- Produces:
  - `build_watchlists_for_universe(universe, cik_map, fetch_ohlcv, fetch_fundamentals, sim1_held=(), avg_volumes=None, stats=None)` — `stats`에 dict를 주면 `stats['failures']`에 일봉 미수신 종목 수(int)를 **대입**한다(누적 아님). 반환은 3-튜플 그대로.
  - 모듈 상수 `OHLCV_FAILURE_ALERT_MIN = 20`

- [ ] **Step 1: 실패 테스트 셋을 쓴다 — 경계 19/20과 stats 미전달**

`tests/test_run_eod_sim_us.py`에 추가한다. `_patch_main`은 `build_watchlists_for_universe`를 모킹하므로, 알림 판정 테스트는 그 모킹이 `stats`를 채우도록 `side_effect`를 쓴다.

```python
def test_일봉_미수신이_문턱_미만이면_조용하다():
    """19건은 1000종목 규모에서 늘 나오는 잡음이다."""
    def _fill(*a, **kw):
        kw['stats']['failures'] = 19
        return ({}, {}, {'NVDA': {'rank': 1}})
    with _patch_main(filter_universe=mock.Mock(return_value=[{'symbol': 'AAPL'}]),
                     build_watchlists_for_universe=mock.Mock(side_effect=_fill)), \
         mock.patch('scripts.run_eod_sim_us.alerts.send_alert') as alert:
        eod_main()
    assert not alert.called


def test_일봉_미수신이_문턱이면_알린다():
    """문턱은 '20건 이상'이다 — 정확히 20에서 가야 한다."""
    def _fill(*a, **kw):
        kw['stats']['failures'] = 20
        return ({}, {}, {'NVDA': {'rank': 1}})
    with _patch_main(filter_universe=mock.Mock(return_value=[{'symbol': 'AAPL'}]),
                     build_watchlists_for_universe=mock.Mock(side_effect=_fill)), \
         mock.patch('scripts.run_eod_sim_us.alerts.send_alert') as alert:
        eod_main()
    assert alert.called, '유니버스가 썩기 시작한 신호를 놓쳤다'
    assert '20' in alert.call_args.args[0]


def test_stats를_안_주면_종전대로_동작한다():
    """기존 호출부와 테스트가 전부 이 형태다."""
    universe = [{'symbol': 'DEAD', 'name': 'Dead Co', 'market_cap': 1e9}]
    out1, out2, out3 = build_watchlists_for_universe(
        universe, cik_map={}, fetch_ohlcv=mock.Mock(side_effect=RuntimeError('404')),
        fetch_fundamentals=mock.Mock())
    assert out1 == {} and out2 == {}
```

세 번째 테스트는 `time.sleep` 패치가 필요하다 — 같은 파일의 다른 테스트들이 쓰는 `@mock.patch('scripts.run_eod_sim_us.time.sleep')` 데코레이터를 따른다.

- [ ] **Step 2: 테스트를 돌려 실패를 확인한다**

Run: `python -m pytest tests/test_run_eod_sim_us.py -q -k "미수신 or stats"`
Expected: FAIL — `stats`가 키워드 인자로 받아들여지지 않음(`TypeError`)

- [ ] **Step 3: `stats` 파라미터와 상수를 구현한다**

`scripts/run_eod_sim_us.py`:
- 모듈 상단에 `OHLCV_FAILURE_ALERT_MIN = 20`을 두고, 왜 20인지(993종목의 약 2%, 2026-12-18 실측 베이스라인 0건)를 주석으로 남긴다.
- `build_watchlists_for_universe`에 `stats=None`을 더하고, 기존 `if failures:` print 자리 근처에서 `if stats is not None: stats['failures'] = failures`로 채운다. **print는 그대로 둔다.**

- [ ] **Step 4: 호출부에서 판정하고 알린다**

`_run`에서 `stats = {}`를 만들어 넘기고, 세 워치리스트 저장 뒤에 판정한다. 기존 "전부 비었습니다" 알림보다 **앞**에 둔다 — 둘 다 해당하면 둘 다 가는 것이 맞다(서로 다른 사실이다).

알림 본문에는 미수신 건수와 유니버스 크기, 그리고 **갱신이 수동이라는 사실**이 들어가야 한다. 받는 사람이 할 일을 알아야 알림이 값을 한다.

- [ ] **Step 5: 신선도 기준을 옮긴다**

`config/data_freshness.yaml`의 `data/us_universe.json` 항목에서 `max_age_sessions: 3` → `70`. `why`를 다시 쓴다 — 지금 문구("폴백이 며칠씩 이어지면 여기서 드러난다")는 폴백이 정상이 된 지금 틀린 서술이다. 새 `why`는 ① 갱신이 수동이고 분기 주기라는 것 ② **날짜와 내용이 서로 다른 고장을 잡는다는 것**을 적는다. 어느 쪽이 먼저 우는지는 측정되지 않았으므로(베이스라인 0건뿐) "내용이 1차"라고 쓰지 않는다 — 최종 리뷰 지적.

- [ ] **Step 6: 테스트를 돌려 통과를 확인한다**

Run: `python -m pytest tests/test_run_eod_sim_us.py tests/test_data_freshness.py -q`
Expected: PASS

- [ ] **Step 7: 전체 테스트**

Run: `python -m pytest -q`
Expected: PASS (직전 기준 3163 passed / 4 skipped에서 신규 테스트만큼 증가)

- [ ] **Step 8: 커밋**

```bash
git add scripts/run_eod_sim_us.py config/data_freshness.yaml tests/test_run_eod_sim_us.py
git commit -F <메시지 파일>
```

---

### Task 3: 로컬 전용 유니버스 갱신 스크립트

**Files:**
- Create: `scripts/refresh_us_universe.py`
- Test: `tests/test_refresh_us_universe.py`

**Interfaces:**
- Consumes: `src.data.us_universe.fetch_us_universe`, `filter_universe`, `save_universe`, `load_universe`
- Produces: `main(argv=None) -> int` — 0은 갱신 성공, 1은 조회 실패(파일 미변경)

- [ ] **Step 1: 실패 테스트를 쓴다 — 조회 실패 시 기존 파일 보존이 핵심**

`tests/test_refresh_us_universe.py`를 만든다.

```python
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
```

- [ ] **Step 2: 테스트를 돌려 실패를 확인한다**

Run: `python -m pytest tests/test_refresh_us_universe.py -q`
Expected: FAIL — `ModuleNotFoundError: scripts.refresh_us_universe`

- [ ] **Step 3: `scripts/refresh_us_universe.py`를 구현한다**

`main(argv=None) -> int`. `--path`는 기본값 `data/us_universe.json`.

순서가 계약이다: **먼저 받고, 받은 것이 비어 있지 않은지 확인한 뒤에만 쓴다.** 조회가 실패하면 예외를 잡아 사유를 찍고 `1`을 반환하며 파일에 손대지 않는다. `filter_universe` 결과가 빈 리스트면 그것도 실패로 본다 — 빈 유니버스를 쓰면 워치리스트가 0종목이 되고 그게 정상처럼 보인다.

출력에는 이전/이후 종목 수, 겹침률, 빠진 종목과 새로 든 종목을 담는다. 기존 파일이 없으면 `비교 대상 없음`을 찍는다.

docstring에 ① 이 스크립트는 **로컬에서만 동작한다**(runner는 나스닥에 차단됨) ② git을 건드리지 않으며 db-data 푸시는 런 사이 창에서 사람이 한다 ③ 분기 1회가 기본이고 일봉 미수신 알림이 오면 당긴다 — 셋을 적는다.

- [ ] **Step 4: 테스트를 돌려 통과를 확인한다**

Run: `python -m pytest tests/test_refresh_us_universe.py -q`
Expected: PASS

- [ ] **Step 5: 실제로 한 번 돌려 본다 (로컬)**

Run: `python scripts/refresh_us_universe.py --path <스크래치 경로>`
Expected: 종료 코드 0, 993종목 안팎, 차이 보고가 찍힘. **레포의 `data/us_universe.json`을 대상으로 하지 않는다** — 이 단계는 스크립트 검증이지 갱신이 아니다.

- [ ] **Step 6: 전체 테스트**

Run: `python -m pytest -q`
Expected: PASS

- [ ] **Step 7: 커밋**

```bash
git add scripts/refresh_us_universe.py tests/test_refresh_us_universe.py
git commit -F <메시지 파일>
```

---

## 마무리 (PR 전)

- [ ] `scripts/money_paths.touched()`로 변경 파일의 돈 경로 여부를 다시 판정한다. 걸리면 PR 본문에 `돈 경로 변경: <이유>`가 필요하다.
- [ ] `PR_BODY`/`PR_FILES`를 넣어 `scripts/check_pr_checklist.py`를 로컬에서 돌려 게이트를 사전 판정한다. 산문에 `배포 후 검증 지점`·`검증 지점 없음:` 문구를 쓰지 않는다 — 게이트가 첫 등장을 절 시작으로 본다.
- [ ] PR 본문의 검증 지점 표에 넣을 것: 다음 `us_eod_watchlist` 런에서 ① 폴백 알림이 **안 오고** ② `[EOD-US] 유니버스 조회 실패(...)` 로그는 **오고** ③ `종목 조회 실패 N건`이 20 미만이면 조용한 것.
