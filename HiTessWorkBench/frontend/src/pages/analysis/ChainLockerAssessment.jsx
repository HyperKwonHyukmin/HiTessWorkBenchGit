import React, { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
  AlertCircle, Anchor, BookOpen, Calculator, Download, Loader2, Maximize2, RotateCcw, Sigma, X,
} from 'lucide-react';
import { useAuth } from '../../contexts/AuthContext';
import SolverCredit from '../../components/ui/SolverCredit';
import { useNavigation } from '../../contexts/NavigationContext';
import { API_BASE_URL } from '../../config';
import { formatFixed as fmt } from '../../utils/formatting';
import AnalysisPageBanner from '../../components/analysis/AnalysisPageBanner';
import { downloadJson } from '../../utils/fileHelper';
import ReferenceFormulaTabs from '../../components/ui/ReferenceFormulaTabs';
import VerdictBadge from '../../components/ui/VerdictBadge';
import CalcInputField from '../../components/ui/CalcInputField';
import { VerdictHeader, KeyFigures } from '../../components/analysis/runFrame';
import { useDraftAutosave } from '../../hooks/useDraftAutosave';
import DraftAutosavePill from '../../components/platform/DraftAutosavePill';
import { ChainLockerFigure, BottomPanelFigure } from '../../components/analysis/chainLocker/ChainLockerFigures';
import ruleArrangement from '../../assets/images/ChainLocker_rule_arrangement.png';
import ruleScantlings from '../../assets/images/ChainLocker_rule_scantlings.png';
import ruleSafetyFactors from '../../assets/images/ChainLocker_rule_safety_factors.png';
import {
  DEFAULT_INPUT, FIELD_GROUPS, checkLimitText, failReasons, inputErrors, sanitizeDraftInputs, serverErrorText,
  toPayload, unitText,
} from '../../utils/chainLocker';

// 참조 그림(치수도)은 입력 카드 안에서 입력값과 함께 보이므로 여기에는 규칙과 수식만 둔다.
const INFO_TABS = [
  { key: 'rule', label: '규칙 근거', icon: BookOpen },
  { key: 'formula', label: '계산 수식', icon: Sigma },
];

// 아래 첨자 기호(t_wall, P_stat 등). 기호는 기울임, 첨자는 바로 세운다.
const Sym = ({ b, s }) => (
  <span className="whitespace-nowrap"><i className="font-semibold">{b}</i>{s && <sub className="text-[0.75em]">{s}</sub>}</span>
);

const RULE_IMAGES = [
  { src: ruleArrangement, label: '7.1 Arrangement (용적, 바닥 형상, Free depth)', ratio: 824 / 482 },
  { src: ruleScantlings, label: '7.2 Scantlings (부식 여유 2.0 mm, 최소 두께 5.0 mm)', ratio: 826 / 237 },
  { src: ruleSafetyFactors, label: 'Table 2 부분 안전계수 (Chain locker 줄)', ratio: 756 / 572 },
];

const FORMULAS = [
  { group: 'Chain Locker 치수', rows: [
    [<Sym b="S" />, '최소 용적', <>1.1 × d² × L / 100000</>, 'm³'],
    [<Sym b="D" />, '지름 범위', <>26 d ≤ D ≤ 32 d</>, 'm'],
    [<Sym b="A" />, '바닥 면적', <>π D² / 4</>, 'm²'],
    [<Sym b="h" />, '최소 높이', <>h ≥ S / A + 1.5</>, 'm'],
    [null, '용적 검사', <>A × h &gt; S</>, 'm³'],
  ] },
  { group: '설계 하중', rows: [
    [<Sym b="P" s="stat" />, '정하중', <>ρ g h</>, 'kPa'],
    [<Sym b="P" s="dyn" />, '동하중', <>P<sub>stat</sub> × a<sub>z</sub> (a<sub>z</sub> = 1.0 고정)</>, 'kPa'],
    [<Sym b="P" s="w" />, '벽 설계 하중', <>1.05 P<sub>stat</sub> + 1.25 P<sub>dyn</sub></>, 'kPa'],
    [<Sym b="P" s="b" />, '바닥 설계 하중', <>2.0 × W × (1 + a<sub>z</sub>) × g / A</>, 'kPa'],
  ] },
  { group: '필요 판 두께', rows: [
    [<Sym b="t" s="wall" />, '벽 두께', <>max( P<sub>w</sub> r / (0.9 σ<sub>y</sub> + P<sub>w</sub>) + 2 , 5 )</>, 'mm'],
    [<Sym b="α" s="p" />, '패널 형상 계수', <>1.2 − b / (2.1 a)</>, ''],
    [<Sym b="t" s="bot" />, '바닥 두께', <>max( 0.0158 α<sub>p</sub> b √(P<sub>b</sub> / (C<sub>a</sub> σ<sub>y</sub>)) + 2 , 5 )</>, 'mm'],
  ] },
];

const InputField = (props) => <CalcInputField size="sm" min={0} rangeHint={false} {...props} />;

function ImageLightbox({ image, onClose }) {
  useEffect(() => {
    if (!image) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [image, onClose]);
  if (!image) return null;
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={image.label}
      className="fixed inset-0 z-[300] flex flex-col items-center justify-center gap-3 bg-slate-900/85 p-6"
      onClick={onClose}
    >
      <img
        src={image.src}
        alt={image.label}
        className="max-h-[85vh] max-w-[95vw] rounded-lg bg-white object-contain p-4"
        onClick={(e) => e.stopPropagation()}
      />
      <div className="flex items-center gap-3 text-sm text-white">
        <span className="font-semibold">{image.label}</span>
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1 rounded-md border border-white/40 px-2.5 py-1 font-semibold hover:bg-white/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          <X size={14} aria-hidden="true" /> 닫기 (Esc)
        </button>
      </div>
    </div>
  );
}

function SectionCard({ title, caption, children }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      <div className="border-b border-slate-100 px-4 py-2.5">
        <h3 className="text-sm font-bold text-slate-900">{title}</h3>
      </div>
      {children}
      {caption && <p className="border-t border-slate-100 bg-slate-50 px-4 py-1.5 text-xs text-slate-600">{caption}</p>}
    </div>
  );
}

export default function ChainLockerAssessment() {
  const { employeeId } = useAuth();
  const { setCurrentMenu } = useNavigation();
  const [inputs, setInputs] = useState(DEFAULT_INPUT);
  const [result, setResult] = useState(null);
  const [calculatedKey, setCalculatedKey] = useState(null);
  const [error, setError] = useState(null);
  const [isLoading, setIsLoading] = useState(false);
  const [zoomImage, setZoomImage] = useState(null);
  const resultRef = useRef(null);
  const autosave = useDraftAutosave('chain-locker-assessment', inputs);

  const restoreDraft = () => autosave.restoreDraft((draft) => {
    setInputs(sanitizeDraftInputs(draft, DEFAULT_INPUT));
    setResult(null);
    setError(null);
  });

  const setField = (key) => (value) => setInputs(prev => ({ ...prev, [key]: value }));

  const errors = useMemo(() => {
    const msgs = inputErrors(inputs);
    const out = {};
    FIELD_GROUPS.forEach(g => g.fields.forEach(f => {
      if (msgs[f.key]) out[f.key] = { label: f.label, msg: msgs[f.key] };
    }));
    return out;
  }, [inputs]);
  const invalidLabels = Object.values(errors).map(e => e.label);
  const isValid = invalidLabels.length === 0;

  const payload = useMemo(() => toPayload(inputs), [inputs]);
  const payloadKey = JSON.stringify(payload);
  const isStale = result != null && calculatedKey !== payloadKey;
  const isDefault = JSON.stringify(inputs) === JSON.stringify(DEFAULT_INPUT);

  const handleCalculate = async () => {
    if (!isValid || isLoading) return;
    setIsLoading(true);
    setError(null);
    try {
      const res = await axios.post(`${API_BASE_URL}/api/chain-locker/calculate`, {
        ...payload,
        employee_id: employeeId || 'unknown',
      });
      setResult(res.data);
      setCalculatedKey(payloadKey);
      // 결과는 입력 카드 아래에 나온다 — 판정이 화면 밖에 머물지 않게 결과 쪽으로 옮긴다.
      requestAnimationFrame(() => {
        const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
        resultRef.current?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
      });
    } catch (e) {
      const detail = e.response?.data?.detail;
      setError(serverErrorText(detail)
        ?? (e.response ? `서버 오류(${e.response.status})로 계산하지 못했습니다. 잠시 뒤 다시 시도하세요.` : '서버에 연결하지 못했습니다. 네트워크와 서버 주소를 확인한 뒤 다시 계산하세요.'));
    } finally {
      setIsLoading(false);
    }
  };

  const checks = result?.checks || [];
  const passCount = checks.filter(c => c.ok).length;
  const passed = result?.verdict === 'OK';
  const dim = result?.dimension || {};
  const load = result?.load || {};
  const sc = result?.scantling || {};
  const warnings = result?.warnings || [];
  const constants = result?.constants || {};
  // 계산 전이나 입력이 바뀐 뒤에는 그림의 두께를 비운다(옛 결과를 새 치수 옆에 두지 않게).
  const figureResult = result && !isStale ? sc : {};

  const processRows = [
    ['S', <Sym b="S" />, '최소 용적', dim.min_volume_m3, 'm³', 3],
    ['A', <Sym b="A" />, '바닥 면적', dim.bottom_area_m2, 'm²', 3],
    ['Pstat', <Sym b="P" s="stat" />, '정하중', load.p_stat_kPa, 'kPa', 1],
    ['Pdyn', <Sym b="P" s="dyn" />, `동하중 (az = ${fmt(load.az, 2)})`, load.p_dyn_kPa, 'kPa', 1],
    ['Pw', <Sym b="P" s="w" />, '벽 설계 하중', load.p_wall_kPa, 'kPa', 1],
    ['Pb', <Sym b="P" s="b" />, '바닥 설계 하중', load.p_bottom_kPa, 'kPa', 1],
    ['sa', <Sym b="σ" s="allow" />, '벽 허용응력 (0.9 σy)', sc.sigma_allow_MPa, 'MPa', 1],
    ['ap', <Sym b="α" s="p" />, '패널 형상 계수', sc.alpha_p, '', 4],
  ];

  return (
    <div className="max-w-7xl mx-auto pb-16 animate-fade-in-up">
      <AnalysisPageBanner
        title="Chain Locker Assessment"
        subtitle="체인과 Chain Locker 치수를 넣으면 용적, 지름, 높이를 검사하고 벽과 바닥의 필요 판 두께를 계산합니다."
        icon={Anchor}
        guideTitle="[파라메트릭] Chain Locker Assessment"
        onBack={() => setCurrentMenu('Parametric Apps')}
        backLabel="Parametric Apps로 돌아가기"
        gradient="from-brand-blue via-emerald-900 to-emerald-700"
        iconClassName="text-emerald-300"
        subtitleClassName="text-emerald-200/80"
      />

      <div className="mb-3 flex justify-end">
        <DraftAutosavePill autosave={autosave} onRestore={restoreDraft} />
      </div>

      <ReferenceFormulaTabs title="규칙 근거 및 계산 수식" tabs={INFO_TABS} defaultTab="rule" defaultOpen={false}>
        {(activeInfoTab) => (activeInfoTab === 'rule' ? (
          <div className="space-y-3 p-5">
            <p className="text-xs text-slate-600">
              원본 계산서(Chain_Locker_Design, Simplified 시트)에 붙은 규칙 발췌입니다. 그림을 누르면 크게 봅니다.
            </p>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {RULE_IMAGES.map(image => (
                <figure key={image.src} className="min-w-0">
                  <button
                    type="button"
                    onClick={() => setZoomImage(image)}
                    className="group relative block w-full overflow-hidden rounded-lg border border-slate-200 bg-white p-2 transition-colors hover:border-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-blue/40"
                    aria-label={`${image.label} 크게 보기`}
                  >
                    <img
                      src={image.src}
                      alt={image.label}
                      decoding="async"
                      className="block h-auto w-full object-contain"
                      style={{ aspectRatio: image.ratio }}
                    />
                    <span className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-slate-900/70 px-2 py-1 text-xs font-semibold text-white opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
                      <Maximize2 size={12} aria-hidden="true" /> 크게 보기
                    </span>
                  </button>
                  <figcaption className="mt-1.5 text-center text-xs text-slate-600">{image.label}</figcaption>
                </figure>
              ))}
            </div>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 p-5 lg:grid-cols-3">
            {FORMULAS.map(block => (
              <div key={block.group}>
                <h4 className="mb-2 text-sm font-semibold text-slate-800">{block.group}</h4>
                <dl className="space-y-2 text-sm">
                  {block.rows.map(([sym, name, expr, unit]) => (
                    <div key={name} className="rounded-lg bg-slate-50 px-3 py-2">
                      <dt className="text-xs text-slate-600">
                        {sym && <span className="mr-1.5 text-slate-800">{sym}</span>}{name}{unit && ` [${unit}]`}
                      </dt>
                      <dd className="mt-0.5 text-[13px] tabular-nums text-slate-900">{expr}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
            <p className="text-xs leading-relaxed text-slate-600 lg:col-span-3">
              g = 9.81 m/s², σ<sub>y</sub> = 235 MPa, C<sub>a</sub> = 0.8, r = D / 2. 두께에는 부식 여유 2.0 mm 를 더하고 최소 5.0 mm 를 적용합니다(규칙 7.2.3, 7.2.4).
              부분 안전계수 1.05, 1.25 는 Table 2 의 Chain locker 값입니다.
            </p>
          </div>
        ))}
      </ReferenceFormulaTabs>

      {/* 입력 + 치수도: 치수를 바꾸면 오른쪽 그림의 숫자가 바로 바뀐다 */}
      <section className="rounded-2xl border border-slate-200 bg-white shadow-sm" aria-labelledby="cl-input-title">
        <header className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
          <h2 id="cl-input-title" className="text-base font-bold text-slate-900">입력</h2>
          <button
            type="button"
            onClick={() => setInputs(DEFAULT_INPUT)}
            disabled={isDefault}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-100 hover:text-slate-900 disabled:cursor-default disabled:text-slate-400 disabled:hover:bg-transparent"
          >
            <RotateCcw size={12} aria-hidden="true" /> 기본값으로
          </button>
        </header>

        <div className="grid grid-cols-1 gap-6 p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <form
            className="flex flex-col gap-5"
            onSubmit={(e) => { e.preventDefault(); handleCalculate(); }}
            noValidate
          >
            {FIELD_GROUPS.map((group, gi) => (
              <fieldset key={group.key} className={gi > 0 ? 'border-t border-slate-100 pt-4' : ''}>
                <legend className="pr-2 text-sm font-semibold text-slate-800">{group.title}</legend>
                {group.note && <p className="mt-0.5 text-xs text-slate-600">{group.note}</p>}
                <div className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-3">
                  {group.fields.map(f => (
                    <InputField
                      key={f.key}
                      label={f.label}
                      value={inputs[f.key]}
                      onChange={setField(f.key)}
                      unit={f.unit}
                      error={errors[f.key]?.msg}
                    />
                  ))}
                </div>
              </fieldset>
            ))}

            <div>
              <button
                type="submit"
                disabled={!isValid || isLoading}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-brand-blue py-3 text-sm font-bold text-white transition-colors hover:bg-[#003366] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-blue/40 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
              >
                {isLoading
                  ? <><Loader2 size={16} className="animate-spin" aria-hidden="true" /> 계산 중</>
                  : <><Calculator size={16} aria-hidden="true" /> {result ? '다시 계산' : '계산'}</>}
              </button>
              {!isValid && (
                <p className="mt-2 text-xs text-red-700" role="status">
                  입력값을 확인하세요: {invalidLabels.join(', ')}
                </p>
              )}
            </div>
          </form>

          <div className="rounded-xl bg-slate-50 p-4">
            <h3 className="text-sm font-semibold text-slate-800">치수도</h3>
            <p className="mt-0.5 text-xs text-slate-600">
              <span className="font-semibold text-emerald-700">초록</span> 입력 치수,{' '}
              <span className="font-semibold text-brand-blue">남색</span> 계산한 필요 두께(계산 뒤 표시)
            </p>
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-1 2xl:grid-cols-2">
              <figure className="min-w-0 rounded-lg border border-slate-200 bg-white p-2">
                <div className="mx-auto max-w-[280px]">
                  <ChainLockerFigure
                    diameter={inputs.locker_diameter_m}
                    height={inputs.locker_height_m}
                    tWall={figureResult.t_wall_mm}
                    tBottom={figureResult.t_bottom_mm}
                  />
                </div>
                <figcaption className="sr-only">Chain Locker 높이, 지름, 벽과 바닥 두께</figcaption>
              </figure>
              <figure className="min-w-0 rounded-lg border border-slate-200 bg-white p-2">
                <div className="mx-auto max-w-[280px]">
                  <BottomPanelFigure length={inputs.panel_length_mm} breadth={inputs.panel_breadth_mm} />
                </div>
                <figcaption className="text-center text-xs text-slate-600">바닥 판 패널 a (긴 변), b (짧은 변)</figcaption>
              </figure>
            </div>
          </div>
        </div>
      </section>

      {/* 결과 */}
      <section ref={resultRef} className="mt-6 scroll-mt-4 space-y-4" aria-label="결과" aria-busy={isLoading}>
        {!result && !error && (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-6 text-center text-sm text-slate-600">
            {isLoading ? (
              <span className="inline-flex items-center gap-2 font-semibold text-slate-700">
                <Loader2 size={16} className="animate-spin" aria-hidden="true" /> 계산하는 중입니다
              </span>
            ) : (
              <>계산을 누르면 지름, 높이, 용적 판정과 벽, 바닥의 필요 판 두께가 여기에 나옵니다.</>
            )}
          </div>
        )}

        {error && (
          <div className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3.5" role="alert">
            <AlertCircle size={20} className="mt-0.5 shrink-0 text-red-600" aria-hidden="true" />
            <div className="min-w-0">
              <p className="font-bold text-red-800">계산하지 못했습니다</p>
              <p className="mt-0.5 break-words text-sm text-red-900">{error}</p>
            </div>
          </div>
        )}

        {result && (
          <>
            {isStale && (
              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-sm text-amber-900" role="status">
                <AlertCircle size={16} className="shrink-0 text-amber-600" aria-hidden="true" />
                <span className="min-w-0 flex-1">입력이 바뀌었습니다. 아래 결과는 이전 입력으로 계산한 값입니다.</span>
                <button
                  type="button"
                  onClick={handleCalculate}
                  disabled={!isValid || isLoading}
                  className="rounded-md bg-amber-600 px-3 py-1 text-xs font-bold text-white hover:bg-amber-700 disabled:cursor-not-allowed disabled:bg-amber-300"
                >
                  다시 계산
                </button>
              </div>
            )}

            <VerdictHeader
              level={passed ? 'pass' : 'fail'}
              title={passed ? '통과' : '실패'}
              summary={`지름, 높이, 용적 검사 ${checks.length}개 중 ${passCount}개 통과`}
              reasons={failReasons(checks)}
              meta={(
                <span className="inline-flex gap-1.5">
                  <button
                    type="button"
                    onClick={() => downloadJson(result.inputs, 'chain_locker_input.json')}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <Download size={12} aria-hidden="true" /> 입력 JSON
                  </button>
                  <button
                    type="button"
                    onClick={() => downloadJson(result, 'chain_locker_result.json')}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    <Download size={12} aria-hidden="true" /> 결과 JSON
                  </button>
                </span>
              )}
            />

            <KeyFigures
              items={[
                { key: 'twall', label: <>벽 필요 두께 <Sym b="t" s="wall" /></>, value: fmt(sc.t_wall_mm, 1), unit: 'mm', sub: sc.t_wall_by_min ? '최소 두께 5 mm 적용' : '부식 여유 2 mm 포함' },
                { key: 'tbot', label: <>바닥 필요 두께 <Sym b="t" s="bot" /></>, value: fmt(sc.t_bottom_mm, 1), unit: 'mm', sub: sc.t_bottom_by_min ? '최소 두께 5 mm 적용' : '부식 여유 2 mm 포함' },
                { key: 'hmin', label: <>최소 높이 <Sym b="h" s="min" /></>, value: fmt(dim.height_min_m, 3), unit: 'm', sub: `입력 h ${fmt(result.inputs?.locker_height_m, 2)} m`, tone: checks[1]?.ok === false ? 'bad' : 'default' },
                { key: 's', label: <>최소 용적 <Sym b="S" /></>, value: fmt(dim.min_volume_m3, 2), unit: 'm³', sub: `입력 용적 ${fmt(dim.volume_m3, 2)} m³`, tone: checks[2]?.ok === false ? 'bad' : 'default' },
              ]}
              caption="필요 두께는 판정 대상이 아닌 설계 최소값입니다. 실제 적용 두께가 이 값 이상인지 확인하세요."
            />

            {warnings.length > 0 && (
              <div className="space-y-1 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900" role="status">
                {warnings.map(w => (
                  <p key={w} className="flex items-start gap-2">
                    <AlertCircle size={16} className="mt-0.5 shrink-0 text-amber-600" aria-hidden="true" /> {w}
                  </p>
                ))}
              </div>
            )}

            <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
              <SectionCard title="치수 검사" caption="높이 검사를 통과하면 용적 검사도 함께 통과합니다(원본 계산서와 같게 둘 다 표시).">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm tabular-nums">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 text-xs font-semibold text-slate-600">
                        <th scope="col" className="px-4 py-2 text-left">검사</th>
                        <th scope="col" className="px-4 py-2 text-right">입력값</th>
                        <th scope="col" className="px-4 py-2 text-right">기준</th>
                        <th scope="col" className="px-4 py-2 text-center">판정</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {checks.map(c => (
                        <tr key={c.key}>
                          <th scope="row" className="whitespace-nowrap px-4 py-2.5 text-left font-semibold text-slate-800">{c.label}</th>
                          <td className={`whitespace-nowrap px-4 py-2.5 text-right ${c.ok ? 'text-slate-800' : 'font-bold text-red-700'}`}>{fmt(c.value, 3)} {unitText(c.unit)}</td>
                          <td className="whitespace-nowrap px-4 py-2.5 text-right text-slate-700">{checkLimitText(c)} {unitText(c.unit)}</td>
                          <td className="px-4 py-2.5 text-center"><VerdictBadge ok={c.ok} okLabel="O.K" ngLabel="N.G" animate={false} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </SectionCard>

              <SectionCard title="계산 과정">
                <table className="w-full text-sm tabular-nums">
                  <tbody className="divide-y divide-slate-100">
                    {processRows.map(([key, sym, name, value, unit, digits]) => (
                      <tr key={key}>
                        <td className="w-16 px-4 py-1.5 text-slate-800">{sym}</td>
                        <td className="px-2 py-1.5 text-slate-700">{name}</td>
                        <td className="whitespace-nowrap px-4 py-1.5 text-right text-slate-900">
                          {fmt(value, digits)}<span className="ml-1 inline-block w-8 text-left text-xs text-slate-600">{unit}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </SectionCard>
            </div>

            <details className="group overflow-hidden rounded-xl border border-slate-200 bg-white">
              <summary className="cursor-pointer list-none px-4 py-2.5 text-sm font-bold text-slate-900 hover:bg-slate-50">
                <span className="mr-1.5 inline-block text-slate-500 transition-transform group-open:rotate-90" aria-hidden="true">›</span>
                고정 상수 <span className="font-normal text-slate-600">원본 계산서의 고정값, 결과 JSON 에도 기록</span>
              </summary>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-2 border-t border-slate-100 px-4 py-3 text-sm sm:grid-cols-3">
                {[
                  ['지름 범위', `${constants.diameter_min_factor} d ~ ${constants.diameter_max_factor} d`],
                  ['Free depth', `${constants.free_depth_m} m`],
                  [<>연직 가속도 계수 a<sub>z</sub></>, constants.az],
                  [<>부분 안전계수 γ<sub>stat</sub>, γ<sub>dyn</sub></>, `${constants.gamma_stat}, ${constants.gamma_dyn}`],
                  ['바닥 하중 계수', constants.bottom_load_factor],
                  [<>항복응력 σ<sub>y</sub></>, `${constants.yield_MPa} MPa`],
                  ['벽 허용응력 비', constants.wall_allowable_ratio],
                  [<>바닥 굽힘응력 계수 C<sub>a</sub></>, constants.bending_coefficient_ca],
                  ['부식 여유, 최소 두께', `${constants.corrosion_mm} mm, ${constants.min_thickness_mm} mm`],
                ].map(([k, v], i) => (
                  <div key={i} className="min-w-0">
                    <dt className="text-xs text-slate-600">{k}</dt>
                    <dd className="tabular-nums text-slate-900">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </details>
          </>
        )}
      </section>

      <ImageLightbox image={zoomImage} onClose={() => setZoomImage(null)} />
      <SolverCredit contributor="신윤철" />
    </div>
  );
}
