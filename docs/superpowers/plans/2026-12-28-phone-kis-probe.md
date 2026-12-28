# 폰 이관 1단계 — 태스커 연결과 KIS 연결 측정 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 태스커가 폰의 Termux에서 파이썬을 2분마다 실행하게 하고, 폰에서 KIS에 안정적으로 닿는지 3거래일 동안 잰다.

**Architecture:** 태스커의 새 프로필이 Termux:Tasker로 셸 스크립트를 부르고, 그 스크립트가 측정기를 한 번 실행한다. 측정기는 기존 `kis_preflight.kis_reachable`로 TCP 연결만 확인해 폰 로컬 CSV에 한 줄 남긴다. 같은 파일의 `--report`가 날짜별로 판정한다.

**Tech Stack:** Python 표준 라이브러리, Termux·Termux:Tasker(F-Droid), Tasker 5.9.3 이상

**Spec:** 별도 문서 없음. 2026-12-28 사용자 결정(유료 서버·PC 제외, 태스커 직접 실행)과 `docs/PHONE_WORKER_SETUP.md`를 따른다.

## Global Constraints

- KIS 키, GitHub 키, `WEBHOOK_SECRET`을 쓰지도 읽지도 않는다. 주문·계좌 API를 부르지 않는다.
- 표준 라이브러리만 쓴다. 폰에서 `pip install`을 하지 않는다.
- 기존 태스커 프로필(`/api/cron` 호출)은 수정하지 않는다. 실전 매매의 시계다.
- 출발 IP를 저장하거나 출력하지 않는다. 폰의 집 IP는 개인정보다.
- 결과를 레포나 외부로 자동 전송하지 않는다.
- `trading.yml`, `scripts/kis_preflight.py`, 주문 코드는 바꾸지 않는다.

## 판정 기준

평일 09:00~15:30을 2분 칸 195개로 나눈다(마지막 칸 15:28). 칸 안에 성공이 한 번이라도 있으면 성공 칸이다.

| 항목 | 통과 |
|---|---|
| 성공 칸 | 195개 중 192개 이상 |
| 연속으로 성공이 없는 칸 | 최대 2칸 |
| 기간 | 서로 다른 3거래일 이상이 **모두** 통과(주말은 거부, 평일 휴장일은 사람이 뺀다) |

비교 기준: 2026-12-28 장중 GitHub 매매 런은 229건 중 34건(15%)이 KIS에 닿지 못했다.

미통과면 `누락`(태스커·절전), `인터넷 끊김`(와이파이), `KIS 불통` 중 많은 쪽을 고치고 다시 잰다. 고쳐지지 않으면 이관을 멈추고 GitHub + 러너 재배정을 유지한다. 유료 서버로 넘어가지 않는다.

## Review Focus

- 와이파이가 끊긴 경우: KIS 탓으로 기록하지 않고 `net_down`으로 구분한다.
- 측정이 없는 날: 통과나 생략이 아니라 미통과로 나온다.
- 태스커가 장 중간에 시작하거나 일찍 멈춘 경우: 앞뒤 빈 칸도 누락으로 센다.
- 한 칸에 두 번 실행된 경우: 성공 칸을 두 번 세지 않는다.
- 강제 종료로 줄이 잘린 경우: 그 줄만 버리고 보고서는 계속 나온다.

---

### Task 1: 측정기와 판정

**Files:**
- Create: `scripts/phone_kis_probe.py`
- Test: `tests/test_phone_kis_probe.py`

**Interfaces:**
- Consumes: `scripts.kis_preflight.kis_reachable(connect, sleep, log) -> bool`(실패한 시도마다 `log`를 한 번 부른다), `scripts.kis_preflight.egress_ip() -> str`(실패 시 `'확인 못 함'`), `src.core.clock.KST`
- Produces:
  - `measure(probe=kis_reachable, online=<인터넷 확인>) -> tuple[str, int]` — `(결과, 시도 횟수)`. 결과는 `'ok'`, `'kis_fail'`, `'net_down'`
  - `append(path: str, now: datetime, result: str, attempts: int) -> None` — `ISO시각,결과,시도횟수` 한 줄, 부를 때마다 flush
  - `read_rows(path: str) -> list[tuple[datetime, str, int]]`
  - `judge_day(rows, day: date) -> dict` — 키 `ok`, `kis_fail`, `net_down`, `missing`(칸 수, 합 195), `longest_bad`, `passed`
  - CLI: 인자 없음 = 1회 측정, `--report --days YYYYMMDD,...` = 판정(전부 통과 0, 아니면 1), `--log`(기본 `~/kis_probe.csv`)

- [ ] **Step 1: 브랜치 만들기**

```bash
git fetch origin main && git switch -c feat/phone-kis-probe origin/main
```

- [ ] **Step 2: 실패하는 테스트 작성**

```python
import datetime as dt
from scripts import phone_kis_probe as p

DAY = dt.date(2026, 12, 30)
OPEN = dt.datetime(2026, 12, 30, 9, 0, 3, tzinfo=p.KST)

def rows(skip=(), bad=None):
    bad = bad or {}
    return [(OPEN + dt.timedelta(minutes=2 * i), bad.get(i, 'ok'), 1)
            for i in range(195) if i not in skip]

def fake_probe(fails, ok):
    def probe(log):
        for _ in range(fails):
            log('x')
        return ok
    return probe

def test_measure_counts_attempts():
    assert p.measure(fake_probe(0, True), lambda: True) == ('ok', 1)
    assert p.measure(fake_probe(2, True), lambda: True) == ('ok', 3)
    assert p.measure(fake_probe(3, False), lambda: True) == ('kis_fail', 3)

def test_wifi_down_is_not_blamed_on_kis():
    assert p.measure(fake_probe(3, False), lambda: False) == ('net_down', 3)

def test_full_day_passes():
    r = p.judge_day(rows(), DAY)
    assert (r['ok'], r['missing'], r['longest_bad'], r['passed']) == (195, 0, 0, True)

def test_threshold_is_192_slots():
    assert p.judge_day(rows(skip=(10, 50, 90)), DAY)['passed'] is True
    assert p.judge_day(rows(skip=(10, 50, 90, 130)), DAY)['passed'] is False

def test_three_bad_slots_in_a_row_fail_even_when_mixed():
    r = p.judge_day(rows(skip=(10,), bad={11: 'kis_fail', 12: 'net_down'}), DAY)
    assert (r['missing'], r['kis_fail'], r['net_down']) == (1, 1, 1)
    assert (r['longest_bad'], r['passed']) == (3, False)

def test_no_data_fails():
    r = p.judge_day([], DAY)
    assert (r['missing'], r['longest_bad'], r['passed']) == (195, 195, False)

def test_late_start_and_early_stop_are_missing():
    r = p.judge_day(rows(skip=(0, 1, 2, 193, 194)), DAY)
    assert (r['missing'], r['passed']) == (5, False)

def test_two_runs_in_one_slot_count_once_and_success_wins():
    extra = [(OPEN + dt.timedelta(seconds=30), 'kis_fail', 3)]
    assert p.judge_day(rows() + extra, DAY)['ok'] == 195

def test_outside_session_and_other_days_are_ignored():
    other = [(OPEN.replace(hour=8), 'ok', 1), (OPEN.replace(hour=15, minute=30), 'ok', 1),
             (OPEN + dt.timedelta(days=1), 'ok', 1)]
    assert p.judge_day(other, DAY)['ok'] == 0

def test_round_trip_skips_truncated_line(tmp_path):
    f = tmp_path / 'log.csv'
    p.append(str(f), OPEN, 'ok', 1)
    with open(f, 'a', encoding='utf-8') as h:
        h.write('2026-12-30T09:0\n')
    p.append(str(f), OPEN, 'kis_fail', 3)
    assert p.read_rows(str(f)) == [(OPEN, 'ok', 1), (OPEN, 'kis_fail', 3)]

def test_report_exit_code_needs_every_day(tmp_path, capsys):
    f = tmp_path / 'log.csv'
    for t, r, n in rows():
        p.append(str(f), t, r, n)
    assert p.main(['--report', '--log', str(f), '--days', '20261230']) == 0
    assert p.main(['--report', '--log', str(f), '--days', '20261230,20270104']) == 1
    assert '2027-01-04' in capsys.readouterr().out
```

- [ ] **Step 3: 실패 확인**

Run: `python -m pytest tests/test_phone_kis_probe.py -q`
Expected: `phone_kis_probe`를 import하지 못해 실패

- [ ] **Step 4: 구현**

`scripts/phone_kis_probe.py`에 위 Interfaces대로 작성한다. 인터넷 확인은 KIS 연결이 실패했을 때만 `egress_ip() != '확인 못 함'`으로 하고 IP 값은 버린다. 보고서는 날짜마다 `날짜 성공 N/195 · KIS 불통 N · 인터넷 끊김 N · 누락 N · 최장 연속 N칸 · 통과|미통과` 한 줄, 끝에 종합 판정 한 줄이다. 1회 측정은 `결과 시도횟수`를 출력하고 기록에 성공하면 0으로 끝난다(연결 실패는 측정 결과이지 오류가 아니다).

- [ ] **Step 5: 통과와 전체 회귀 확인**

Run: `python -m pytest tests/test_phone_kis_probe.py -q` → 전부 통과
Run: 전체 pytest와 `node --test`를 독립 조각으로 나눠 동시에 실행 → 실패 0
Run: `python -S scripts/phone_kis_probe.py --log <임시 경로>` → `ok 1` (외부 패키지 없이 실행되는지 확인)

- [ ] **Step 6: 커밋**

```bash
git add scripts/phone_kis_probe.py tests/test_phone_kis_probe.py docs/superpowers/plans/2026-12-28-phone-kis-probe.md
git commit -F <메시지 파일>   # feat(폰): 폰에서 KIS 연결 성공률을 재는 측정기
```

### Task 2: 폰 설정 안내

**Files:**
- Modify: `docs/PHONE_WORKER_SETUP.md` (끝에 절 추가. 앞머리의 "e2-micro로 전환" 문장 옆에는 "2026-12-28 사용자 결정으로 폐기" 한 줄만 붙인다)

**Interfaces:**
- Consumes: Task 1의 CLI

- [ ] **Step 1: `# 태스커 직접 실행 1단계 — KIS 연결 측정` 절에 아래 내용을 싣는다**

**① 폰 상태 확인 (Termux).** 9월 시험 루프가 남아 있으면 실전과 같은 KIS 앱키의 호출 한도를 나눠 쓴다.

```bash
pgrep -af 'trade_loop|shadow.sh|phone_soak'
ls ~/.termux/boot/
```

아무 프로세스도 없으면 다음으로 간다. 나오면 멈추고 결과를 먼저 공유한다.

**② 측정기 받기.** 기존 `~/stockbot`은 건드리지 않는다.

```bash
git clone --depth 1 https://github.com/hoonnamkoong/stockbot.git ~/stockbot-probe
mkdir -p ~/.termux/tasker
cat > ~/.termux/tasker/kis_probe.sh <<'SH'
#!/data/data/com.termux/files/usr/bin/sh
cd "$HOME/stockbot-probe" && exec python scripts/phone_kis_probe.py
SH
chmod 700 ~/.termux/tasker ~/.termux/tasker/kis_probe.sh
~/.termux/tasker/kis_probe.sh        # 기대: ok 1
```

**③ 태스커 연결.**

1. F-Droid에서 Termux:Tasker를 설치한다. Termux와 설치 출처가 같아야 한다.
2. 안드로이드 설정 → 앱 → Tasker → 권한 → 추가 권한 → *Run commands in Termux environment* 허용.
3. Tasker, Termux, Termux:Tasker의 배터리를 모두 *제한 없음*으로 둔다.
4. 태스커에 **새** 작업 `KIS 측정`을 만들고 플러그인 → Termux:Tasker를 추가한다. Executable `kis_probe.sh`, Execute in a terminal session 끔, Wait for result 켬, Timeout 30초.
5. **새** 프로필을 만든다. 시간 08:51~15:40, 2분마다 반복(실전 호출은 짝수 분이라 겹치지 않게), 작업 `KIS 측정`. 기존 프로필은 그대로 둔다.

`allow-external-apps`는 켜지 않는다. `~/.termux/tasker/` 안의 스크립트에는 필요 없다.

**④ 10분 뒤 확인.** `tail -5 ~/kis_probe.csv` → 약 2분 간격으로 5줄. 줄이 없으면 태스커 실행 로그와 2번 권한을 본다.

**⑤ 측정 종료 뒤 판정.** `cd ~/stockbot-probe && python scripts/phone_kis_probe.py --report --days <3거래일>` 결과 화면을 공유한다. 끝나면 `KIS 측정` 프로필을 끈다.

- [ ] **Step 2: 문서의 파일 이름·명령이 Task 1과 같은지 대조하고 커밋**

```bash
git add docs/PHONE_WORKER_SETUP.md
git commit -F <메시지 파일>   # docs(폰): 태스커로 KIS 연결을 재는 절차
```

- [ ] **Step 3: 푸시와 PR** — 사용자 승인 후. PR 본문에 `## 배포 후 검증 지점` 표를 넣는다. 병합도 별도로 승인받는다.

### Task 3: 3거래일 측정과 판정 (병합 후)

- [ ] **Step 1 (사용자): 폰에서 ①~④ 실행.** 기대: `ok 1`, 이후 약 2분 간격의 기록
- [ ] **Step 2: 측정 기간 확정.** 설치 다음 거래일부터 3거래일. 휴장일은 넣지 않는다(12-31과 1-1은 휴장). 예: 12-29 저녁에 설치하면 `20261230,20270104,20270105`
- [ ] **Step 3 (사용자): ⑤의 보고서 화면 공유.**
- [ ] **Step 4: 판정을 작업 기록과 기억에 남긴다.** 통과하면 2단계(주문을 막은 시험 운전) 계획을 따로 쓴다. 2단계에서는 KIS 앱키 호출 한도 분배를 먼저 정한다.
