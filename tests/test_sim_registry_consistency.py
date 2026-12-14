"""매니페스트가 심 목록의 유일한 원천인지 지킨다.

심 목록이 파이썬·TS 여섯 곳에 복제돼 있던 시절 두 번 어긋났다.
  - 2026-07-29: 심8·심9·심9-1이 리셋 목록과 일일 브리프에 없어, 초기화가 셋을
    건너뛰고 15:00 브리프에도 안 나왔다.
  - 2026-07-30: 같은 셋이 매매 기록 API에도 없어, 대시보드 카드의 기록 표가
    영구히 비어 있었다. 그때 이 파일이 *상태 파일*만 대조하고 CSV는 안 봐서 못 잡았다.

지금은 파이썬이 registry.get_sim_registry()로, TS가 생성된 상수로 매니페스트를
읽는다. 그래서 이 테스트가 보는 것은 두 가지다 —
  ① 매니페스트에 적은 값이 코드가 실제로 만드는 값과 같은가(손으로 적는 경로)
  ② 소비자가 자기 목록을 다시 만들지 않았는가(복제의 재발 방지)

상태 파일명은 BaseSimulator가 `sim_{name.lower()}_state.json`으로 만든다.
그 name은 각 심의 super().__init__("Name") 인자라 소스에서 읽는다. 클래스를
인스턴스화하면 운영 상태 파일을 건드리므로 텍스트로만 읽는다.
"""
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

ROOT = os.path.join(os.path.dirname(__file__), '..')
MANIFEST = os.path.join(ROOT, 'src', 'strategy', 'strategy_manifest.yaml')
GENERATED_TS = os.path.join(ROOT, 'src', 'lib', 'sim-registry.generated.ts')
US_GENERATED_TS = os.path.join(ROOT, 'src', 'lib', 'us-sim-registry.generated.ts')

# 심 목록을 소비하는 곳. 여기에 상태·CSV 파일명이 다시 나타나면 복제가 부활한 것이다.
CONSUMERS = {
    'sim-reset-targets.ts': os.path.join(ROOT, 'src', 'lib', 'sim-reset-targets.ts'),
    'daily_brief.py': os.path.join(ROOT, 'src', 'pipeline', 'daily_brief.py'),
    'stats/route.ts': os.path.join(ROOT, 'src', 'app', 'api', 'simulation', 'stats', 'route.ts'),
    'history/route.ts': os.path.join(ROOT, 'src', 'app', 'api', 'trade', 'history', 'route.ts'),
    'StrategyRadarChart.tsx': os.path.join(ROOT, 'src', 'app', 'components', 'StrategyRadarChart.tsx'),
    'TradeClient.tsx': os.path.join(ROOT, 'src', 'app', 'trade', 'TradeClient.tsx'),
    'program/route.ts': os.path.join(ROOT, 'src', 'app', 'api', 'trade', 'program', 'route.ts'),
    # 국면 파일(분석기 심의 state_file)을 읽는 넷 + 대시보드 라우트.
    # 2026-07-30까지 다섯 곳이 파일명을 각자 적고 있었다.
    'regime_state.py': os.path.join(ROOT, 'src', 'strategy', 'regime_state.py'),
    'sim6_bear_hedge.py': os.path.join(ROOT, 'src', 'strategy', 'simulators', 'sim6_bear_hedge.py'),
    'sim10_orchestrator.py': os.path.join(ROOT, 'src', 'strategy', 'simulators', 'sim10_orchestrator.py'),
    'pipeline/orchestrator.py': os.path.join(ROOT, 'src', 'pipeline', 'orchestrator.py'),
    'storage_manager.py': os.path.join(ROOT, 'src', 'data', 'storage_manager.py'),
    'libero-history/route.ts': os.path.join(ROOT, 'src', 'app', 'api', 'simulation',
                                            'libero-history', 'route.ts'),
}


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def _manifest_sims():
    """활성 심 블록 그대로(분석기 포함)."""
    return [s for s in yaml.safe_load(_read(MANIFEST))['simulators'] if s.get('active', True)]


def _derived_names():
    """활성 심 → {id: (상태파일, CSV파일, 분석기여부)}. 클래스 소스에서 파생한다."""
    out = {}
    for s in _manifest_sims():
        src = _read(os.path.join(ROOT, *s['module'].split('.')) + '.py')
        # 이름을 넘기는 형태가 셋이다. 2026-12-14에 심4-3(심4 상속)을 만들면서
        # 심4가 파생 심에 이름을 넘기려고 `name=` 기본값을 갖게 됐고, 리터럴
        # 한 형태만 찾던 이 가드가 심4를 "이름 없음"으로 보고 멈췄다.
        #   ① super().__init__("Bull", cash)        — 대부분의 심
        #   ② super().__init__(cash, name="X")      — 파생 심(심4-3)
        #   ③ def __init__(..., name="Bull")        — 파생에 이름을 넘기는 부모(심4)
        # ②를 ③보다 먼저 본다 — 파생 심 파일에 부모의 기본값이 보이지는 않지만,
        # 순서를 뒤집으면 자기 기본값을 가진 파생이 생길 때 조용히 틀린다.
        m = (re.search(r'super\(\)\.__init__\(\s*"([^"]+)"', src)
             or re.search(r'super\(\)\.__init__\([^)]*\bname\s*=\s*"([^"]+)"', src)
             or re.search(r'def __init__\([^)]*\bname\s*=\s*"([^"]+)"', src))
        assert m, (f"{s['id']}: 이름 인자를 찾지 못했다 — state_file·csv_file이 "
                   f"코드가 만드는 파일과 같은지 검사할 수 없다")
        name = m.group(1).lower()
        out[s['id']] = (f'sim_{name}_state.json',
                        f'trade_history_sim_{name}.csv',
                        'IS_ANALYZER = True' in src)
    return out


DERIVED = _derived_names()


# ── ① 매니페스트에 적은 값 vs 코드가 실제로 만드는 값 ─────────────────────────

def test_manifest_state_file_matches_class_naming_rule():
    """오타 한 글자면 없는 파일을 읽는다 — 그 심의 성과가 조용히 '측정 불가'로 나온다."""
    declared = {s['id']: s['state_file'] for s in _manifest_sims()}
    for sim_id, (state_file, _, _) in DERIVED.items():
        assert declared[sim_id] == state_file, (
            f'{sim_id}: 매니페스트 {declared[sim_id]} != 클래스 파생 {state_file}')


def test_manifest_csv_file_matches_class_naming_rule():
    """CSV가 어긋나면 그 심의 매매 기록 표가 조용히 빈다(2026-07-30에 실제로 그랬다)."""
    declared = {s['id']: s['csv_file'] for s in _manifest_sims()}
    for sim_id, (_, csv_file, _) in DERIVED.items():
        assert declared[sim_id] == csv_file, (
            f'{sim_id}: 매니페스트 {declared[sim_id]} != 클래스 파생 {csv_file}')


def test_manifest_analyzer_flag_matches_class():
    """analyzer 플래그가 어긋나면 매매하지 않는 심이 성과 순위표에 오르거나 그 반대가 된다."""
    declared = {s['id']: bool(s.get('analyzer', False)) for s in _manifest_sims()}
    for sim_id, (_, _, is_analyzer) in DERIVED.items():
        assert declared[sim_id] == is_analyzer, (
            f'{sim_id}: 매니페스트 analyzer={declared[sim_id]} != 클래스 {is_analyzer}')


def test_trading_sims_have_ui_fields():
    """UI 필드가 빠지면 생성기가 죽는다 — 여기서 어느 심의 무슨 필드인지 알려준다."""
    for s in _manifest_sims():
        if s.get('analyzer', False):
            continue
        missing = [k for k in ('ui_key', 'short_desc', 'chart_group', 'color', 'label')
                   if not s.get(k)]
        assert not missing, f"{s['id']}: {missing} 누락"


def test_ui_keys_and_colors_are_unique():
    """ui_key가 겹치면 두 심이 같은 성과를 보고, color가 겹치면 순위표에서 구분이 안 된다."""
    sims = [s for s in _manifest_sims() if not s.get('analyzer', False)]
    for field in ('ui_key', 'color'):
        values = [s[field] for s in sims]
        dupes = {v for v in values if values.count(v) > 1}
        assert not dupes, f'{field} 중복: {sorted(dupes)}'


def test_every_color_has_a_chart_hex():
    """생성된 hex 표에 없는 색을 쓰면 그 심만 회색 선으로 조용히 떨어진다.

    키는 두 형태다: 기존 Mantine 팔레트 이름(맨 단어, 예 blue) 또는 팔레트 소진 후
    Sim13부터 쓰는 리터럴 hex 키('#a1662f' 형태, 작은따옴표로 감싸짐).
    """
    palette = set(re.findall(r"^\s{2}'?(\w+|#[0-9a-f]{6})'?: '#[0-9a-f]{6}',$",
                              _read(GENERATED_TS), re.M))
    for s in _manifest_sims():
        if s.get('analyzer', False):
            continue
        assert s['color'] in palette, (
            f"{s['id']}: color '{s['color']}'가 SIM_CHART_HEX에 없다 "
            f'(gen_sim_registry.py의 표에 추가할 것). 사용 가능: {sorted(palette)}')


def test_display_order_is_unique():
    """같으면 정렬이 비결정적이 돼 브리프·순위표 순서가 실행마다 흔들릴 수 있다."""
    orders = [s['display_order'] for s in _manifest_sims()]
    assert len(set(orders)) == len(orders), f'display_order 중복: {sorted(orders)}'


# ── ② 소비자가 자기 목록을 다시 만들지 않았는가 ───────────────────────────────

def test_generated_ts_is_up_to_date():
    """매니페스트를 고치고 생성기를 안 돌리면 대시보드만 옛 목록으로 남는다."""
    from scripts.gen_sim_registry import build
    assert build() == _read(GENERATED_TS), (
        'src/lib/sim-registry.generated.ts가 매니페스트와 다르다. '
        'python scripts/gen_sim_registry.py 를 돌리고 커밋할 것.')


def test_consumers_do_not_hardcode_sim_files():
    """복제의 재발 방지 — 소비자에 파일명 리터럴이 나타나면 매니페스트를 안 보는 목록이 생긴 것이다."""
    literal = re.compile(r'sim_[a-z0-9]+_state\.json|trade_history_sim_[a-z0-9]+\.csv')
    for label, path in CONSUMERS.items():
        found = sorted(set(literal.findall(_read(path))))
        assert not found, (
            f'{label}에 심 파일명이 직접 박혀 있다: {found} — '
            '매니페스트에서 파생할 것(파이썬은 registry.get_sim_registry(), '
            'TS는 sim-registry.generated.ts)')


def test_no_ts_file_reads_the_manifest_at_runtime():
    """TS는 매니페스트를 런타임에 받아 파싱하지 않는다 — 생성된 상수를 쓴다.

    manifest-sims.ts가 GitHub main의 매니페스트를 fetch해 정규식으로 긁고 있었다.
    실패하면 빈 배열을 돌려줘서, 사용자가 심을 골라 프로그램 매매를 켜도 선택이
    조용히 null이 됐다(2026-07-30 제거). 게다가 심 이름을 description에서 잘라
    만들어 실전 드롭다운에만 대시보드와 다른 이름이 떴다.

    같은 것이 되살아나면 여기서 걸린다.
    """
    ts_files = []
    for base in ('src/app', 'src/lib'):
        for dirpath, _, names in os.walk(os.path.join(ROOT, base)):
            ts_files += [os.path.join(dirpath, n) for n in names
                         if n.endswith(('.ts', '.tsx'))]
    # 생성 파일 자신은 헤더에 원천 경로를 적는다 — 읽는 게 아니라 출처 표기다.
    exempt = {os.path.abspath(GENERATED_TS), os.path.abspath(US_GENERATED_TS)}
    offenders = [os.path.relpath(p, ROOT).replace('\\', '/') for p in ts_files
                 if os.path.abspath(p) not in exempt
                 and 'strategy_manifest' in _read(p)]
    assert not offenders, (
        f'TS가 매니페스트를 직접 읽는다: {offenders} — '
        'src/lib/sim-registry.generated.ts에서 파생할 것')


def test_tradeable_ids_match_python_whitelist():
    """대시보드 드롭다운과 파이프라인 화이트리스트가 같은 집합이어야 한다.

    어긋나면 화면에서 고를 수 있는데 파이썬이 안 돌리는 심(또는 그 반대)이 생긴다.
    """
    from src.strategy.registry import get_tradeable_simulator_ids
    generated = _read(GENERATED_TS)
    # tradeableSims()는 SIM_REGISTRY의 tradeable: true 항목이다.
    ts_ids = {m.group(1) for m in re.finditer(
        r"\{ id: '([^']+)'.*?tradeable: true \}", generated)}
    assert ts_ids == set(get_tradeable_simulator_ids()), (
        f'TS {sorted(ts_ids)} != 파이썬 {sorted(get_tradeable_simulator_ids())}')


def test_daily_brief_derives_from_manifest():
    """브리프는 자체 목록을 갖지 않는다 — 매니페스트에서 파생한다."""
    from src.pipeline.daily_brief import SIM_BRIEF_TARGETS
    expected = {v[0] for k, v in DERIVED.items() if not v[2]}
    assert {t[1] for t in SIM_BRIEF_TARGETS} == expected
    assert 'sim_libero_state.json' not in {t[1] for t in SIM_BRIEF_TARGETS}


def test_brief_is_ordered_for_humans_not_execution():
    """표시 순서는 실행 순서와 분리돼 있다.

    매니페스트 나열 순서는 실행 순서(국면 생산자가 소비자보다 앞)라 사람이
    읽기엔 뒤죽박죽이다(1,2,3,4,5,6,4-1,7,10,8,9,9-1). display_order가 그걸
    번호순으로 되돌린다.

    '무엇이 마지막인가'를 박아두지 않는다 — 심을 하나 붙이면 곧바로 깨지는데
    그건 이 리팩터링이 없애려던 마찰이다. 대신 순서가 display_order를 따르는지,
    그리고 4-1이 4 바로 뒤에 오는지(나열 순서를 그대로 썼다면 4-1은 6 뒤다)를 본다.
    """
    from src.pipeline.daily_brief import SIM_BRIEF_TARGETS
    from src.strategy.registry import get_sim_registry
    labels = [t[0] for t in SIM_BRIEF_TARGETS]
    assert labels == [s['label'] for s in get_sim_registry()]
    assert labels.index('상승 단타형 (Sim 4-1)') == labels.index('상승 모멘텀형 (Sim 4)') + 1


def test_registry_exposes_every_trading_sim():
    """전제 확인 — 매매심이 실제로 잡히는가(0개면 위 대조가 전부 무의미해진다)."""
    from src.strategy.registry import get_sim_registry
    assert len(get_sim_registry()) >= 10


def test_initial_cash_has_one_source():
    """심 초기자본은 파이썬이 원천이고 TS는 생성물로 받는다.

    2026-09-01까지 이 값이 파이썬 16곳(각 심의 `__init__` 기본값)과 TS 4곳에
    각각 박혀 있었고, **기반 클래스 기본값만 5,000,000으로 달랐다** — 새 심이
    인자를 빠뜨리면 조용히 500만이 됐다.

    분모가 갈리면 대시보드와 텔레그램이 다른 수익률을 말한다. 그 사고는 이미
    한 번 났다(리셋 예수금 200만 전환).
    """
    import re
    from src.strategy.simulators.base_simulator import DEFAULT_INITIAL_CASH

    with open(GENERATED_TS, encoding='utf-8') as f:
        ts = f.read()
    m = re.search(r'export const SIM_INITIAL_CASH = (\d+);', ts)
    assert m, '생성물에 SIM_INITIAL_CASH가 없다 — gen_sim_registry.py를 다시 돌릴 것'
    assert int(m.group(1)) == DEFAULT_INITIAL_CASH, (
        f'파이썬 {DEFAULT_INITIAL_CASH} vs 생성물 {m.group(1)} — 재생성 필요')


def test_no_sim_declares_the_shared_initial_cash():
    """국내 심이 공통 초기자본을 자기 파일에 다시 적으면 단일 원천이 깨진다.

    다른 값을 쓰는 심은 정당하다 — 심0(리베로)은 0원(매매하지 않는 분석기),
    미국 심은 20,000 **USD**로 통화 자체가 다르다. 그래서 "리터럴이 있으면
    실패"가 아니라 "**공통값과 같은 리터럴**이 있으면 실패"로 잰다.
    """
    import glob
    import re
    from src.strategy.simulators.base_simulator import DEFAULT_INITIAL_CASH

    bad = []
    for path in glob.glob(os.path.join(ROOT, 'src', 'strategy', 'simulators', 'sim*.py')):
        with open(path, encoding='utf-8') as f:
            for i, line in enumerate(f, 1):
                # `)`가 아니라 `[,)]`로 끝낸다 — 닫는 괄호까지 요구하면 인자를
                # 하나만 더 붙여도(`initial_cash=3_000_000, state_dir=...`) 가드를
                # 조용히 벗어난다. 2026-12-04에 드러났다.
                m = re.search(r'def __init__\(self, initial_cash=([0-9_]+)\s*[,)]', line)
                if m and int(m.group(1).replace('_', '')) == DEFAULT_INITIAL_CASH:
                    bad.append(f'{os.path.basename(path)}:{i}')
    assert not bad, (
        '심이 초기자본 리터럴을 들고 있다. DEFAULT_INITIAL_CASH를 쓸 것: ' + ', '.join(bad))


def test_ts_consumers_do_not_hardcode_initial_cash():
    """대시보드가 자체 분모를 들면 파이썬에서 리셋 금액을 바꿔도 안 따라온다.

    모의 포트폴리오(`portfolio_virtual.json`)의 예수금은 **다른 계좌**라
    여기서 보지 않는다 — 섞으면 한쪽을 바꿀 때 다른 쪽이 끌려간다.
    """
    import glob
    import re
    watched = [
        os.path.join(ROOT, 'src', 'lib', 'sim-card.ts'),
        os.path.join(ROOT, 'src', 'app', 'api', 'simulation', 'stats', 'route.ts'),
        os.path.join(ROOT, 'src', 'app', 'api', 'trade', 'state', 'route.ts'),
        os.path.join(ROOT, 'src', 'app', 'trade', 'TradeClient.tsx'),
    ]
    bad = []
    for path in watched:
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            for i, line in enumerate(f, 1):
                if re.search(r'\b3_?000_?000\b', line):
                    bad.append(f'{os.path.relpath(path, ROOT)}:{i}')
    assert not bad, (
        '심 초기자본이 TS에 다시 박혔다. SIM_INITIAL_CASH를 쓸 것: ' + ', '.join(bad))


def test_모든_심이_SIM_LESSONS에_언급된다():
    """레슨 문서가 조용히 썩는 것을 막는다.

    2026-12-04 실측: `docs/SIM_LESSONS.md`는 본문이 2026-08-15 이후 안 갱신돼
    **7개 심(심0·11·15·16·17·18·19)에 절이 아예 없었고**, 없는 심(심7)의 절은
    남아 있었다. 그 문서는 "심별 레슨런 정본"이고, 없는 절은 틀린 절보다 조용하다 —
    심11은 EOD 종가매매 룩어헤드로 설계를 뒤집은 이력이 있는데 그게 문서에 없으면
    다음 사람이 같은 설계를 다시 한다.

    여기서 요구하는 것은 **절을 쓰는 것이 아니라 언급되는 것**이다. 절이 아직
    없으면 문서 머리의 신선도 표에 "절이 없다"로 적으면 통과한다 — 비어 있다는
    사실이 글로 남으면 다음 사람이 그걸 보고 채울 수 있다. 모르는 것을 모른다고
    적는 것은 허용하고, 모르는 채로 **조용히** 두는 것만 막는다.

    삭제된 심의 절은 검사하지 않는다. 그 문서의 규칙("틀린 것으로 밝혀지면 지우지
    말고 철회로 표시")과 같은 이유로 남겨 두는 것이 맞다.
    """
    lessons_path = os.path.join(ROOT, 'docs', 'SIM_LESSONS.md')
    lessons = _read(lessons_path)
    missing = []
    for s in _manifest_sims():
        leaf = s['module'].rsplit('.', 1)[-1]          # sim11_minervini
        num = re.match(r'sim(\d+(?:_\d+)?)', leaf)     # 11
        tokens = [leaf, s['id']]
        if num:
            tokens.append('심' + num.group(1).replace('_', '-'))
        if not any(t in lessons for t in tokens):
            missing.append(f"{s['id']}({leaf})")
    assert not missing, (
        'docs/SIM_LESSONS.md에 언급조차 없는 심이 있다: ' + ' · '.join(missing)
        + '\n절을 쓰거나, 문서 머리의 신선도 표에 "절이 없다"로 적을 것. '
          '없는 절은 틀린 절보다 조용하다.'
    )
