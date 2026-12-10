from src.core import clock

from ..regime_state import read_regime, read_regime6_confirmed, to_regime3
from .base_simulator import (BaseSimulator, get_kst_now, log_funnel,
                             DEFAULT_INITIAL_CASH)
from .sim4_bull_daytrading import decide_bull_daytrade


def decide_bear_cash(view, current_prices):
    """[Sim10-BEAR] 현금 대기. 신규 BUY 없음, 보유분 전량 SELL. 순수 함수.

    2026-10-01 결정(docs/superpowers/specs/2026-10-01-sim6-bear-redesign.md §4·§5):
    t−1 BEAR 조건부 다음 날 코스피 기댓값은 사실상 0이고, 지금까지의 인버스 위임
    (decide_sim6)은 BEAR 슬롯에서 −43~−67%(복리 기여)였다. 가격이 없는 종목은
    팔지 않는다 — 지어낸 가격으로 팔지 않고 다음 사이클을 기다린다.
    """
    return [{'action': 'SELL', 'code': code, 'price': current_prices.get(code, 0),
             'quantity': None, 'reason': "[Sim10-BEAR] 현금 대기 — 보유 청산",
             'cooldown': 1, 'mark_partial': False}
            for code in list(view['portfolio'].keys())
            if (current_prices.get(code, 0) or 0) > 0]


class Sim10OrchestratorSimulator(BaseSimulator):
    """[Sim 10] 메타-얼로케이터 — 리베로 국면에 따라 검증된 하위 전략 로직을 자기 자본으로 실행.

    라우팅 축은 **전일 확정 6단계 하나**다(2026-11-24 사용자 결정 A안):

        상승·매우상승 → Sim4-1(단타)        slot='daytrade'
        하락·매우하락 → Sim4-1(단타)        slot='bear_daytrade'
        약한횡보·강한횡보 → 현금 대기        slot='cash'

    **하락계도 단타다(2026-12-10 사용자 결정).** 전에는 Sim5(눌림목)였다. 측정창
    2026-08-14~12-10에서 진입일 국면별로 자본 300만원당 일일 기여를 재니 하락계
    40거래일에서 눌림목이 **+2.6bp/일**, 단타가 **+12.4bp/일**(83건)이었다. 이유는
    한 줄이다 — **급등 종목의 다음날 수익이 상승계 +0.17%·하락계 +0.30%인데 횡보계만
    −0.64%**다(상위10 대 나머지 −0.54%p, t=−2.00). 단타는 추세가 있으면 방향을
    가리지 않고 벌고 횡보에서만 잃는다. ⚠ 일별 클러스터 t는 |t|<2.78로 전부 "못
    봤다"이고, 부호와 표본 크기(40일·83건, 가장 큼)로 고른 결정이다.

    **슬롯 이름을 둘로 두는 이유.** 전략은 같지만 `regime_log.slot`과 `slot_pnl`이
    국면별 성과를 가르는 **유일한 축**이다. 한 이름으로 합치면 "상승계에서 번 것"과
    "하락계에서 번 것"을 사후에 분리할 수 없고, 이 결정을 되돌릴 근거도 못 만든다.

    부수 효과로 상승계↔하락계 전환이 **전략 전환이 아니게 된다** — 전 슬롯이 산
    재고를 다음 슬롯의 다른 규칙이 청산하는 경계 재고 문제가 그 경계에서 사라진다
    (2026-12-08 실측에서 갭 108.5bp 중 114.8bp가 경계 재고였다).

    자체 종목 선정을 하지 않는다. 300만원 독립 운용.

    **왜 한 축인가.** 2026-11-24까지는 슬롯을 **오늘의 3단계**로 골랐다. 아래는
    그때 고친 결함의 이력이다(지금은 눌림목 슬롯 자체가 없다). 그런데
    SIDEWAYS 슬롯이 부르는 `decide_sideways`의 진입 게이트는 전일 확정 6단계가
    하락·매우하락일 때만 열리고(심5 `ALLOWED_REGIMES6`), 그 6단계는 3단계로
    BEAR다 — 그리고 3단계 BEAR는 현금 슬롯이었다. 전략이 든 슬롯과 그 전략이
    허용되는 국면이 **배타적**이었다. 그래서 약한횡보가 허용 집합에서 빠진
    `5cabc3aa2`(2026-10-02) 이후 눌림목 진입이 0건이고, 마지막 매수가 그 커밋과
    같은 날이다. 11-23에 국면 writer가 복구되어(PR #148) 게이트가 열린 그날,
    심5는 같은 함수로 5종목을 샀고 이 심은 0종목이었다 — 게이트가 열렸기
    때문에 못 샀다. 라우팅을 게이트와 같은 값에서 파생시키면 이 어긋남이
    구조적으로 불가능해진다(tests/test_sim10_regime_gate.py의 불변식).
    """

    def __init__(self, initial_cash=DEFAULT_INITIAL_CASH):
        super().__init__("orchestrator", initial_cash)
        # 이번 런에서 발생한 실현손익. sell()이 채우고 _log_regime()이 당일 행에 접는다.
        self._pending = {"realized": 0.0, "crossed": 0.0}

    @classmethod
    def needs_buzz(cls, regime: str | None) -> bool:
        """이 심을 어느 워크플로가 돌리는가 — 버즈 불필요면 trading.yml(60초 루프),
        필요하면 scraper.yml(스크래핑 직후). registry.needs_buzz()가 매니페스트의
        `needs_buzz: dynamic`일 때 호출한다. **인자는 3단계 국면이다.**

        ⚠ 라우팅 축이 6단계로 바뀐 뒤(2026-11-24) 이 값은 **보수적으로 남겨둔
        것**이다. 세 슬롯 모두 get_universe()가 자체 유니버스를 주므로 버즈가
        실제로 필요한 경우는 없다 — 눌림목 슬롯이 쓰는 `price_history`도
        `trade_engine._enrich_universe`가 채운다. 그래도 True를 돌려주는 국면을
        남긴 이유는 소유권을 옮기는 변경이 조용히 깨지는 부류이고(워크플로 간
        소유권 규칙), 이번 수정에 **필요하지 않기** 때문이다. 버즈는 수확되지만
        쓰이지 않는다. 정리하려면 매니페스트를 `needs_buzz: false`로 바꾸고 이
        classmethod를 지우는 별도 작업이다.
        """
        return regime not in ("BULL", "BEAR")

    def _read_regime(self):
        """Sim0(리베로)의 국면과 bull_score를 읽는다.

        판단할 수 없으면 (None, None)이다. 실패를 SIDEWAYS로 뭉개면 근거 없는
        국면으로 눌림목 전략이 실제로 돌아 신규 진입까지 나가고, 그 값이
        state["active_regime"]에 박혀 실거래 턴의 손익 귀속 태그까지 오염된다
        (program_trader._resolve_active_tag가 이 값을 읽는다).

        국면을 알면 bull_score만 빠진 경우는 50.0으로 채운다 — 하위 전략 선택은
        국면이 하고, 여기서 bull_score는 기록용(regime_log)이라 매매를 바꾸지 않는다.
        """
        regime, bull_score = read_regime(self.data_dir)
        if regime is None:
            return None, None
        return regime, 50.0 if bull_score is None else bull_score

    def get_universe(self):
        """슬롯 연동 유니버스. **run()과 같은 축(전일 확정 6단계)으로 고른다.**

        상승계·하락계 = 등락률 상위 30(단타), 횡보계 = 빈 목록(현금 대기).

        **입력이 슬롯을 따라와야 한다.** 2026-12-10에 하락계를 눌림목에서 단타로
        바꾸면서 여기도 시총 상위 100 → 등락률 상위 30으로 옮겼다. 전략만 바꾸고
        풀을 두면 "등락률 상위 30을 사는 전략"에 중립 풀을 먹이는 꼴이고, 그러면
        하락계 +12.4bp/일을 만든 그 전략이 아니다(심4-1 standalone이 쓰는 풀과
        같아야 재현된다).

        축을 반드시 run()과 맞춰야 한다. 어긋나면 빈 목록이 나오는데, 호출부는
        `if not own_universe: return candidates`라 **빈 목록이 '후보 없음'이 아니라
        '파이프라인(버즈) 후보로 폴백'**이다. 그러면 슬롯이 엉뚱한 풀을 먹는다.

        횡보계의 빈 목록도 같은 이유로 파이프라인 후보로 폴백되지만, 현금 슬롯은
        후보를 보지 않으므로 무해하다. 판정 불가·조회 실패는 None이다.
        """
        regime6 = read_regime6_confirmed(self.data_dir)
        route3 = to_regime3(regime6)
        if route3 is None:
            return None
        if route3 == "SIDEWAYS":
            return []
        try:
            from src.trade.kis_data_provider import KISDataProvider
            return KISDataProvider().get_fluctuation_rank(market='0001', sort='0', limit=30)
        except Exception:
            return None

    def _stamp_entry_slots(self, slot, before):
        """새로 생긴 포지션에 **진입 슬롯**을 박는다.

        2026-12-08. 손익을 슬롯에 귀속할 때 **청산일 슬롯**을 쓰면 전환일 손익이
        통째로 다음 슬롯에 실린다. 실측으로 눌림목 슬롯에서 산 4종목(KT&G −17,498 ·
        한국타이어 −18,095 · KT −6,426 · LG유플러스 +3,102)을 단타 규칙이 청산해
        **−38,917원**이 단타 성적표에 들어가 있었다. 분모 5일이면 −27.6bp/일로,
        그 슬롯의 측정값을 뒤집을 수 있는 크기다.

        **이미 있던 포지션은 명시적으로 None이다.** 오늘 슬롯을 박으면 창 밖에서
        들어온 재고가 오늘 슬롯의 성과로 둔갑한다. 모르는 값은 모른다고 적는다.
        """
        for code, item in self.state.get("portfolio", {}).items():
            if "entry_slot" not in item:
                item["entry_slot"] = slot if code not in before else None

    def _attribute(self, entry_slot, realized):
        """실현손익을 (진입 슬롯 → 청산 슬롯) 칸에 쌓는다. 비대각이 교차 청산이다."""
        exit_slot = self.state.get("active_slot")
        key = "%s->%s" % (entry_slot or "unknown", exit_slot or "unknown")
        cell = self.state.setdefault("slot_pnl", {}).setdefault(
            key, {"amount": 0.0, "count": 0})
        cell["amount"] = round(cell["amount"] + realized, 2)
        cell["count"] += 1
        self._pending["realized"] += realized
        if entry_slot != exit_slot:
            self._pending["crossed"] += realized

    def sell(self, code, price, quantity=None, reason=""):
        """기반 클래스의 매도에 **귀속 기록만** 덧붙인다. 매도 로직은 건드리지 않는다.

        실현손익을 다시 계산하지 않고 `sell()`이 현금에 넣은 실수령으로 역산한다
        (`net − 원가`) — 기반 클래스의 `roi_amount`와 같은 정의다. 원가를 모르면
        (평단 0) 귀속도 만들지 않는다: 지어낸 0원이 '손익 0'과 섞인다.
        """
        item = (self.state.get("portfolio") or {}).get(code)
        if item is None:
            return super().sell(code, price, quantity, reason)
        entry_slot = item.get("entry_slot")
        avg = item.get("avg_price", 0)
        q_before = item.get("quantity", 0)
        cash_before = self.state["cash"]
        ok = super().sell(code, price, quantity, reason)
        if not ok:
            return ok
        q_after = (self.state.get("portfolio") or {}).get(code, {}).get("quantity", 0)
        cost_basis = (q_before - q_after) * avg
        if cost_basis > 0:
            self._attribute(entry_slot, (self.state["cash"] - cash_before) - cost_basis)
        return ok

    def _log_regime(self, regime, bull_score, regime6, slot):
        """하루 한 행. **regime6·slot을 같이 남긴다** — 2026-11-24 조사에서 이 로그에
        3단계와 bull_score만 있어 "어느 슬롯이 돌았는가"를 코드로 재구성해야 했다.
        그 사이 53일간 매수 0건의 이유가 로그 어디에도 없었다.

        **값은 마지막 런이 갱신한다**(2026-12-08). 전에는 첫 런만 쓰고 이후 런이
        즉시 `return`해서 `nav`가 그날 **09:00~09:05 스냅샷**이었다. 하필 단타의
        2일 강제청산·갭청산이 그 시각에 터지므로 **전일 손익이 당일 행에 실렸고**,
        슬롯별 성과를 재면 라벨은 당일인데 값은 전일인 칸이 생겼다. 2026-12-08
        실측으로 그 끝점 하나가 종가 대비 **224bp**(2,849,628 vs 2,912,850)였고,
        그것만 고쳐도 단타 슬롯 성과가 −38.1 → +5.5bp/일로 **부호가 바뀐다**.

        라벨(regime·bull_score·regime6·slot)은 **첫 런 것을 유지한다.** 라우팅
        축인 6단계 확정값은 장중에 바뀌지 않고, 장중에 흔들리는 것은 3단계와
        bull_score뿐인데 그 둘은 기록용이다. 라벨까지 갱신하면 "그날 어느 슬롯이
        돌았나"가 마지막 런 시점의 값으로 덮인다.

        `session_complete`는 **판단 마감(15:50)** 기준이다 — 정규장 마감(15:30)으로
        잡으면 15:30~15:50 사이의 청산이 아직 남아 있는데 행을 '완결'로 표시한다.
        이 플래그가 없으면 미완결 끝점과 완결된 날을 구분할 수 없고, 위 224bp가
        조용히 평균에 섞인다.
        """
        now = get_kst_now()
        today_str = now.strftime("%Y-%m-%d")
        log = self.state.setdefault("regime_log", [])
        row = log[-1] if (log and log[-1].get("date") == today_str) else None
        if row is None:
            row = {"date": today_str, "regime": regime, "bull_score": round(bull_score, 1),
                   "regime6": regime6, "slot": slot}
            log.append(row)
        nav = self.state["cash"] + self.state.get("invested", 0)
        row["nav"] = nav
        row["holdings"] = len(self.state.get("portfolio", {}))
        row["nav_time"] = now.strftime("%H:%M")
        row["session_complete"] = (now.hour, now.minute) >= clock.KR_JUDGMENT_CLOSE
        # 당일 누적이다(런마다 더한다). `crossed`는 **진입 슬롯 ≠ 청산 슬롯**인 몫 —
        # 이 값을 따로 안 남기면 전환일 손익이 어느 슬롯 것인지 사후에 알 수 없다.
        row["realized"] = round(row.get("realized", 0) + self._pending["realized"])
        row["realized_crossed"] = round(row.get("realized_crossed", 0)
                                        + self._pending["crossed"])
        self._pending = {"realized": 0.0, "crossed": 0.0}
        # **경계 재고** = 오늘 슬롯이 고르지 않은 보유분의 원가(진입 슬롯이 다르거나
        # 모르는 것). 2026-12-08 실측에서 심10과 standalone 심4-1의 성과 갭 108.5bp
        # 중 114.8bp가 이 재고 하나로 설명됐다 — 종목 선택은 자카드 1.00으로 완전히
        # 같았고, 다른 것은 경계 재고와 수량뿐이었다. 그래서 전략을 다시 구현하는
        # 섀도가 아니라 **이 두 숫자**가 비교를 가능하게 만든다.
        pf = self.state.get("portfolio") or {}
        row["boundary_cost"] = round(sum(
            (it.get("quantity") or 0) * (it.get("avg_price") or 0)
            for it in pf.values() if it.get("entry_slot") != slot))
        # 사이징 정규화용. nav가 0이면 비율이 없다 — 0으로 채우지 않는다.
        row["deployed_pct"] = (round(self.state.get("invested", 0) / nav * 100, 1)
                               if nav > 0 else None)
        if len(log) > 200:
            self.state["regime_log"] = log[-200:]

    def run(self, candidates, current_prices=None):
        current_prices = current_prices or {}
        # 탈락 사유 장부. 2026-12-07까지 심10은 이걸 만들지도, 하위 전략에
        # 넘기지도 않았다 — 하위 전략의 결정 함수는 셋 다 `funnel` 인자를
        # 이미 갖고 있었는데 심10만 안 넘겼고, 그래서 `decisions_*.csv`에
        # 심10 행이 **0건**이었다(같은 기간 매수는 28건). 깔때기가 비면
        # "조건 미달"과 "안 돌았다"가 같은 모양이 된다.
        funnel: list = []
        self._pending = {"realized": 0.0, "crossed": 0.0}
        regime, bull_score = self._read_regime()
        # 라우팅 축. 전일 확정값이라 심5·Sim14와 같고 룩어헤드가 없다. 장중
        # `regime6`는 안 본다(10시 이후 오늘 판정이 섞여 백테스트와 다른 게이트가 된다).
        regime6 = read_regime6_confirmed(self.data_dir)
        # **3단계 변환 실패도 판단 불가다.** 2026-12-10 분기를 뒤집으면서 생긴
        # 함정: 전에는 `else`가 현금(청산)이라 모르는 라벨이 와도 안전한 쪽으로
        # 떨어졌는데, 이제 `else`가 단타(매수)다. 모르는 라벨로 **사게 된다**.
        route3 = to_regime3(regime6)
        self.update_peak_prices(current_prices)
        if regime is None or regime6 is None or route3 is None:
            # 판단 불가 — 하위 전략을 돌리지 않고 다음 사이클을 기다린다.
            # 귀속 태그(active_regime·active_slot)도 덮어쓰지 않는다: 지어낸
            # 국면에 손익이 붙는다.
            # 국면을 못 읽어 **안 돌린 것**과 심이 **안 돈 것**을 가른다.
            # 이 구분이 없으면 로그의 침묵이 두 가지를 뜻한다.
            for s in candidates or []:
                if (s or {}).get('code'):
                    funnel.append({'code': s['code'], 'reason': 'no_regime'})
            log_funnel('오케스트레이터', candidates, funnel, [])
            self.save_state(current_prices)
            return self.calculate_stats(current_prices)
        # 3단계·bull_score는 라우팅에서 빠졌지만 대시보드·리포트가 읽으므로 계속 남긴다.
        self.state["active_regime"] = regime
        self.state["active_bull_score"] = round(bull_score, 1)

        if route3 == "SIDEWAYS":
            # 횡보계: 현금 대기 — 신규 진입 없음, 보유분 전량 청산(10-01 결정을 이 축으로).
            # 2026-12-10 재측정에서도 유지: 그 22일에 9개 심 전부 음수였고 시장이
            # −1.62%라 현금이 가장 좋았다. 유일하게 양수가 아닌 칸(급락 5분위 1일
            # 보유 +0.154%)조차 왕복 비용 0.21%에 미달한다.
            slot = "cash"
            orders = decide_bear_cash(self._view(current_prices), current_prices)
            # 현금 대기는 **안 산 이유**다. 비워 두면 log_funnel이
            # "후보 N인데 탈락 기록이 없다"를 찍고, 그 경고는 정상 상황에
            # 상시 뜨게 되어 아무도 안 보게 된다.
            for s in candidates or []:
                if (s or {}).get('code'):
                    funnel.append({'code': s['code'], 'reason': 'cash_regime'})
        else:
            # 상승계·하락계 모두 단타. 전략은 하나고 **슬롯 이름만 가른다** —
            # 국면별 귀속(regime_log.slot·slot_pnl)이 이 이름 하나에 걸려 있다.
            slot = "daytrade" if route3 == "BULL" else "bear_daytrade"
            orders = decide_bull_daytrade(self._view(current_prices), candidates,
                                          current_prices, funnel)
        # 원장 귀속 태그는 이 값을 읽는다(program_trader._resolve_active_tag).
        self.state["active_slot"] = slot

        before = set(self.state.get("portfolio") or {})
        self._apply(orders, current_prices)
        self._stamp_entry_slots(slot, before)
        # 라벨에 심10을 박는다 — 하위 전략 라벨로 남기면 심10의 결정이 심4-1·
        # 심5 행에 섞여 귀속이 깨진다(두 심은 자기 후보로 따로 돈다).
        log_funnel(f'오케스트레이터/{slot}', candidates, funnel, orders, regime=regime6)
        self._log_regime(regime, bull_score, regime6, slot)
        self.save_state(current_prices)
        return self.calculate_stats(current_prices)
