import { US_SIM_REGISTRY } from './us-sim-registry.generated.ts';
import { buildResetState, TRADE_CSV_HEADER as RESET_CSV_HEADER } from './sim-registry.generated.ts';
import { buildResetEpoch } from './sim-reset-targets.ts';

export interface ResetTarget { id: string; stateFile: string; csvFile: string; }

export const US_RESET_TARGETS: ResetTarget[] = US_SIM_REGISTRY.map((s) => ({
  id: s.uiKey, stateFile: s.stateFile, csvFile: s.csvFile,
}));

export { buildResetState, RESET_CSV_HEADER };

// 리셋 표지. 국내와 **다른 파일**이다 — 공유하면 한 런 창에 국내·미국 리셋이
// 연달아 올 때 마커가 마지막 것만 기억해 앞 시장이 보호를 잃는다.
//
// 2026-09-17 국내에서 터진 모양: 14:04 리셋을 14:06 배포가 런 시작 시점 사본으로
// 덮어 14개 심 중 10개가 리셋 전 값으로 돌아갔다. 국내는 그 뒤 두 겹이 생겼는데
// 미국에는 2026-12-02까지 그 보호가 전무했다.
//
// 이름이 `scripts/us_db_data_files.py`의 `US_RESET_EPOCH_FILE`과 같아야 한다 —
// 한쪽만 바꾸면 리셋은 표지를 쓰고 가드는 다른 파일을 본다(오류 없이 보호만
// 사라진다). tests/test_reset_epoch_guard.py가 두 상수를 묶는다.
export const US_RESET_EPOCH_FILE = 'us_sim_reset_epoch.json';

// 표지 shape은 국내와 같다 — 가드가 한 구현이므로 두 벌로 적지 않는다.
export { buildResetEpoch };

export function validateUsCash(cash: unknown): { ok: true; value: number } | { ok: false; error: string } {
  if (typeof cash !== 'number' || !Number.isInteger(cash)) {
    return { ok: false, error: '예수금은 정수여야 합니다' };
  }
  if (cash < 1_000 || cash > 500_000) {
    return { ok: false, error: '예수금은 $1,000 ~ $500,000 사이여야 합니다' };
  }
  return { ok: true, value: cash };
}
