'use client';

import { Suspense, useState, useEffect, useRef, useCallback } from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useDisclosure, useMediaQuery, useInterval } from '@mantine/hooks';
import { useSearchParams } from 'next/navigation';
import {
    Container, Title, Text, Paper, Group, Stack, SimpleGrid,
    Badge, Button, TextInput, NumberInput,
    Select, Switch, Notification, LoadingOverlay, Modal, PinInput, Affix, Transition, Box, Divider, Alert
} from '@mantine/core';
import { 
    IconCoin, IconChartBar, IconActivity, IconCheck, IconX,
    IconAlertTriangle, IconSearch, IconAdjustments, IconRefresh, 
    IconTimeline, IconAlertCircle, IconTrash, IconPlayerPlay, 
    IconDeviceMobile, IconHistory, IconChevronUp, IconChevronDown, IconPlus, IconDna 
} from '@tabler/icons-react';
import axios from 'axios';
import { signOut } from 'next-auth/react';
import { buildPriceMap, summarizeAccount, summarizeProgram, summarizeTurnExits, summarizeToday, type TurnExitsSummary } from '@/lib/real-account-summary';
import { isExitsBasis } from '@/lib/program-turn';
import { SIM_REGISTRY, SIM_INITIAL_CASH } from '@/lib/sim-registry.generated';
import PortfolioTable from './PortfolioTable';
import TradeHistoryTable from './TradeHistoryTable';
import SimulationSection from '../components/SimulationSection';
import { useProgramTrading } from './useProgramTrading';
// [V8.9.9.22] 차트 라이브러리 SSR 충돌 방지를 위한 동적 임포트 적용
const StrategyRadarChart = dynamic(() => import('../components/StrategyRadarChart'), { 
    ssr: false,
    loading: () => <div style={{ height: 350, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>차트 로딩 중...</div>
});

interface Holding {
    name: string;
    qty: number;
    price: number;
    avg_price: number;
    pl_rate: number;
    pl_amount: number;
    code: string;
}

interface BalanceData {
    deposit?: number;   // 못 구하면 없다(0이 아니다) — kis-api.ts의 PortfolioData와 같은 규칙
    deposit_d2?: number;
    total_asset: number;
    holdings: Holding[];
    error?: string;
    sync_status?: string;
}

interface StockItem {
    code: string;
    name: string;
}

function TradeContent() {
    const [balance, setBalance] = useState<BalanceData | null>(null);
    const [stocks, setStocks] = useState<StockItem[]>([]);
    const [loading, setLoading] = useState(false);
    const [orderLoading, setOrderLoading] = useState(false);
    const [notification, setNotification] = useState<{ title: string, msg: string, color: string } | null>(null);
    const [geminiBalance, setGeminiBalance] = useState<any>(null);
    const [geminiLoading, setGeminiLoading] = useState(false);

    // Order Form
    const [orderType, setOrderType] = useState<string | null>('buy');
    const [code, setCode] = useState('');
    const [qty, setQty] = useState<number | string>(1);
    const [price, setPrice] = useState<number | string>(0);

    // Security (PIN)
    const [pinModalOpen, setPinModalOpen] = useState(false);
    const [pin, setPin] = useState('');
    const [pendingOrder, setPendingOrder] = useState(false);
    const [history, setHistory] = useState<any[]>([]);
    const [historyLoading, setHistoryLoading] = useState(false);
    // 체결 내역 조회의 성공 여부와 실제 조회 창. 실패(ok=false)와 '매매 없음'을 가르는 근거다.
    const [historyReal, setHistoryReal] = useState<{ ok: boolean; from: string; to: string } | null>(null);
    // 마지막으로 끝난 조회가 쓴 시작일(undefined = 아직 한 번도 안 끝남). 현재 필요한 창과 다르면 '받는 중'이다.
    const [historyFetchedFrom, setHistoryFetchedFrom] = useState<string | null | undefined>(undefined);
    
    // AI Reason Modal
    const [reasonModalOpen, setReasonModalOpen] = useState(false);
    const [selectedReason, setSelectedReason] = useState({ title: '', content: '' });

    // Multi-select for Portfolio
    const [selectedCodes, setSelectedCodes] = useState<string[]>([]);
    const [bulkOrderPending, setBulkOrderPending] = useState(false);

    // 시뮬레이터 리셋
    const [resetCash, setResetCash] = useState<number | ''>(SIM_INITIAL_CASH);
    const [resetConfirmOpen, setResetConfirmOpen] = useState(false);
    const [resetBusy, setResetBusy] = useState(false);

    const pinContainerRef = useRef<HTMLDivElement>(null);
    const searchParams = useSearchParams();

    const showNotify = useCallback((title: string, msg: string, color: string) => {
        setNotification({ title, msg, color });
        setTimeout(() => setNotification(null), 5000);
    }, []);

    // 프로그램 매매(실거래 문)는 상태 14개를 훅이 들고 있다. 이름은 그대로라 JSX는 모른다.
    const {
        programEnabled, programSim, setProgramSim,
        programBudget, setProgramBudget, programConfirmedBudget,
        programSims, programValid, programBusy,
        programPinOpen, setProgramPinOpen, programPin, setProgramPin,
        programPositions, programLedgerOk, programRealizedPnl,
        programTurn, programLastTurn, programUnreconciled,
        programTurnHistory,
        submitProgram, onToggleProgram,
    } = useProgramTrading(showNotify);

    const fetchBalance = useCallback(async (retryCount = 0, silent = false) => {
        if (typeof window === 'undefined') return;
        if (!silent) setLoading(true);
        try {
            const res = await fetch(`/api/portfolio/real?v=57&cb=${Date.now()}`);
            const data = await res.json().catch(() => ({ error: '서버 응답이 JSON이 아닙니다.' }));
            setBalance(data);
            if (data.error && !silent) showNotify('API Error', data.error, 'red');
        } catch (error: any) {
            if (retryCount < 1) setTimeout(() => fetchBalance(retryCount + 1, silent), 2000);
            else if (!silent) showNotify('Fetch Error', '실시간 계좌 정보를 가져오지 못했습니다.', 'red');
        } finally {
            if (!silent) setLoading(false);
        }
    }, [showNotify]);

    const fetchSimulationStats = useCallback(async () => {
        if (typeof window === 'undefined') return;
        setGeminiLoading(true);
        try {
            const res = await fetch(`/api/simulation/stats?v=86&cb=${Date.now()}`);
            const data = await res.json();
            setGeminiBalance(data);
        } catch (e) {
            console.error(e);
        } finally {
            setGeminiLoading(false);
        }
    }, []);

    // 조회 창의 시작 = 진행 중 턴의 시작일, 없으면 직전 턴의 시작일. 직전 턴까지 보는 이유:
    // OFF를 누르는 순간 동결된 턴이 창 밖으로 떨어지면 곧바로 측정 불가가 된다.
    // 둘 다 없을 때만 서버 기본 창을 쓴다.
    const turnStartedAt = programTurn?.started_at ?? programLastTurn?.started_at ?? null;
    const historyFrom = turnStartedAt ? turnStartedAt.slice(0, 10).replace(/-/g, '') : null;

    // 늦게 끝난 옛 요청이 최신 응답을 덮지 않게 한다. 호출부(주문 후·일괄 매도 후·새로고침·턴 변경)가
    // 클로저에 묶인 옛 historyFrom을 쓰지 않도록 시작일도 ref로 읽는다.
    const historyFromRef = useRef<string | null>(historyFrom);
    historyFromRef.current = historyFrom;
    const historySeq = useRef(0);

    const fetchHistory = useCallback(async () => {
        if (typeof window === 'undefined') return;
        const seq = ++historySeq.current;
        const from = historyFromRef.current;
        setHistoryLoading(true);
        try {
            const q = from && /^\d{8}$/.test(from) ? `&from=${from}` : '';
            const res = await fetch(`/api/trade/history?cb=${Date.now()}${q}`);
            const data = await res.json();
            if (seq !== historySeq.current) return;
            if (data.success) {
                setHistory(data.data);
                setHistoryReal(data.real ?? null);
            } else {
                setHistoryReal(null);
            }
            setHistoryFetchedFrom(from);
        } catch (e) {
            console.error(e);
            if (seq !== historySeq.current) return;
            setHistoryReal(null);
            setHistoryFetchedFrom(from);
        } finally {
            if (seq === historySeq.current) setHistoryLoading(false);
        }
    }, []);

    const fetchStocks = useCallback(async () => {
        if (typeof window === 'undefined') return;
        try {
            const res = await axios.get('/api/stocks/list');
            if (res.data.stocks) setStocks(res.data.stocks);
        } catch (error) {}
    }, []);

    useEffect(() => {
        if (typeof window === 'undefined') return;
        fetchBalance();
        fetchStocks();
        fetchSimulationStats();
        const codeParam = searchParams.get('code');
        if (codeParam) setCode(codeParam);
    }, [searchParams, fetchBalance, fetchStocks, fetchSimulationStats]);

    // 조회 창이 턴 시작일에 달려 있어 턴이 바뀌면 다시 가져온다(첫 로드 포함).
    useEffect(() => { fetchHistory(); }, [fetchHistory, historyFrom]);

    // [V8.9.9.17] PIN 모달 오픈 시 강제 포커스 보강 (다단계 시도)
    useEffect(() => {
        if (pinModalOpen) {
            const focusInput = () => {
                const el = document.querySelector('input[type="password"]') as HTMLInputElement || 
                           document.getElementById('pin-input-0') as HTMLInputElement;
                if (el) {
                    el.focus();
                    return true;
                }
                return false;
            };

            // 1차: 즉시 시도
            focusInput();
            
            // 2차: 애니메이션 종료 시점(250ms)에 다시 시도
            const timer = setTimeout(focusInput, 250);
            return () => clearTimeout(timer);
        }
    }, [pinModalOpen]);

    const balancePoller = useInterval(() => fetchBalance(0, true), 30000);
    useEffect(() => {
        balancePoller.start();
        return () => balancePoller.stop();
    }, [balancePoller]);

    const handleOrder = async () => {
        if (!code || !qty) {
            showNotify('Error', '종목과 수량을 입력하세요.', 'red');
            return;
        }
        setPendingOrder(true);
        setPin('');
        setPinModalOpen(true);
    };

    const confirmOrder = async () => {
        if (!pendingOrder) return;
        setPinModalOpen(false);
        setOrderLoading(true);
        try {
            const res = await axios.post('/api/trade/order', { code, qty, price, side: orderType, pin });
            if (res.data.success) {
                showNotify('성공', '주문 완료', 'green');
                fetchBalance();
                fetchHistory();
            } else {
                showNotify('실패', res.data.error, 'red');
            }
        } catch (error: any) {
            showNotify('Error', error.response?.data?.error || error.message, 'red');
        } finally {
            setOrderLoading(false);
            setPendingOrder(false);
        }
    };

    const handleBulkOrder = () => {
        if (selectedCodes.length === 0) {
            showNotify('Error', '매도할 종목을 선택하세요.', 'red');
            return;
        }
        setBulkOrderPending(true);
        setPinModalOpen(true);
    };

    const confirmBulkOrder = async () => {
        if (!bulkOrderPending || !balance) return;
        setPinModalOpen(false);
        setOrderLoading(true);

        let successCount = 0;
        let failCount = 0;

        for (const targetCode of selectedCodes) {
            const holding = balance.holdings.find(h => h.code === targetCode);
            if (!holding) continue;

            try {
                const payload: any = {
                    code: targetCode,
                    qty: holding.qty,
                    price: 0, // 시장가 전량 매도
                    side: 'sell',
                    pin
                };

                const res = await axios.post('/api/trade/order', payload);
                if (res.data.success) successCount++;
                else failCount++;
            } catch (e) {
                failCount++;
            }
        }

        showNotify('일괄 처리 결과', `성공: ${successCount}, 실패: ${failCount}`, failCount > 0 ? 'orange' : 'green');
        setSelectedCodes([]);
        fetchBalance();
        fetchHistory();
        setOrderLoading(false);
        setBulkOrderPending(false);
    };

    const handleReset = async () => {
        if (typeof resetCash !== 'number' || !Number.isInteger(resetCash) || resetCash < 100000 || resetCash > 1000000000) {
            showNotify('리셋 불가', '예수금은 10만 ~ 10억 사이 정수여야 합니다.', 'red');
            setResetConfirmOpen(false);
            return;
        }
        setResetBusy(true);
        try {
            const res = await fetch('/api/simulation/reset', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ cash: resetCash }),
            });
            const data = await res.json();
            if (!res.ok || !data.success) throw new Error(data.error || `HTTP ${res.status}`);
            showNotify('리셋 완료', `${data.sims.length}개 시뮬레이터를 ${resetCash.toLocaleString()}원으로 초기화했습니다. 대시보드 반영까지 잠시 걸릴 수 있습니다.`, 'green');
        } catch (e: any) {
            showNotify('리셋 실패', e?.message ?? String(e), 'red');
        } finally {
            setResetBusy(false);
            setResetConfirmOpen(false);
        }
    };

    // --- Helper UI Renderers ---

    // 표에서 올라오는 조작 셋. 표 컴포넌트는 상태를 모르고 이 셋만 부른다.
    const toggleSelectedCode = (code: string, checked: boolean) => {
        setSelectedCodes(prev => checked ? [...prev, code] : prev.filter(c => c !== code));
    };
    const pickCode = (code: string, name: string) => {
        setCode(code);
        showNotify('Info', `${name} 종목이 선택되었습니다.`, 'blue');
    };
    const showReason = (title: string, content: string) => {
        setSelectedReason({ title, content });
        setReasonModalOpen(true);
    };

    function renderRealPortfolioSection() {
        // 숫자는 전부 lib이 만든다(테스트 있음). 여기는 배치만 한다.
        const { deposit, holdings, totalEval, totalPL, roiPct } = summarizeAccount(balance);
        // 파이썬 `program_trader.py:1169`와 같은 판정(`isinstance(int) and > 0`).
        // 0이나 결손이면 null → 머리값이 D+0으로 떨어진다.
        const rawD2 = balance?.deposit_d2;
        const d2Deposit = typeof rawD2 === 'number' && Number.isFinite(rawD2) && rawD2 > 0 ? rawD2 : null;
        const priceMap = buildPriceMap(balance?.holdings);
        const program = summarizeProgram({ positions: programPositions, prices: priceMap });
        // 턴 수치는 확정 청산만 센다 — 진행 중이면 원장 turn, 아니면 동결된 직전 턴의 신원
        // (id·시각·scope·원금)으로 화면이 체결 내역에서 다시 센다. 직전 턴의 pnl은 보지 않는다
        // (새 기준 항목의 pnl은 null이라 측정 실패로 오독된다).
        const historyOk = historyReal?.ok === true;
        // 아직 안 받았거나 필요한 창으로 다시 받는 중 — 실패가 아니다. 실패 문구를 지어내지 않는다.
        const historyPending = historyFetchedFrom === undefined || historyFetchedFrom !== historyFrom;
        const windowFrom = historyReal?.from ?? null;
        const turnSrc = programTurn ?? programLastTurn;
        const turnIsLive = programEnabled && !!programTurn;
        const turnCapital = turnSrc?.capital ?? 0;
        const turnStartedAtStr: string | null = turnSrc?.started_at ?? null;
        // 동결된 직전 턴이 옛 기준이면 그때 기록된 pnl을 보여 주되 '구 기준'으로 구분한다.
        // (진행 중 턴에 scope가 없으면 no_scope가 맞다 — basis 역산은 처분분이 빠진 거짓이다.)
        const legacyLast = !programTurn && !!programLastTurn && !isExitsBasis(programLastTurn);
        const legacyPnl = legacyLast ? (programLastTurn!.pnl ?? null) : null;
        const turn = legacyLast ? {
            has: true,
            pnl: legacyPnl,
            ratePct: legacyPnl !== null && turnCapital > 0 ? (legacyPnl / turnCapital) * 100 : null,
            measurable: legacyPnl !== null && turnCapital > 0,
            exitCount: 0, pendingCount: 0, reason: null as TurnExitsSummary['reason'],
        } : {
            has: !!turnSrc,
            ...summarizeTurnExits({
                history, historyOk, windowFrom,
                scope: turnSrc?.scope ?? null,
                startedAt: turnStartedAtStr,
                endedAt: programTurn ? null : (programLastTurn?.ended_at ?? null),
                capital: turnCapital,
            }),
        };
        const exitsReasonText = (r: TurnExitsSummary): string | null => {
            switch (r.reason) {
                case 'no_scope': return '턴을 껐다 켜면 집계가 시작됩니다';
                case 'fetch_failed': return '체결 내역을 조회하지 못했습니다';
                case 'window_short': return '조회 창이 턴을 덮지 못합니다';
                case 'boundary': return '같은 날 두 턴이 같은 종목을 팔아 귀속을 특정할 수 없습니다';
                case 'pending_roi': return `정산 대기 ${r.pendingCount}건`;
                case 'no_capital': return '원금을 알 수 없습니다';
                default: return null;
            }
        };

        // 오늘은 턴과 다른 축이다 — 턴은 ON할 때마다 새로 열려서, 하루 중간에 심을
        // 바꾸면 그 전에 번 돈이 화면에서 사라진다. 날짜는 KST로 만든다(`sv-SE`는
        // ISO 형식 `YYYY-MM-DD`를 준다). 기록의 시각은 KIS 주문일시라 한국 시각이다.
        const todayKst = new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Seoul' });
        const today = summarizeToday({
            history,
            realizedPnl: programRealizedPnl,
            budget: programConfirmedBudget,
            ledgerOk: programLedgerOk,
            today: todayKst,
        });
        // summarizeToday는 history만 봐서 조회 실패를 '오늘 매매 없음(0원)'과 못 가른다 — real.ok로 막는다.
        const todayMeasurable = historyOk && today.measurable;
        const loadingText = '측정 중…';

        return (
            <Stack gap="md">
                <Paper p="md" withBorder radius="md" style={{ position: 'relative' }}>
                    <LoadingOverlay visible={loading} zIndex={10} overlayProps={{ radius: 'sm', blur: 2 }} />
                    <Group justify="space-between" mb="sm">
                        <Title order={4}><IconCoin size={20} style={{ marginBottom: -4, marginRight: 8 }}/>실전 계좌 (Main KIS)</Title>
                        <Group gap="xs">
                            <Badge color="blue" variant="light">Real-Time</Badge>
                            <Button variant="subtle" size="xs" leftSection={<IconRefresh size={14}/>} onClick={() => fetchBalance()}>새로고침</Button>
                        </Group>
                    </Group>
                    {/* 프로그램 매매: ON 시 선택 심이 실계좌를 자동 운용 / OFF 시 수동만 */}
                    <Group gap="sm" align="flex-end" mb="sm" wrap="wrap" p={8}
                        style={{ borderRadius: 8, background: programEnabled ? 'var(--mantine-color-red-0)' : 'var(--mantine-color-gray-0)' }}>
                        <Switch
                            checked={programEnabled}
                            onChange={(e) => onToggleProgram(e.currentTarget.checked)}
                            disabled={programBusy}
                            color="red" size="md"
                            label={<Text size="sm" fw={700}>프로그램 매매 {programEnabled ? 'ON' : 'OFF'}</Text>}
                        />
                        <Select
                            label="프로그램 선택" size="xs" w={210} searchable
                            placeholder={programSims.length ? '매매 심 선택' : '목록 로딩...'}
                            data={programSims.map(s => ({ value: s.id, label: s.name }))}
                            value={programSim}
                            onChange={setProgramSim}
                            disabled={programEnabled || programBusy}
                        />
                        <NumberInput
                            label="프로그램 예산(원)" size="xs" w={160}
                            placeholder="예: 1000000"
                            value={programBudget}
                            onChange={(v) => setProgramBudget(typeof v === 'number' ? v : '')}
                            onBlur={() => { if (programEnabled) return; }}
                            disabled={programEnabled || programBusy}
                            min={0} step={100000} thousandSeparator=","
                        />
                        {programEnabled && !programValid && (
                            <Badge color="red" variant="filled">선택 심이 목록에서 사라짐 — 파이프라인 자동 OFF</Badge>
                        )}
                        {programEnabled && programValid && (
                            <Text size="xs" c="red" fw={700}>● 실계좌 자동 운용 중</Text>
                        )}
                    </Group>
                    {/* 계좌 실제 현황(한투 잔고 그대로) — 프로그램 지표와 같은 4칸 격자를 써서 열이 세로로 정렬된다 */}
                    <Divider mb="sm" label="계좌 실제 현황" labelPosition="left" />
                    <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="md" mb="md">
                        <Stack gap={2}>
                            <Text size="xs" c="dimmed">예수금 (잔고)</Text>
                            <Text fw={700} size="lg">
                                {/* D+2를 머리값으로 쓴다 — program_trader가 사이징에 쓰는 값과
                                    같아야 화면과 주문 근거가 어긋나지 않는다(:1169).
                                    `?? deposit`이 아니라 `> 0`인 이유는 **파이썬과 같은
                                    판정이기 때문**이다: `program_trader.py:1169`가
                                    `isinstance(_d2, int) and _d2 > 0`으로 재고 아니면
                                    D+0으로 떨어진다. 여기서 `??`를 쓰면 D+2가 실제로 0일 때
                                    화면만 0원을 머리값에 올려 사이징 근거와 갈린다.

                                    2026-12-04: **둘 다 없을 때 '0 원'을 찍던 것을 고쳤다.**
                                    `deposit`이 `number | null`이 되어 조회 실패가 여기까지
                                    올라온다. 세 갈래다 — D+2 있음 / D+0만 있음 / 측정 불가.
                                    가운데를 0으로 접으면 '계좌를 비웠다'와 '못 물어봤다'가
                                    같은 화면이 된다([[unknown-vs-zero-in-ui]]). */}
                                {d2Deposit !== null
                                    ? `${d2Deposit.toLocaleString()} 원`
                                    : deposit !== null
                                        ? `${deposit.toLocaleString()} 원`
                                        : '측정 불가'}
                                {d2Deposit !== null && (
                                    <Text span size="sm" c="dimmed" fw={400}>
                                        {' '}(D+0 {deposit !== null ? `${deposit.toLocaleString()} 원` : '측정 불가'})
                                    </Text>
                                )}
                            </Text>
                        </Stack>
                        <Stack gap={2}>
                            <Text size="xs" c="dimmed">총 자산수익률</Text>
                            {roiPct === null ? (
                                <Text fw={800} size="lg" c="dimmed">측정 불가</Text>
                            ) : (
                                <Text fw={800} size="lg" c={totalPL >= 0 ? 'red' : 'blue'}>
                                    {totalPL >= 0 ? '+' : ''}{roiPct.toFixed(2)}%
                                </Text>
                            )}
                        </Stack>
                        <Stack gap={2}>
                            <Text size="xs" c="dimmed">총 평가손익</Text>
                            <Text fw={700} size="lg" c={totalPL >= 0 ? 'red' : 'blue'}>
                                {totalPL >= 0 ? '+' : ''}{(Number(totalPL) || 0).toLocaleString()} 원
                            </Text>
                        </Stack>
                        <Stack gap={2}>
                            <Text size="xs" c="dimmed">보유 종목 총액</Text>
                            <Text fw={700} size="lg">{Math.round(totalEval).toLocaleString()} 원</Text>
                        </Stack>
                    </SimpleGrid>
                    {(program.hasData || turn.has) && (
                        <>
                            <Divider mb="sm" labelPosition="left" label={
                                turnStartedAtStr
                                    ? `턴당 계좌 · 확정 청산 기준 · ${turnStartedAtStr.slice(5, 16).replace('T', ' ')} ~ ${turnIsLive ? '진행 중' : '종료'}`
                                    : '턴당 계좌 · 확정 청산 기준'
                            } />
                            {programUnreconciled.length > 0 && (
                                <Alert color="orange" variant="light" mb="md" title="누적 수익률이 실제와 어긋납니다">
                                    <Text size="sm">
                                        실계좌에서 사라졌지만 손익을 계상하지 못한 청산이 {programUnreconciled.length}건 있습니다.
                                        다음 매매 사이클이 한국투자증권 확정 실현손익으로 정산을 시도합니다 —
                                        정산되면 이 알림은 사라집니다. 그때까지 아래 누적 수치에는 이 금액이 빠져 있습니다.
                                    </Text>
                                    <Stack gap={2} mt={6}>
                                        {programUnreconciled.map((u, i) => (
                                            <Text key={`${u.code}-${u.date}-${i}`} size="xs" c="dimmed">
                                                {/* 날짜는 매도일이 아니라 '사라진 걸 알아챈 날'이다. 프로그램이
                                                    멈춰 있으면 둘이 벌어지므로(2026-11-06 매도 → 11-10 발견)
                                                    아는 만큼만 적는다 — 모르는 날짜를 확정해 보여주지 않는다. */}
                                                {u.since ? `${u.since} ~ ${u.detected_on ?? u.date} 사이` : `${u.date} 확인`} ·
                                                {' '}{u.name === u.code ? u.code : `${u.name}(${u.code})`} {u.quantity.toLocaleString()}주 ·
                                                매입원가 {Math.round(u.cost_basis).toLocaleString()}원 — 손익 미정산
                                            </Text>
                                        ))}
                                    </Stack>
                                </Alert>
                            )}
                            {/* 오늘 — 턴 그리드와 **일부러 다르게** 생겼다. 턴은 ON마다 리셋되므로
                                하루 중간에 심을 바꾸면 아래 턴 수치에서 오전 수익이 빠진다. */}
                            <Paper withBorder p="sm" mb="md" radius="md">
                                <Group justify="space-between" wrap="wrap" gap="xs">
                                    <Group gap={6}>
                                        <Text size="xs" c="dimmed">오늘 ({todayKst.slice(5)}) 확정 실현손익</Text>
                                        {todayMeasurable && today.sellCount > 0 && (
                                            <Badge size="xs" variant="light" color="gray">매도 {today.sellCount}건</Badge>
                                        )}
                                    </Group>
                                    {!todayMeasurable ? (
                                        <Group gap={6}>
                                            <Text fw={700} size="lg" c="dimmed">{historyPending ? loadingText : '측정 불가'}</Text>
                                            {historyPending ? null : !historyOk ? (
                                                <Text size="xs" c="dimmed">체결 내역을 조회하지 못했습니다</Text>
                                            ) : today.missingRoi.length > 0 && (
                                                <Text size="xs" c="dimmed">
                                                    매도 {today.missingRoi.length}건의 확정 실현손익을 못 받았습니다
                                                </Text>
                                            )}
                                        </Group>
                                    ) : (
                                        <Group gap="sm">
                                            <Text fw={800} size="lg" c={today.pnl! >= 0 ? 'red' : 'blue'}>
                                                {today.pnl! >= 0 ? '+' : ''}{Math.round(today.pnl!).toLocaleString()} 원
                                            </Text>
                                            <Text fw={700} size="md" c={today.pnl! >= 0 ? 'red' : 'blue'}>
                                                ({today.pnl! >= 0 ? '+' : ''}{today.ratePct!.toFixed(2)}%)
                                            </Text>
                                        </Group>
                                    )}
                                </Group>
                                {/* 보유분 평가손익은 안 들어간다 — 전일 종가가 없어 지어내지 않는다. */}
                                <Text size="xs" c="dimmed" mt={4}>
                                    한국투자증권 확정 실현손익 기준 · 보유 중인 종목의 평가손익은 빠져 있습니다.
                                    오늘은 계좌 전체, 아래 턴은 턴 종목만 센다 — 턴은 ON마다 새로 시작하므로 두 값은 모집단이 다릅니다
                                </Text>
                            </Paper>
                            <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="md" mb="md">
                                <Stack gap={2}>
                                    <Text size="xs" c="dimmed">수익률</Text>
                                    {!turn.has ? (
                                        <Text size="sm" c="dimmed" mt={4}>턴 없음 — 껐다 켜면 시작</Text>
                                    ) : historyPending && !legacyLast ? (
                                        <Text fw={800} size="lg" c="dimmed">{loadingText}</Text>
                                    ) : !turn.measurable ? (
                                        <Text fw={800} size="lg" c="dimmed">측정 불가</Text>
                                    ) : (
                                        <>
                                            <Text fw={800} size="lg" c={turn.pnl! >= 0 ? 'red' : 'blue'}>
                                                {turn.pnl! >= 0 ? '+' : ''}{turn.ratePct!.toFixed(2)}%
                                            </Text>
                                            {legacyLast && <Text size="xs" c="dimmed">구 기준(미실현 포함)</Text>}
                                        </>
                                    )}
                                </Stack>
                                <Stack gap={2}>
                                    <Text size="xs" c="dimmed">확정 손익</Text>
                                    {turn.has && historyPending && !legacyLast ? (
                                        <Text fw={700} size="lg" c="dimmed">{loadingText}</Text>
                                    ) : turn.has && turn.measurable ? (
                                        <>
                                            <Text fw={700} size="lg" c={turn.pnl! >= 0 ? 'red' : 'blue'}>
                                                {turn.pnl! >= 0 ? '+' : ''}{Math.round(turn.pnl!).toLocaleString()} 원
                                            </Text>
                                            <Text size="xs" c="dimmed">
                                                {legacyLast ? '구 기준(미실현 포함)' : '한투 확정 실현손익 기준 (제비용 차감 후)'}
                                            </Text>
                                        </>
                                    ) : (
                                        <>
                                            <Text fw={700} size="lg" c="dimmed">측정 불가</Text>
                                            {turn.has && exitsReasonText(turn) && (
                                                <Text size="xs" c="dimmed">{exitsReasonText(turn)}</Text>
                                            )}
                                        </>
                                    )}
                                </Stack>
                                <Stack gap={2}>
                                    <Text size="xs" c="dimmed">미청산 보유액</Text>
                                    {programLedgerOk ? (
                                        <Text fw={700} size="lg">{Math.round(program.holdingsValue).toLocaleString()} 원</Text>
                                    ) : (
                                        <Text fw={700} size="lg" c="dimmed">측정 불가</Text>
                                    )}
                                    <Text size="xs" c="dimmed">아직 턴 수치에 안 들어감</Text>
                                </Stack>
                                <Stack gap={2}>
                                    <Text size="xs" c="dimmed">원금</Text>
                                    {turnCapital > 0 ? (
                                        <Text fw={700} size="lg">{Math.round(turnCapital).toLocaleString()} 원</Text>
                                    ) : (
                                        <Text fw={700} size="lg" c="dimmed">측정 불가</Text>
                                    )}
                                </Stack>
                            </SimpleGrid>
                        </>
                    )}
                    {programTurnHistory.length > 0 && (
                        <Stack gap={4} mb="md">
                            <Text size="xs" c="dimmed">지난 턴</Text>
                            {programTurnHistory.map((t) => {
                                // 새 기준 항목은 pnl이 null이라(턴 신원만 박제) 화면이 체결 내역에서 다시 센다.
                                // 창 밖의 옛 항목은 window_short로 떨어져 측정 불가 — 0으로 채우지 않는다.
                                const exits = isExitsBasis(t) ? summarizeTurnExits({
                                    history, historyOk, windowFrom,
                                    scope: t.scope ?? null,
                                    startedAt: t.started_at ?? null,
                                    endedAt: t.ended_at,
                                    capital: t.capital,
                                }) : null;
                                const pnl = exits ? exits.pnl : t.pnl;
                                const why = exits && !exits.measurable ? exitsReasonText(exits) : null;
                                return (
                                    <Text key={t.id} size="xs" c="dimmed">
                                        {(t.started_at ?? '?').slice(5, 16).replace('T', ' ')} ~ {t.ended_at.slice(5, 16).replace('T', ' ')}
                                        {' · 원금 '}{Math.round(t.capital).toLocaleString()}원
                                        {' · '}
                                        {exits && historyPending
                                            ? loadingText
                                            : pnl === null
                                            ? `측정 불가${why ? ` (${why})` : ''}`
                                            : `${pnl >= 0 ? '+' : ''}${Math.round(pnl).toLocaleString()}원 (${t.capital > 0 ? ((pnl / t.capital) * 100).toFixed(2) : '-'}%)`}
                                        {!exits && ' · 구 기준(미실현 포함)'}
                                    </Text>
                                );
                            })}
                        </Stack>
                    )}
                    <Divider mb="xs" label="보유 포트폴리오 (일괄 매도 가능)" labelPosition="center" />
                    <PortfolioTable
                        holdings={holdings}
                        isReal
                        maxHeight="calc(100vh - 320px)"
                        selectedCodes={selectedCodes}
                        onToggleCode={toggleSelectedCode}
                        onPickCode={pickCode}
                    />
                    {selectedCodes.length > 0 && (
                        <Group mt="md" grow>
                            <Button color="red" leftSection={<IconTrash size={16}/>} onClick={() => handleBulkOrder()}>
                                {selectedCodes.length}건 즉시 매도
                            </Button>
                        </Group>
                    )}
                </Paper>
                <Paper p="md" withBorder radius="md">
                    <Title order={5} mb="sm"><IconHistory size={18} style={{ marginBottom: -4, marginRight: 8 }}/>실거래 매매 히스토리</Title>
                    <TradeHistoryTable history={history} targetType="real" maxHeight={400} onShowReason={showReason} />
                </Paper>
            </Stack>
        );
    }

    function renderTrading() {
        // 예약 주문 UI는 2026-09 보안 검토로 제거했다. 2026-12-04에 뒷단까지 전부
        // 지웠다 — 라우트 둘(/api/trade/reservation · /api/trade/schedule),
        // trade_executor의 집행 루프, data/reservations.json 배선. 그 경로는 원장
        // 락·pending·realized_pnl을 하나도 거치지 않고 실주문을 냈다.
        // (QuickOrderModal.tsx의 같은 자리에 왜 지웠는지가 더 길게 적혀 있다.)
        return (
            <Paper p="md" withBorder radius="md">
                <Title order={4} mb="md">Place Order</Title>
                <div style={{ position: 'relative' }}>
                    <LoadingOverlay visible={orderLoading} zIndex={10} overlayProps={{ radius: 'sm', blur: 2 }} />
                    <Group mb="sm" grow>
                        <Button variant={orderType === 'buy' ? 'filled' : 'outline'} color="red" onClick={() => setOrderType('buy')}>BUY</Button>
                        <Button variant={orderType === 'sell' ? 'filled' : 'outline'} color="blue" onClick={() => setOrderType('sell')}>SELL</Button>
                    </Group>
                    <Stack gap="xs" mb="md">
                        <Select label="Stock" placeholder="종목 선택" searchable
                            data={stocks.map(s => ({ value: s.code, label: `${s.name} (${s.code})` }))}
                            value={code} onChange={(val) => setCode(val || '')} />
                        <NumberInput label="Quantity" min={1} value={qty} onChange={(val) => setQty(Number(val) || 1)} />
                        <NumberInput label="Price (0=Market)" min={0} value={price} onChange={(val) => setPrice(Number(val) || 0)} />
                    </Stack>
                    <Button fullWidth size="lg" onClick={() => handleOrder()} color={orderType === 'buy' ? 'red' : 'blue'}>주문 전송</Button>
                </div>
            </Paper>
        );
    }

    return (
        <Container fluid py="xl" px="xl">
            {notification && (
                <Notification title={notification.title} color={notification.color} onClose={() => setNotification(null)}
                    style={{ position: 'fixed', top: 20, right: 20, zIndex: 9999 }}>
                    {notification.msg}
                </Notification>
            )}
            <Modal opened={programPinOpen} onClose={() => setProgramPinOpen(false)} title="프로그램 매매 활성화 — PIN 확인" centered zIndex={2000}>
                <Stack>
                    <Text size="sm" c="dimmed">
                        선택 심 <b>{programSims.find(s => s.id === programSim)?.name ?? programSim}</b> 을(를) 예산{' '}
                        <b>{(Number(programBudget) || 0).toLocaleString()}원</b> 한도로 <b style={{ color: '#fa5252' }}>실계좌에서 자동 운용</b>합니다.
                        수동 보유분은 건드리지 않습니다. PIN을 입력하세요.
                    </Text>
                    <PinInput data-autofocus length={4} type="number" mask value={programPin} onChange={setProgramPin}
                        onComplete={() => submitProgram(true, programPin)} />
                    <Group justify="flex-end">
                        <Button variant="default" onClick={() => setProgramPinOpen(false)}>취소</Button>
                        <Button color="red" onClick={() => submitProgram(true, programPin)} disabled={programPin.length !== 4 || programBusy}>활성화</Button>
                    </Group>
                </Stack>
            </Modal>

            <Modal opened={pinModalOpen} onClose={() => setPinModalOpen(false)} title="Security PIN" centered zIndex={2000}>
                <Stack align="center" py="md" ref={pinContainerRef}>
                    <Text size="sm">보안 PIN 4자리를 입력하세요.</Text>
                    <PinInput id="pin-input" data-autofocus length={4} type="number" mask value={pin} onChange={setPin} onComplete={bulkOrderPending ? confirmBulkOrder : confirmOrder} />
                    <Group mt="md">
                        <Button variant="default" onClick={() => setPinModalOpen(false)}>취소</Button>
                        <Button color="blue" onClick={bulkOrderPending ? confirmBulkOrder : confirmOrder} disabled={pin.length !== 4}>확인</Button>
                    </Group>
                </Stack>
            </Modal>

            <Modal opened={resetConfirmOpen} onClose={() => setResetConfirmOpen(false)} title="정말 초기화할까요?" centered zIndex={2000}>
                <Stack>
                    <Text size="sm">
                        {/* 개수·이름을 손으로 적으면 심이 늘 때마다 거짓말이 된다.
                            실제로 "9개(Sim1~7, Sim10)"로 남아 12개를 지우고 있었다. */}
                        <b>{SIM_REGISTRY.length}개</b> 시뮬레이터를{' '}
                        <b>{typeof resetCash === 'number' ? resetCash.toLocaleString() : '-'}원</b>으로 초기화하고
                        모든 거래기록을 삭제합니다. <b style={{ color: '#fa5252' }}>되돌릴 수 없습니다.</b>
                    </Text>
                    <Text size="xs" c="dimmed">
                        {SIM_REGISTRY.map((s) => s.label).join(' · ')}
                    </Text>
                    <Group justify="flex-end">
                        <Button variant="default" onClick={() => setResetConfirmOpen(false)} disabled={resetBusy}>취소</Button>
                        <Button color="red" onClick={handleReset} disabled={resetBusy} loading={resetBusy}>초기화</Button>
                    </Group>
                </Stack>
            </Modal>
            <Group justify="space-between" mb="lg">
                <Group gap="sm">
                    <Title order={2}>국내 트레이딩</Title>
                </Group>
                <Group gap="xs">
                    <Badge color="pink" variant="filled">V8.7.2-UI</Badge>
                    <Button component={Link} href="/trade/us" size="sm" variant="light" color="blue">미국 트레이딩 →</Button>
                    <Button component="a" href="/research" size="sm" variant="light">Research</Button>
                    <Button color="gray" variant="subtle" size="sm" onClick={() => signOut({ callbackUrl: '/login' })}>Out</Button>
                </Group>
            </Group>
            <Stack gap="lg" mb="xl">
                <Group grow align="flex-start" gap="lg" style={{ flexWrap: 'wrap' }}>
                    <Stack gap="md" style={{ flex: 1, minWidth: '320px' }}>
                        {renderRealPortfolioSection()}
                    </Stack>
                    <Stack gap="md" style={{ flex: 1, minWidth: '320px' }}>
                        {renderTrading()}
                    </Stack>
                </Group>
                <Divider my="md" label="Simulation Analysis" labelPosition="center" />
                <SimulationSection
                    balances={geminiBalance}
                    history={history}
                    onRefresh={() => { fetchSimulationStats(); fetchHistory(); }}
                    onShowReason={showReason}
                    onPickCode={pickCode}
                    reset={{
                        cash: resetCash,
                        onCashChange: (v) => setResetCash(typeof v === 'number' ? v : ''),
                        busy: resetBusy,
                        onOpen: () => setResetConfirmOpen(true),
                    }}
                />
            </Stack>
            <Modal opened={reasonModalOpen} onClose={() => setReasonModalOpen(false)} title={selectedReason.title} size="lg">
                <Paper p="md" withBorder bg="gray.0">
                    <Text style={{ whiteSpace: 'pre-wrap' }} size="sm">{selectedReason.content}</Text>
                </Paper>
                <Group justify="flex-end" mt="md"><Button onClick={() => setReasonModalOpen(false)}>닫기</Button></Group>
            </Modal>
            <Box mt="xl">
                <StrategyRadarChart />
            </Box>
        </Container>
    );
}

// [V8.9.9.21] Deployment Re-trigger
export default function TradeClient() {
    return (
        <Suspense fallback={<LoadingOverlay visible />}>
            <TradeContent />
        </Suspense>
    );
}
