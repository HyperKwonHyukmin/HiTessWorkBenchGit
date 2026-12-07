/// <summary>
/// DrawingToAnalysis — 설계 도면(PDF) → 구조 해석 모델 변환.
/// </summary>
import React, { useState, useRef, useEffect, useMemo, useCallback } from 'react';
import { Upload, Play, FileText, Info, Construction, CheckCircle2, RefreshCw, Download, RotateCcw, AlertCircle, Lightbulb, FileSearch, Sliders, MousePointerClick, Cpu, FileCheck2, XCircle, Image, Ruler, ScanLine, ArrowRight, Maximize2, Minimize2, Loader2 } from 'lucide-react';
import FileBasedPageBanner from '../../components/analysis/FileBasedPageBanner';
import { useNavigation } from '../../contexts/NavigationContext';
import { useDashboard } from '../../contexts/DashboardContext';
import { useToast } from '../../contexts/ToastContext';
import { useAnalysisJob } from '../../hooks/useAnalysisJob';
import { requestDrawingToAnalysis, requestDrawingImageToAnalysis, downloadFileBlob, downloadFileText, runDrawingCatalogue, solveDrawingModel, redoLugshellWithEdits, runDrawingBookPage, runDrawingBookParams } from '../../api/analysis';
import ShellModelViewer from '../../components/analysis/ShellModelViewer';
import DrawingCatalogueModal from '../../components/analysis/DrawingCatalogueModal';
import DrawingParamsPanel from '../../components/analysis/DrawingParamsPanel';
import DrawingLoadBcPanel from '../../components/analysis/DrawingLoadBcPanel';
import SolveResultsPanel from '../../components/analysis/SolveResultsPanel';
import SolveCaseSummary from '../../components/analysis/SolveCaseSummary';
import { governingCase, lugCaseLabel, summarizeSubcases } from '../../utils/solveResultSummary';
import LugshellReviewPanel from '../../components/analysis/LugshellReviewPanel';
import { useLugParamWork, LugShapeFields, LugLoadsForm, LugWorkView } from '../../components/analysis/LugParamWork';
import { lugshellLoadArrows } from '../../utils/lugshellEdits';
import lugExampleImageDataUrl from '../../assets/images/drawing-to-analysis-lug-example.png?inline';
import { useDashboardFileHandoff, useDashboardAutoRun } from '../../utils/dashboardFileHandoff';
import ProgressBar from '../../components/ui/ProgressBar';
import { resolveDrawingMode } from '../../utils/drawingMode';
import AnimatedNumber from '../../components/ui/AnimatedNumber';

const LUG_EXAMPLE_FILENAME = 'lug_test.png';


/** mode 별 기본 mesh size — Support 는 30, Lug 는 10 */
const defaultMeshSize = (mode) => (mode === 'support' ? 30.0 : 10.0);

/* ──────────────────────────────────────────────────────────────────────────
   Lug 표시 좌표계: 사용자가 hole 수직방향을 Z 로 보고 싶어함.
   원본(BDF) 프레임은 평면이 XY(z=0), height 가 Y. → 표시/입력 프레임에서 Y↔Z 스왑.
   display ↔ BDF 는 동일한 swap 으로 상호 변환(자기역변환). Lug 모드에서만 적용.
   ──────────────────────────────────────────────────────────────────────── */
const swapYZpoint = (p) => ({ ...p, y: p.z, z: p.y });
const swapYZvec   = (fx, fy, fz) => ({ fx, fy: fz, fz: fy });
// dof 문자열 표시→BDF: TY(2)↔TZ(3), RY(5)↔RZ(6)
const SWAP_DOF_MAP = { 2: '3', 3: '2', 5: '6', 6: '5' };
const swapDof = (dof) => String(dof || '').split('').map((d) => SWAP_DOF_MAP[d] || d).join('');

/** Lug Hole RBE 정보 계산 — hole 중심 + edge ring 노드 (표시 프레임 기준).
 *  표시 프레임에서 lug 평면은 XZ(y≈0), hole 은 (left_to_hole_center, *, 0) 중심의
 *  X-Z 평면 원. ring = 중심에서 반경 hole_diameter/2 (±tol) 에 놓인 y≈0 노드들.
 *  중심 독립노드 id 는 max(node id)+1 로 부여한다(뷰어에서 선택 가능 + BDF GRID 신규).
 *  RBE 는 순수 강체 결합만 — 하중은 일반 하중 영역에서 중심노드를 선택해 적용한다.
 *  반환: { centerId, center:{x,y,z}, ringNodeIds:[id] } | null  (표시 프레임)
 */
const buildHoleRbe = (params, modelData) => {
  if (!params || !modelData) return null;
  const R = Number(params.hole_diameter ?? 0) / 2;
  const cx = Number(params.left_to_hole_center ?? 0);
  if (!(R > 0)) return null;
  const nodes = modelData.nodes || modelData.grids || [];
  const tol = Math.max(1.5, R * 0.06);
  const ringNodeIds = [];
  let maxId = 0;
  for (const n of nodes) {
    const id = Number(n.id);
    if (id > maxId) maxId = id;
    const x = Number(n.x || 0), y = Number(n.y || 0), z = Number(n.z || 0);
    if (Math.abs(y) > 1e-3) continue;            // 표시 프레임 평면 = y≈0
    const d = Math.hypot(x - cx, z - 0);         // X-Z 평면 반경
    if (Math.abs(d - R) < tol) ringNodeIds.push(Number(n.id));
  }
  if (ringNodeIds.length < 3) return null;
  const center = { x: cx, y: 0, z: 0 };
  return { centerId: maxId + 1, center, ringNodeIds };
};

/** 모델 노드 중 최대 id (신규 GRID id 부여용). */
const maxNodeId = (modelData) => {
  const nodes = modelData?.nodes || modelData?.grids || [];
  let m = 0;
  for (const n of nodes) { const id = Number(n.id); if (id > m) m = id; }
  return m;
};

/** 모델 전체 bbox 의 최대 변 길이 (표시 오프셋 스케일용). */
const modelMaxDim = (modelData) => {
  const nodes = modelData?.nodes || modelData?.grids || [];
  if (!nodes.length) return 1;
  let mnx = Infinity, mny = Infinity, mnz = Infinity, mxx = -Infinity, mxy = -Infinity, mxz = -Infinity;
  for (const n of nodes) {
    const x = Number(n.x || 0), y = Number(n.y || 0), z = Number(n.z || 0);
    if (x < mnx) mnx = x; if (x > mxx) mxx = x;
    if (y < mny) mny = y; if (y > mxy) mxy = y;
    if (z < mnz) mnz = z; if (z > mxz) mxz = z;
  }
  return Math.max(mxx - mnx, mxy - mny, mxz - mnz, 1);
};

/** 연결 노드 집합이 가장 얇은 축(=면 법선 근사) + 모델 중심 반대 방향 부호.
 *  축정렬 FE 메쉬(평판)에서 면 밖으로 노드를 띄울 방향을 반환. {x,y,z} 단위벡터. */
const offsetNormal = (modelData, connectedIds) => {
  const nodes = modelData?.nodes || [];
  const byId = new Map(nodes.map((n) => [Number(n.id), n]));
  const pts = (connectedIds || []).map((id) => byId.get(Number(id))).filter(Boolean);
  if (pts.length < 1) return { x: 0, y: 0, z: 1 };
  const rng = (k) => {
    let mn = Infinity, mx = -Infinity;
    for (const p of pts) { const v = Number(p[k] || 0); if (v < mn) mn = v; if (v > mx) mx = v; }
    return { mn, mx, span: mx - mn };
  };
  const rx = rng('x'), ry = rng('y'), rz = rng('z');
  const minSpan = Math.min(rx.span, ry.span, rz.span);
  let axis = 'z';
  if (minSpan === rx.span) axis = 'x';
  else if (minSpan === ry.span) axis = 'y';
  // 모델 중심 대비 연결 노드 평면이 어느 쪽인지 → 바깥(중심 반대) 방향으로 부호 결정
  const allMid = (k) => {
    let mn = Infinity, mx = -Infinity;
    for (const n of nodes) { const v = Number(n[k] || 0); if (v < mn) mn = v; if (v > mx) mx = v; }
    return (mn + mx) / 2;
  };
  const r = axis === 'x' ? rx : axis === 'y' ? ry : rz;
  const planeMid = (r.mn + r.mx) / 2;
  const sign = planeMid >= allMid(axis) ? 1 : -1;
  return { x: axis === 'x' ? sign : 0, y: axis === 'y' ? sign : 0, z: axis === 'z' ? sign : 0 };
};

/** 면 위 true 좌표를 면 밖으로 띄운 표시용 좌표 (뷰어 선택 편의). */
const liftedCenter = (modelData, center, connectedIds, frac = 0.1) => {
  const n = offsetNormal(modelData, connectedIds);
  const d = modelMaxDim(modelData) * frac;
  return { x: center.x + n.x * d, y: center.y + n.y * d, z: center.z + n.z * d };
};

/** 노드 id 집합의 무게중심 좌표 (표시 프레임). */
const nodesCentroid = (modelData, nodeIds) => {
  const nodes = modelData?.nodes || [];
  const byId = new Map(nodes.map((n) => [Number(n.id), n]));
  let sx = 0, sy = 0, sz = 0, c = 0;
  for (const id of nodeIds || []) {
    const n = byId.get(Number(id));
    if (!n) continue;
    sx += Number(n.x || 0); sy += Number(n.y || 0); sz += Number(n.z || 0); c += 1;
  }
  if (!c) return null;
  return { x: sx / c, y: sy / c, z: sz / c };
};

const formatBytes = (b) => {
  if (!b) return '0 B';
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
};

export default function DrawingToAnalysis() {
  const { setCurrentMenu } = useNavigation();
  const dashboardCtx = useDashboard();
  const { startGlobalJob, clearGlobalJob, clearGlobalJobForMenu } = dashboardCtx;
  const { showToast } = useToast();
  const PAGE_KEY = 'DrawingToAnalysis';
  const savedPageState = dashboardCtx?.analysisPageStates?.[PAGE_KEY] || {};
  const [inputMode, setInputMode] = useState(savedPageState.inputMode ?? 'pdf'); // 'pdf' | 'image'
  const [pdfFile, setPdfFile] = useState(savedPageState.pdfFile ?? null);
  const [imageFile, setImageFile] = useState(savedPageState.imageFile ?? null);
  const [imagePreviewUrl, setImagePreviewUrl] = useState('');
  const [resultImageUrl, setResultImageUrl] = useState('');
  const [imageReferenceLength, setImageReferenceLength] = useState(savedPageState.imageReferenceLength ?? '');
  const [pdfPage, setPdfPage] = useState(savedPageState.pdfPage ?? 1); // 여러 쪽 PDF 에서 읽을 쪽 (새 러그 엔진)
  const [isDragOver, setIsDragOver] = useState(false);
  const [resultInfo, setResultInfo] = useState(savedPageState.resultInfo ?? null);
  const [analysisDbId, setAnalysisDbId] = useState(savedPageState.analysisDbId ?? null);
  const [modelData, setModelData] = useState(savedPageState.modelData ?? null);
  const [modelLoadError, setModelLoadError] = useState(savedPageState.modelLoadError ?? '');
  const [failureReason, setFailureReason] = useState(savedPageState.failureReason ?? '');
  const [catalogueOpen, setCatalogueOpen] = useState(false);
  const [paramsJson, setParamsJson] = useState(savedPageState.paramsJson ?? null);
  const [modelMode,  setModelMode]  = useState(savedPageState.modelMode ?? 'lug'); // 'lug' | 'support'
  const [highlightedParam, setHighlightedParam] = useState(savedPageState.highlightedParam ?? null);
  const fileInputRef = useRef(null);
  const imageInputRef = useRef(null);

  // ── 탭 / 하중·경계조건 / 구조해석 상태 ──────────────────────────
  const [activeTab, setActiveTab]         = useState(savedPageState.activeTab ?? 'params'); // 'params' | 'loadbc'
  const [selectionMode, setSelectionMode] = useState(savedPageState.selectionMode ?? 'none');   // 'none' | 'load' | 'bc'
  const [selection, setSelection]         = useState(savedPageState.selection ?? []);       // 현재 선택 중인 노드 id
  const [loadSets, setLoadSets]           = useState(savedPageState.loadSets ?? []);
  const [bcSets, setBcSets]               = useState(savedPageState.bcSets ?? []);
  const [holeRbe, setHoleRbe]             = useState(savedPageState.holeRbe ?? null);      // { center, ringNodeIds, fx, fy, fz }
  const [rbe3Sets, setRbe3Sets]           = useState(savedPageState.rbe3Sets ?? []);        // [{ refId, center, nodeIds }] — Area 하중분배(Block Support)
  const [loadCases, setLoadCases]         = useState(savedPageState.loadCases ?? []);        // [{ name, bcIndices, loadIndices, includeRbe }]
  const [solveResult, setSolveResult]     = useState(savedPageState.solveResult ?? null);     // 해석 결과 result_info
  const [solveError, setSolveError]       = useState(savedPageState.solveError ?? '');
  const [solveResultsJson, setSolveResultsJson] = useState(savedPageState.solveResultsJson ?? null); // 파싱된 F06 결과(변위/응력)
  const [resultSubcaseIdx, setResultSubcaseIdx] = useState(savedPageState.resultSubcaseIdx ?? 0);
  const [resultField, setResultField]     = useState(savedPageState.resultField ?? 'vm');   // 'disp' | 'vm' 컨투어 필드 — 응력이 먼저(2026-11-16 사용자 요청)
  // 값 표 행이나 요약 표의 요소를 누르면 3D 가 그 요소로 간다 — { elementId, nonce }(같은 요소를 다시 눌러도 다시 감)
  //   뷰어가 처리하면 요청은 지운다(뷰어가 다시 떠도 또 가지 않게). 표의 강조는 focusedElementId 가 따로 든다.
  const [focusRequest, setFocusRequest] = useState(null);
  const [focusedElementId, setFocusedElementId] = useState(null);
  const focusElement = useCallback((elementId) => {
    setFocusedElementId(elementId);
    setFocusRequest({ elementId, nonce: Date.now() });
  }, []);
  const currentJobKind = useRef('convert'); // 'convert' | 'rebuild' | 'solve'
  // 표준집 러그 치수 작업 (2026-11-12 통합): 도면 찾기 창은 고르기만, 치수 → 하중 및 경계 → 결과는 이 본창에서.
  //   bookItem = 고른 표준집 항목, bookStep = 왼쪽 단계, centerView = 가운데 [형상 | 해석 결과],
  //   bookRunSig = 마지막으로 해석한 값의 지문(지금 값과 다르면 결과가 낡음), autoSolveRef = 변환이 끝나면 Nastran 까지 이어서.
  const [bookItem, setBookItem] = useState(savedPageState.bookItem ?? null);
  const [bookStep, setBookStep] = useState(savedPageState.bookStep ?? 'shape'); // 'shape' | 'loads' | 'result'
  const [centerView, setCenterView] = useState(savedPageState.centerView ?? 'shape'); // 'shape' | 'result'
  const [bookRunSig, setBookRunSig] = useState(savedPageState.bookRunSig ?? null);
  const [inputOpen, setInputOpen] = useState(false); // 결과가 있을 때 접어 둔 입력 상자를 펼침
  const autoSolveRef = useRef(false);
  const bodyRef = useRef(null);
  const [bodyFull, setBodyFull] = useState(false);
  const work = useLugParamWork({
    item: bookItem,
    initial: savedPageState.bookWorkState ?? null,
    onPersist: (st) => dashboardCtx?.setAnalysisPageState?.(PAGE_KEY, { bookWorkState: st }),
  });
  const redoRestoreRef = useRef(null);       // 고친 값으로 다시 만들기 직전 결과 — 실패하면 화면을 이것으로 되돌린다

  const clearLoadBc = () => {
    setSelectionMode('none');
    setSelection([]);
    setLoadSets([]);
    setBcSets([]);
    setHoleRbe(null);
    setRbe3Sets([]);
    setLoadCases([]);
    setSolveResult(null);
    setSolveError('');
    setSolveResultsJson(null);
    setResultSubcaseIdx(0);
    setActiveTab('params');
  };

  const {
    isRunning, progress, statusMessage, logs,
    employeeId, addLog, startJob,
    reset, setLogs, setStatusMessage, setIsRunning, setProgress,
  } = useAnalysisJob({
    startGlobalJob,
    clearGlobalJob,
    savedState: savedPageState,
    setSavedState: (patch) => dashboardCtx?.setAnalysisPageState?.(PAGE_KEY, patch),
    pollingMaxRetries: 400,
    successLogMessage: 'BDF 변환 완료.',
    errorLogMessage: '',          // 단순 한 줄 메시지 비활성 — onError 에서 상세 출력
    timeoutLogMessage: '시간 초과 (10분). PDF 또는 서버 상태를 확인하세요.',
    onComplete: async (data) => {
      const { engine_log, project } = data;
      if (engine_log) addLog(`[SOLVER] ${engine_log.trim()}`, 'info');

      // ── 구조 해석(solve) 결과: 모델 뷰는 유지하고 결과만 별도 표시 ──
      if (currentJobKind.current === 'solve') {
        setStatusMessage('구조 해석 완료');
        setSolveError('');
        if (project?.result_info) setSolveResult(project.result_info);
        showToast('Nastran 구조 해석이 완료되었습니다.', 'success');
        return;
      }

      // ── 변환 / 재구축 결과 ──
      redoRestoreRef.current = null;
      setStatusMessage('변환 완료');
      setFailureReason('');
      if (project?.result_info) {
        setResultInfo(project.result_info);
        setAnalysisDbId(project.id);
      }
    },
    onError: (errData) => {
      const engineLog = errData?.engine_log || '';
      const project   = errData?.project;

      // ── 고친 값으로 다시 만들기 실패: 직전 모델로 돌아간다(디스크의 직전 결과는 그대로라 화면만 되돌리면 된다) ──
      const restore = redoRestoreRef.current;
      redoRestoreRef.current = null;
      if (restore && currentJobKind.current === 'rebuild') {
        const first = engineLog.split('\n').find((l) => l.trim()) || '다시 만들기에 실패했습니다.';
        const reason = first.replace(/^🚫\s*변환\s*실패\s*—\s*/, '');
        engineLog.split('\n').forEach((line) => {
          const t = line.trim(); if (!t) return;
          addLog(t, /\[error\]|🚫|failed/i.test(t) ? 'error' : /warning/i.test(t) ? 'warning' : 'info');
        });
        addLog('[REDO] 실패 — 고치기 전 모델로 돌아갑니다.', 'warning');
        setResultInfo(restore.resultInfo);
        setAnalysisDbId(restore.analysisDbId);
        showToast(`다시 만들기 실패: ${reason} (고치기 전 모델로 돌아갑니다)`, 'error');
        return;
      }

      // ── 구조 해석(solve) 실패: 모델 뷰 유지, 토스트 Notice ──
      if (currentJobKind.current === 'solve') {
        const first = engineLog.split('\n').find((l) => l.trim()) || 'Nastran 해석에 실패했습니다.';
        const reason = first.replace(/^🚫\s*구조\s*해석\s*실패\s*—\s*/, '');
        setSolveError(reason);
        if (project?.result_info) setSolveResult(project.result_info); // diagnostic 다운로드용
        if (engineLog) {
          engineLog.split('\n').forEach((line) => {
            const t = line.trim(); if (!t) return;
            addLog(t, /\[error\]|🚫|fatal|failed/i.test(t) ? 'error' : /warning/i.test(t) ? 'warning' : 'info');
          });
        }
        showToast(`구조 해석 실패: ${reason}`, 'error');
        return;
      }

      // 타임아웃은 useAnalysisJob 이 timeoutLogMessage 로 이미 처리
      // (Job Center 조회가 먼저 멈춘 경우 그 문구(기다린 분)가 errData.message 로 온다)
      if (errData?.timeout) {
        const msg = errData.message || '처리 시간이 초과되었습니다 (10분). PDF 또는 서버 상태를 확인하세요.';
        setFailureReason(msg);
        showToast(msg, 'error');
        return;
      }
      // 백엔드가 합성한 '🚫 변환 실패 — ...' 헤더를 그대로 노출
      const firstLine = engineLog.split('\n').find((l) => l.trim()) || 'BDF 변환에 실패했습니다.';
      const reason = firstLine.replace(/^🚫\s*변환\s*실패\s*—\s*/, '');
      setFailureReason(reason);
      // 미지원 도면/PDF 등 변환 실패를 사용자에게 즉시 알림(Notice)
      showToast(`변환 실패: ${reason}`, 'error');
      // 엔진 로그 본문은 각 줄을 분리해서 차례대로 로그에 출력 (사용자가 원인 파악 가능)
      if (engineLog) {
        engineLog.split('\n').forEach((line) => {
          const t = line.trim();
          if (!t) return;
          const level = /\[error\]|🚫|failed/i.test(t) ? 'error'
                      : /\[warning\]|warning/i.test(t) ? 'warning'
                      : 'info';
          addLog(t, level);
        });
      } else {
        addLog('서버에서 추가 메시지를 받지 못했습니다.', 'error');
      }
      // 실패 시에도 diagnostic.json 등 진단 파일을 다운로드 가능하게 노출
      if (project?.result_info) {
        setResultInfo(project.result_info);
        setAnalysisDbId(project.id);
      }
    },
  });

  useEffect(() => {
    dashboardCtx?.setAnalysisPageState?.(PAGE_KEY, {
      inputMode, pdfFile, imageFile, imageReferenceLength, pdfPage,
      resultInfo, analysisDbId, modelData, modelLoadError, failureReason,
      paramsJson, modelMode, highlightedParam, activeTab, selectionMode, selection,
      loadSets, bcSets, holeRbe, rbe3Sets, loadCases, solveResult, solveError,
      solveResultsJson, resultSubcaseIdx, resultField,
      bookItem, bookStep, centerView, bookRunSig,
    });
  }, [
    inputMode, pdfFile, imageFile, imageReferenceLength, pdfPage,
    resultInfo, analysisDbId, modelData, modelLoadError, failureReason,
    paramsJson, modelMode, highlightedParam, activeTab, selectionMode, selection,
    loadSets, bcSets, holeRbe, rbe3Sets, loadCases, solveResult, solveError,
    solveResultsJson, resultSubcaseIdx, resultField,
    bookItem, bookStep, centerView, bookRunSig,
  ]);

  useEffect(() => {
    if (!imageFile) {
      setImagePreviewUrl('');
      return undefined;
    }
    const url = URL.createObjectURL(imageFile);
    setImagePreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [imageFile]);

  useEffect(() => {
    if (!resultInfo?.input_image) {
      setResultImageUrl('');
      return undefined;
    }
    let objectUrl = '';
    let cancelled = false;
    (async () => {
      try {
        const res = await downloadFileBlob(resultInfo.input_image);
        objectUrl = URL.createObjectURL(res.data);
        if (!cancelled) setResultImageUrl(objectUrl);
      } catch {
        if (!cancelled) setResultImageUrl('');
      }
    })();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [resultInfo?.input_image]);

  const resetDrawingPage = () => {
    reset();
    setBookItem(null);
    setBookRunSig(null);
    setInputOpen(false);
    autoSolveRef.current = false;
    // 이 App 의 기록만 지운다 — 무인자 호출은 Job Center 전체를 비운다.
    clearGlobalJobForMenu?.(PAGE_KEY);
    dashboardCtx?.clearAnalysisPageState?.(PAGE_KEY);
    setInputMode('pdf');
    setPdfFile(null);
    setImageFile(null);
    setImageReferenceLength('');
    setIsDragOver(false);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode('lug');
    setHighlightedParam(null);
    clearLoadBc();
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (imageInputRef.current) imageInputRef.current.value = '';
  };

  const handleFile = (file) => {
    if (!file) return;
    if (!/\.pdf$/i.test(file.name)) {
      showToast('PDF 파일만 업로드 가능합니다.', 'error');
      return;
    }
    const mode = resolveDrawingMode(file.name);
    setBookItem(null);
    setPdfFile(file);
    setPdfPage(1);   // 앞 PDF 의 쪽 번호가 남으면 1쪽짜리 새 파일이 '쪽 범위 밖' 으로 실패한다
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode(mode);
    clearLoadBc();
    setLogs([{
      time: new Date().toLocaleTimeString(),
      message: `[FILE] ${file.name} 선택됨. (mode=${mode})`,
      type: 'info',
    }]);
  };

  const handleImageFile = (file) => {
    if (!file) return;
    const isSupportedImage = /\.(png|jpe?g)$/i.test(file.name) || ['image/png', 'image/jpeg'].includes(file.type);
    if (!isSupportedImage) {
      showToast('PNG 또는 JPG 파일만 업로드 가능합니다.', 'error');
      return;
    }
    setBookItem(null);
    setImageFile(file);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    clearLoadBc();
    setLogs([{
      time: new Date().toLocaleTimeString(),
      message: `[IMAGE] ${file.name} 선택됨. 기준선 두 점과 실제 길이를 확인한 뒤 인식 단계로 진행합니다.`,
      type: 'info',
    }]);
  };

  const handleExampleDownload = () => {
    try {
      const commaIndex = lugExampleImageDataUrl.indexOf(',');
      if (commaIndex < 0) throw new Error('잘못된 예제 이미지 데이터');

      const metadata = lugExampleImageDataUrl.slice(0, commaIndex);
      const payload = lugExampleImageDataUrl.slice(commaIndex + 1);
      const mimeType = metadata.match(/^data:([^;,]+)/)?.[1] || 'image/png';
      const decoded = metadata.includes(';base64') ? window.atob(payload) : decodeURIComponent(payload);
      const bytes = Uint8Array.from(decoded, (character) => character.charCodeAt(0));
      const blobUrl = URL.createObjectURL(new Blob([bytes], { type: mimeType }));
      const link = document.createElement('a');
      link.href = blobUrl;
      link.download = LUG_EXAMPLE_FILENAME;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
      showToast(`${LUG_EXAMPLE_FILENAME} 다운로드를 시작했습니다.`, 'success');
    } catch {
      showToast('예제 이미지 다운로드에 실패했습니다.', 'error');
    }
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setIsDragOver(false);
    if (inputMode === 'image') handleImageFile(e.dataTransfer.files?.[0]);
    else handleFile(e.dataTransfer.files?.[0]);
  };

  // 대시보드 '새 해석 시작'에 놓은 파일을 이어받는다(이 화면의 업로드 처리와 같은 경로)
  useDashboardFileHandoff(PAGE_KEY, (f) => {
    if (/\.pdf$/i.test(f.name)) { setInputMode('pdf'); handleFile(f); }
    else { setInputMode('image'); handleImageFile(f); }
  }, ['.pdf', '.png', '.jpg', '.jpeg']);

  const handleRun = async () => {
    if (isRunning) return;
    if (inputMode === 'image') {
      if (!imageFile) return;
      const meshSize = defaultMeshSize('lug');
      setModelMode('lug');
      setIsRunning(true);
      setProgress(0);
      setStatusMessage('이미지 변환 요청 중...');
      setResultInfo(null);
      setAnalysisDbId(null);
      setModelData(null);
      setModelLoadError('');
      setFailureReason('');
      setParamsJson(null);
      clearLoadBc();
      setLogs([]);

      const formData = new FormData();
      formData.append('image_file', imageFile);
      formData.append('employee_id', employeeId);
      formData.append('mesh_size', String(meshSize));
      formData.append('source', 'Workbench-Image');
      if (imageReferenceLength) formData.append('reference_length_mm', String(imageReferenceLength));

      try {
        currentJobKind.current = 'convert';
        const res = await requestDrawingImageToAnalysis(formData);
        const jobId = res.data.job_id;
        addLog(`[IMAGE] 이미지 변환 작업 큐 등록 완료. (Job ID: ${jobId})`, 'success');
        startJob(jobId, 'DrawingToAnalysis');
      } catch (err) {
        const detail = err?.response?.data?.detail;
        const msg = typeof detail === 'string' ? detail : (err?.message || '이미지 변환 요청 실패');
        setIsRunning(false);
        addLog(`이미지 변환 요청 실패: ${msg}`, 'error');
        showToast(`이미지 변환 요청 실패: ${msg}`, 'error');
      }
      return;
    }

    if (!pdfFile) return;
    const mode = resolveDrawingMode(pdfFile.name);
    const meshSize = defaultMeshSize(mode);
    setModelMode(mode);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('서버 요청 중...');
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    clearLoadBc();
    setLogs([]);

    const formData = new FormData();
    formData.append('pdf_file', pdfFile);
    formData.append('employee_id', employeeId);
    formData.append('mesh_size', String(meshSize));
    formData.append('source', 'Workbench');
    formData.append('mode', mode);
    formData.append('page', String(pdfPage || 1));

    try {
      currentJobKind.current = 'convert';
      const res = await requestDrawingToAnalysis(formData);
      if (res.data?.mode && res.data.mode !== mode) setModelMode(res.data.mode);   // 모드는 서버 판정이 기준
      const jobId = res.data.job_id;
      addLog(`[JOB] 작업 큐 등록 완료. (Job ID: ${jobId})`, 'success');
      startJob(jobId, 'DrawingToAnalysis');
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : (err?.message || '요청 실패');
      setIsRunning(false);
      addLog(`서버 요청 실패: ${msg}`, 'error');
      showToast(`요청 실패: ${msg}`, 'error');
    }
  };

  // 대시보드에서 넘겨받은 파일로 입력이 갖춰지면 실행까지 바로 이어간다
  useDashboardAutoRun(PAGE_KEY, (!isRunning && (inputMode === 'pdf' ? pdfFile : imageFile)) || null, handleRun);

  /** 카탈로그 모달에서 PDF 선택 → 카탈로그 변환 API 호출 */
  const handleCatalogueSelect = async (filename, category) => {
    if (!filename || isRunning) return;
    const mode = resolveDrawingMode(filename);   // 전체 이름으로 — SU-145 여부는 카테고리(첫 토큰)에 없다
    const meshSize = defaultMeshSize(mode);
    setBookItem(null);
    setPdfFile(null);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode(mode);
    clearLoadBc();
    setLogs([{
      time: new Date().toLocaleTimeString(),
      message: `[CATALOGUE] '${filename}' 선택됨. (mode=${mode}, mesh_size=${meshSize})`,
      type: 'info',
    }]);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('서버 요청 중...');

    try {
      currentJobKind.current = 'convert';
      const res = await runDrawingCatalogue(filename, { employeeId, meshSize });
      if (res.data?.mode && res.data.mode !== mode) setModelMode(res.data.mode);
      const jobId = res.data.job_id;
      addLog(`[JOB] 작업 큐 등록 완료. (Job ID: ${jobId})`, 'success');
      startJob(jobId, 'DrawingToAnalysis');
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : (err?.message || '요청 실패');
      setIsRunning(false);
      addLog(`서버 요청 실패: ${msg}`, 'error');
      showToast(`카탈로그 변환 요청 실패: ${msg}`, 'error');
    }
  };

  /** 치공구표준집에서 고른 쪽 → 서버가 그 쪽을 잘라 변환 (파일 올리기·쪽 번호 입력 없음) */
  const handleBookPageSelect = async (item) => {
    if (!item || isRunning) return;
    // 미리 보는 값 — 실제 모드는 서버 응답(res.data.mode, drawing_book.engine_mode_for: SU-145 만 support)
    const mode = item.aliases?.[0] === 'SU-145' ? 'support' : 'lug';
    const meshSize = defaultMeshSize(mode);
    setBookItem(null);
    setPdfFile(null);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode(mode);
    clearLoadBc();
    setLogs([{
      time: new Date().toLocaleTimeString(),
      message: `[치공구표준집] ${item.code} (${item.name}) · 도면 ${item.bookPage}쪽 선택됨. (mode=${mode})`,
      type: 'info',
    }]);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('서버 요청 중...');
    try {
      currentJobKind.current = 'convert';
      const res = await runDrawingBookPage(item.pdfPage, { employeeId, meshSize });
      if (res.data?.mode && res.data.mode !== mode) setModelMode(res.data.mode);   // 모드는 서버 판정이 기준
      addLog(`[JOB] 작업 큐 등록 완료. (Job ID: ${res.data.job_id})`, 'success');
      startJob(res.data.job_id, 'DrawingToAnalysis');
    } catch (err) {
      const status = err?.response?.status;
      const detail = err?.response?.data?.detail;
      const msg = status === 404 && !detail ? '서버가 아직 치공구표준집 찾기를 모릅니다(서버 업데이트 필요).'
        : (typeof detail === 'string' ? detail : (err?.message || '요청 실패'));
      setIsRunning(false);
      addLog(`서버 요청 실패: ${msg}`, 'error');
      showToast(`치공구표준집 변환 요청 실패: ${msg}`, 'error');
    }
  };

  /** 표준집 러그 — 미리 변환한(또는 고친) 치수로 해석 실행. 서버가 치수 → 형상 → 메시·BDF·수계산 (2026-11-12) */
  const handleBookParamsRun = async (item, values, extra = {}) => {
    if (!item || isRunning) return;
    // 하중 및 경계 단계에서 정한 메시 크기와 케이스 목록(바꾸지 않았으면 cases 는 null → 서버가 형식 기본 케이스)
    const meshSize = Number.isFinite(extra.meshSize) ? extra.meshSize : defaultMeshSize('lug');
    const cases = extra.cases || null;
    const safetyFactor = Number.isFinite(extra.safetyFactor) ? extra.safetyFactor : null; // 판정 안전율(없으면 서버 기본값)
    setPdfFile(null);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode('lug');
    clearLoadBc();
    setLogs([{
      time: new Date().toLocaleTimeString(),
      message: `[치공구표준집] ${item.code} (${item.name}) 치수로 해석 실행 — 도면을 다시 읽지 않고 저장된 치수로 형상과 메시를 만듭니다.`,
      type: 'info',
    }]);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('서버 요청 중...');
    try {
      currentJobKind.current = 'convert';
      const res = await runDrawingBookParams(item.pdfPage, { employeeId, values, meshSize, cases, safetyFactor });
      addLog(`[JOB] 작업 큐 등록 완료. (Job ID: ${res.data.job_id}, 모델 질량 ${res.data.mass_kg} kg)`, 'success');
      startJob(res.data.job_id, 'DrawingToAnalysis');
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : (err?.message || '요청 실패');
      setIsRunning(false);
      autoSolveRef.current = false;
      addLog(`서버 요청 실패: ${msg}`, 'error');
      showToast(`치수 해석 요청 실패: ${msg}`, 'error');
    }
  };

  /** 표준집 러그 치수 작업 시작 — 도면 찾기 창의 [형상 보고 치수 고치기] (창은 닫히고 본창에서 이어 간다) */
  const handleBookEdit = (item) => {
    if (!item || isRunning) return;
    setInputMode('pdf');
    setPdfFile(null);
    setImageFile(null);
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    setParamsJson(null);
    setModelMode('lug');
    clearLoadBc();
    setBookItem(item);
    setBookStep('shape');
    setCenterView('shape');
    setBookRunSig(null);
    setInputOpen(false);
    autoSolveRef.current = false;
  };

  const goBookStep = (k) => {
    setBookStep(k);
    setCenterView(k === 'result' ? 'result' : 'shape');
  };

  /** 지금 치수와 하중으로 해석 — 메시, BDF, 수계산을 만들고(변환) 끝나면 Nastran 까지 이어서 돈다 */
  const runBookWork = () => {
    if (!bookItem || !work.ready || !work.loadsOk || isRunning) return;
    setBookRunSig(work.signature);
    setBookStep('result');
    setCenterView('result');
    autoSolveRef.current = true;
    handleBookParamsRun(bookItem, work.payload.values, { meshSize: work.payload.meshSize, cases: work.payload.cases, safetyFactor: work.payload.safetyFactor });
  };

  // 전체 화면 = 왼쪽 단계와 가운데 3D 를 함께(치수를 고치면서 보게). Esc 로 나오면 상태를 따라간다.
  useEffect(() => {
    const onChange = () => setBodyFull(document.fullscreenElement === bodyRef.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  const toggleBodyFull = () => {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else bodyRef.current?.requestFullscreen?.().catch(() => {});
  };

  const downloadResult = async (path) => {
    if (!path) return;
    try {
      const res = await downloadFileBlob(path);
      const blobUrl = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = path.split(/[\\/]/).pop() || 'drawing-to-analysis-result';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(blobUrl);
    } catch {
      showToast('파일 다운로드 실패', 'error');
    }
  };

  const resultEntries = resultInfo
    ? Object.entries(resultInfo).filter(([, path]) => typeof path === 'string' && path)
    : [];

  useEffect(() => {
    const loadModelJson = async () => {
      if (!resultInfo?.model_json) {
        setModelData(null);
        setModelLoadError('');
        return;
      }
      try {
        setModelLoadError('');
        const res = await downloadFileBlob(resultInfo.model_json);
        const text = await res.data.text();
        const parsed = JSON.parse(text);
        // Lug: PDF LUG는 기존 엔진 프레임 때문에 Y↔Z만 스왑한다.
        // 이미지 LUG는 BDF 자체가 X=전체 높이(H), Y=폭(W), Z=0 프레임으로 생성되므로
        // 여기서 추가 회전하면 설계 파라미터/하이라이트 좌표와 어긋난다.
        // 새 러그 엔진(lugshell) 모델은 처음부터 X-Z 평면(위 = 당기는 방향)이라 바꾸지 않는다.
        if (modelMode === 'lug' && Array.isArray(parsed.nodes)) {
          const isImageResult = Boolean(resultInfo?.input_image || resultInfo?.detected_geometry_json || resultInfo?.source_kind === 'image');
          if (!isImageResult && resultInfo?.engine !== 'lugshell') parsed.nodes = parsed.nodes.map(swapYZpoint);
        }
        setModelData(parsed);
      } catch (error) {
        setModelData(null);
        setModelLoadError(error?.message || '모델 JSON 로드 실패');
      }
    };
    loadModelJson();
  }, [resultInfo?.model_json, resultInfo?.input_image, resultInfo?.detected_geometry_json, resultInfo?.engine, modelMode]);

  // 설계 파라미터 JSON 자동 로드 (변환/재구축 완료 시)
  useEffect(() => {
    const path = resultInfo?.params_json;
    if (!path) {
      setParamsJson(null);
      return;
    }
    (async () => {
      try {
        const res = await downloadFileBlob(path);
        const text = await res.data.text();
        setParamsJson(JSON.parse(text));
      } catch {
        setParamsJson(null);
      }
    })();
  }, [resultInfo?.params_json]);

  /** 모델 재구축 시작 → 동일한 폴링 흐름 재사용 */
  const handleRebuildStarted = (jobId) => {
    currentJobKind.current = 'rebuild';
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('재구축 작업 요청됨...');
    setResultInfo(null);
    setAnalysisDbId(null);
    setModelData(null);
    setModelLoadError('');
    setFailureReason('');
    clearLoadBc();  // 형상이 바뀌면 노드 id 가 달라지므로 하중/경계조건 초기화
    addLog(`[REBUILD] 새 작업 큐 등록 완료. (Job ID: ${jobId})`, 'success');
    startJob(jobId, PAGE_KEY);
  };

  /* ── 노드 선택 / 하중·경계조건 세트 관리 ──────────────────────── */
  const startSelection  = (target) => { setActiveTab('loadbc'); setSelectionMode(target); setSelection([]); };
  const cancelSelection = () => { setSelectionMode('none'); setSelection([]); };
  const commitLoad = (ls) => { setLoadSets((p) => [...p, ls]); setSelectionMode('none'); setSelection([]); };
  const commitBc   = (bc) => { setBcSets((p) => [...p, bc]);   setSelectionMode('none'); setSelection([]); };
  // 인덱스 배열에서 삭제 인덱스를 제거하고 그보다 큰 인덱스는 1 감소 (LC 참조 무결성 유지)
  const remapAfterRemoval = (indices, removed) =>
    indices.filter((x) => x !== removed).map((x) => (x > removed ? x - 1 : x));

  const removeLoad = (i) => {
    setLoadSets((p) => p.filter((_, k) => k !== i));
    setLoadCases((lcs) => lcs.map((lc) => ({ ...lc, loadIndices: remapAfterRemoval(lc.loadIndices, i) })));
  };
  const removeBc = (i) => {
    setBcSets((p) => p.filter((_, k) => k !== i));
    setLoadCases((lcs) => lcs.map((lc) => ({ ...lc, bcIndices: remapAfterRemoval(lc.bcIndices, i) })));
  };

  /* ── Load Case 빌더 ─────────────────────────────────────────── */
  const addLoadCase = () => {
    setLoadCases((p) => [
      ...p,
      {
        name: `LC${p.length + 1}`,
        bcIndices: bcSets.map((_, k) => k),  // 기본: 모든 경계조건 포함(공통 구속)
        loadIndices: [],
      },
    ]);
  };
  const removeLoadCase = (i) => setLoadCases((p) => p.filter((_, k) => k !== i));
  const renameLoadCase = (i, name) =>
    setLoadCases((p) => p.map((lc, k) => (k === i ? { ...lc, name } : lc)));
  const toggleInArray = (arr, v) => (arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v]);
  const toggleLcBc = (i, bcIdx) =>
    setLoadCases((p) => p.map((lc, k) => (k === i ? { ...lc, bcIndices: toggleInArray(lc.bcIndices, bcIdx) } : lc)));
  const toggleLcLoad = (i, loadIdx) =>
    setLoadCases((p) => p.map((lc, k) => (k === i ? { ...lc, loadIndices: toggleInArray(lc.loadIndices, loadIdx) } : lc)));

  /* ── Lug Hole RBE 생성/시각화 (생성 시엔 뷰어 시각화만, BDF 반영은 solve 시) ── */
  const createHoleRbe = () => {
    const rbe = buildHoleRbe(paramsJson, modelData);
    if (!rbe) {
      showToast('Hole edge 노드를 찾지 못했습니다. (Lug 도면/파라미터 확인)', 'error');
      return;
    }
    setHoleRbe(rbe);
    setActiveTab('loadbc');
    showToast(`Lug Hole RBE 생성 — 중심노드 #${rbe.centerId} (ring ${rbe.ringNodeIds.length}개). 하중 영역에서 중심노드를 선택해 Force 적용`, 'success');
  };
  const removeHoleRbe = () => setHoleRbe(null);

  /* ── Area RBE3 생성/삭제 (Block Support — 넓은 영역 총합 하중 분배) ──
     현재 선택 영역 노드를 독립 grid 로, 무게중심에 기준노드(REFGRID)를 만들어 RBE3 결합.
     기준노드에 하중을 주면 RBE3 가 영역으로 가중분배(강성 추가 없음). */
  const commitRbe3 = (nodeIds) => {
    const ids = [...new Set((nodeIds || []).map(Number).filter(Number.isFinite))];
    if (ids.length < 1) {
      showToast('RBE3 로 묶을 영역 노드를 선택하세요.', 'error');
      return;
    }
    const c = nodesCentroid(modelData, ids);
    if (!c) { showToast('영역 노드를 찾지 못했습니다.', 'error'); return; }
    // 신규 기준노드 id: 모델 최대 + Hole RBE 중심 + 기존 RBE3 기준노드들 이후로 부여(충돌 방지).
    let base = maxNodeId(modelData);
    if (holeRbe?.centerId) base = Math.max(base, holeRbe.centerId);
    rbe3Sets.forEach((r) => { if (r.refId > base) base = r.refId; });
    const refId = base + 1;
    // 표시용: 기준노드를 면 밖으로 띄워 선택 쉽게 (해석은 c 사용 — 면 위, 모멘트 없음)
    const displayCenter = liftedCenter(modelData, c, ids);
    setRbe3Sets((p) => [...p, { refId, center: c, displayCenter, nodeIds: ids }]);
    setSelectionMode('none');
    setSelection([]);
    showToast(`하중 분배(RBE3) 생성 — 기준노드 #${refId} (영역 ${ids.length}개). ② 하중에서 기준노드를 선택해 총 Force 적용`, 'success');
  };
  const removeRbe3 = (i) => setRbe3Sets((p) => p.filter((_, k) => k !== i));

  /** 뷰어에 넘길 모델 — RBE 기준/중심 독립노드를 노드 목록에 추가해 선택 가능하게 한다. */
  const viewerModelData = useMemo(() => {
    if (!modelData) return modelData;
    const nodes = modelData.nodes || [];
    const existing = new Set(nodes.map((n) => Number(n.id)));
    const extra = [];
    if (holeRbe?.centerId && !existing.has(holeRbe.centerId)) {
      const dc = holeRbe.center;
      extra.push({ id: holeRbe.centerId, x: dc.x, y: dc.y, z: dc.z, tags: ['rbe-center'] });
      existing.add(holeRbe.centerId);
    }
    for (const r of rbe3Sets) {
      if (r.refId && !existing.has(r.refId)) {
        const dc = r.displayCenter || r.center;
        extra.push({ id: r.refId, x: dc.x, y: dc.y, z: dc.z, tags: ['rbe3-ref'] });
        existing.add(r.refId);
      }
    }
    if (!extra.length) return modelData;
    return { ...modelData, nodes: [...nodes, ...extra] };
  }, [modelData, holeRbe, rbe3Sets]);

  /* ── 해석 결과(F06 JSON) 로드 — solve 완료 시 results_json 다운로드/파싱 ── */
  useEffect(() => {
    const path = solveResult?.results_json;
    if (!path) { setSolveResultsJson(null); return; }
    let cancelled = false;
    (async () => {
      try {
        const res = await downloadFileText(path);
        const json = typeof res.data === 'string' ? JSON.parse(res.data) : res.data;
        // 새 결과는 응력부터, 가장 큰 응력이 난 케이스(지배)를 먼저 보인다
        if (!cancelled) {
          setSolveResultsJson(json);
          setFocusRequest(null);
          setFocusedElementId(null);
          setResultSubcaseIdx(Math.max(0, governingCase(summarizeSubcases(json?.analysisResults?.subcases || []))));
          setResultField('vm');
        }
      } catch (e) {
        if (!cancelled) { setSolveResultsJson(null); addLog(`결과 JSON 로드 실패: ${e?.message || e}`, 'error'); }
      }
    })();
    return () => { cancelled = true; };
  }, [solveResult?.results_json]);

  /** 현재 SUBCASE 결과 + 뷰어 컨투어용 요소값/범위/테이블 rows 계산. */
  const resultView = useMemo(() => {
    const subcases = solveResultsJson?.analysisResults?.subcases || [];
    if (!subcases.length) return null;
    const idx = Math.min(resultSubcaseIdx, subcases.length - 1);
    const sc = subcases[idx];

    // 노드 변위 행 + 노드별 |U|
    const dispRows = (sc.displacements || []).map((d) => {
      const t1 = Number(d.t1 || 0), t2 = Number(d.t2 || 0), t3 = Number(d.t3 || 0);
      return { pointId: d.pointId, t1, t2, t3, mag: Math.hypot(t1, t2, t3) };
    });
    const dispByNode = new Map(dispRows.map((r) => [Number(r.pointId), r.mag]));

    // 요소 응력 행 (CQUAD4 + CTRIA3 병합)
    const stressRows = [...(sc.quadStresses || []), ...(sc.triaStresses || [])]
      .map((s) => ({
        elementId: s.elementId, elementType: s.elementType,
        vonMises: s.vonMises, vmZ1: s.vmZ1, vmZ2: s.vmZ2,
      }))
      .sort((a, b) => a.elementId - b.elementId);
    const vmByElem = new Map(stressRows.map((s) => [Number(s.elementId), s.vonMises]));

    // 요소→노드 매핑 (변위 컨투어: 요소 노드들의 |U| 최대값)
    const elements = modelData?.elements || [];
    const elemValuesDisp = {};
    for (const el of elements) {
      const ids = (el.nodeIds || []).map(Number);
      let mx = null;
      for (const nid of ids) { const v = dispByNode.get(nid); if (v != null && (mx == null || v > mx)) mx = v; }
      if (mx != null) elemValuesDisp[Number(el.id)] = mx;
    }
    const elemValuesVm = {};
    vmByElem.forEach((v, k) => { if (v != null) elemValuesVm[k] = v; });

    const rangeOf = (obj) => {
      const vals = Object.values(obj).filter((v) => v != null && !Number.isNaN(v));
      if (!vals.length) return [0, 1];
      return [Math.min(...vals, 0), Math.max(...vals)];  // min 은 0 기준(변위·응력 모두 0 이상)
    };

    const elementValues = resultField === 'vm' ? elemValuesVm : elemValuesDisp;
    const valueRange = rangeOf(elementValues);
    const valueLabel = resultField === 'vm' ? 'von Mises 응력' : '변위 |U|';
    const valueUnit = resultField === 'vm' ? 'MPa' : 'mm';

    // 케이스 요약 표: 케이스마다 최대 응력과 변위. 러그 엔진이면 케이스 각도로 이름(순서 = BDF SUBCASE 순서)
    const summaryRows = summarizeSubcases(subcases);
    const lugCases = resultInfo?.lugshell?.cases;
    const caseLabels = subcases.map((c, i) => lugCaseLabel(lugCases?.[i], i, c.subcaseId));

    return { subcases, idx, dispRows, stressRows, elementValues, valueRange, valueLabel, valueUnit, summaryRows, caseLabels };
  }, [solveResultsJson, resultSubcaseIdx, resultField, modelData, resultInfo?.lugshell]);

  const hasResults = !!resultView;

  // 새 러그 엔진: 핀 하중 화살표 (입력 중인 값으로 바로 움직임, 결과를 보는 중이면 그 SUBCASE 만 진하게)
  const [lugshellForm, setLugshellForm] = useState(null);
  // 새 결과가 오면 앞 결과의 입력값을 버린다 (null = 요약의 지금 값으로 그림)
  useEffect(() => { setLugshellForm(null); }, [resultInfo?.lugshell]);
  const pinLoads = useMemo(() => {
    const s = resultInfo?.engine === 'lugshell' ? resultInfo?.lugshell : null;
    const arrows = lugshellLoadArrows(s, lugshellForm);
    if (!arrows.length) return null;
    const [x, y, z] = s.pin_center;
    const holeR = Number(s.hole_d) > 0 ? Number(s.hole_d) / 2 : 0;
    return { center: { x, y, z }, holeR, arrows, activeIndex: hasResults ? resultView.idx : null };
  }, [resultInfo?.engine, resultInfo?.lugshell, lugshellForm, hasResults, resultView?.idx]);

  /** 해석 대상 BDF 가 위치한 폴더 (solve 결과는 그 하위 solve_<ts>/ 에 저장) */
  const solveWorkDir = useMemo(() => {
    const bdf = resultInfo?.bdf;
    if (!bdf) return null;
    return bdf.replace(/[\\/][^\\/]+$/, '');
  }, [resultInfo?.bdf]);

  /** 구조 해석 실행 — 하중/경계조건을 BDF 에 반영해 Nastran 실행 */
  const handleSolve = async () => {
    if (isRunning) return;
    if (!resultInfo?.bdf || !solveWorkDir) {
      showToast('먼저 PDF → 모델 변환을 완료하세요.', 'error');
      return;
    }
    if (bcSets.length === 0) {
      showToast('경계조건(구속)을 최소 1개 이상 추가하세요.', 'error');
      return;
    }
    setSelectionMode('none');
    setSelection([]);
    setSolveResult(null);
    setSolveError('');
    setSolveResultsJson(null);
    setResultSubcaseIdx(0);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('구조 해석 요청 중...');
    addLog(`[SOLVE] 하중 ${loadSets.length}세트 / 경계조건 ${bcSets.length}세트${holeRbe ? ' / Hole RBE' : ''}${rbe3Sets.length ? ` / RBE3 ${rbe3Sets.length}` : ''} / Load Case ${loadCases.length || '자동 1'}개로 Nastran 해석 요청`, 'info');
    // Lug 은 표시 프레임(Y↔Z 스왑)에서 입력받으므로 BDF 원본 프레임으로 역변환.
    const isLug = modelMode === 'lug';
    const loadsPayload = loadSets.map((s) => {
      const f = isLug
        ? swapYZvec(Number(s.fx) || 0, Number(s.fy) || 0, Number(s.fz) || 0)
        : { fx: Number(s.fx) || 0, fy: Number(s.fy) || 0, fz: Number(s.fz) || 0 };
      return { nodes: s.nodes, ...f };
    });
    const bcsPayload = bcSets.map((b) => (isLug ? { ...b, dof: swapDof(b.dof) } : b));
    // Hole RBE 는 순수 강체 결합 — 하중 없음. 중심좌표는 BDF 프레임으로 역변환.
    const holeRbePayload = holeRbe
      ? {
          center_id: holeRbe.centerId,
          center: isLug ? swapYZpoint(holeRbe.center) : holeRbe.center,
          ring_node_ids: holeRbe.ringNodeIds,
        }
      : null;
    // Area RBE3 — 기준노드 좌표는 BDF 프레임으로 역변환(lug). 결합만, 하중은 별도 load set.
    const rbe3SetsPayload = rbe3Sets.map((r) => ({
      ref_id: r.refId,
      center: isLug ? swapYZpoint(r.center) : r.center,
      node_ids: r.nodeIds,
    }));
    // Load Cases → 백엔드 스키마(snake_case, 인덱스 참조). 비어있으면 백엔드가 기본 LC 자동 생성.
    const loadCasesPayload = loadCases.map((lc) => ({
      name: lc.name,
      bc_ids: lc.bcIndices,
      load_ids: lc.loadIndices,
    }));
    try {
      currentJobKind.current = 'solve';
      const res = await solveDrawingModel({
        employeeId,
        workDir: solveWorkDir,
        bdfPath: resultInfo.bdf,
        mode: modelMode,
        loads: loadsPayload,
        bcs: bcsPayload,
        holeRbe: holeRbePayload,
        rbe3Sets: rbe3SetsPayload,
        loadCases: loadCasesPayload,
      });
      const jobId = res.data.job_id;
      addLog(`[SOLVE] 해석 작업 큐 등록 완료. (Job ID: ${jobId})`, 'success');
      startJob(jobId, PAGE_KEY);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : (err?.message || '해석 요청 실패');
      setIsRunning(false);
      addLog(`구조 해석 요청 실패: ${msg}`, 'error');
      showToast(`구조 해석 요청 실패: ${msg}`, 'error');
    }
  };

  /** 새 러그 엔진 결과 해석 — BDF 안의 하중 케이스(SWL·DAF·각도)·lap 구역 고정을 그대로 Nastran 실행 */
  const handleSolveModelLoads = async () => {
    if (isRunning) return;
    if (!resultInfo?.bdf || !solveWorkDir) {
      showToast('먼저 PDF → 모델 변환을 완료하세요.', 'error');
      return;
    }
    setSolveResult(null);
    setSolveError('');
    setSolveResultsJson(null);
    setResultSubcaseIdx(0);
    setIsRunning(true);
    setProgress(0);
    setStatusMessage('구조 해석 요청 중...');
    const lcs = resultInfo?.lugshell?.load_cases || [];
    addLog(`[SOLVE] 모델 하중 그대로 Nastran 해석 요청 (하중 케이스 ${lcs.length || '?'}개: ${lcs.join(', ')})`, 'info');
    try {
      currentJobKind.current = 'solve';
      const res = await solveDrawingModel({
        employeeId,
        workDir: solveWorkDir,
        bdfPath: resultInfo.bdf,
        mode: modelMode,
        useModelLoads: true,
      });
      addLog(`[SOLVE] 해석 작업 큐 등록 완료. (Job ID: ${res.data.job_id})`, 'success');
      startJob(res.data.job_id, PAGE_KEY);
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : (err?.message || '해석 요청 실패');
      setIsRunning(false);
      addLog(`구조 해석 요청 실패: ${msg}`, 'error');
      showToast(`구조 해석 요청 실패: ${msg}`, 'error');
    }
  };

  /** 새 러그 엔진 '하중 값 고치기' → 고친 설계 JSON 으로 메시·BDF·수계산 다시 만들기 (도면은 다시 읽지 않음).
   *  결과는 변환과 같은 흐름(onComplete)으로 들어와 3D·확인 항목이 새 값으로 바뀐다. 이전 해석 결과는 지운다. */
  const handleLugshellRedo = async (edits) => {
    if (isRunning || !edits) return;
    const prevDir = (resultInfo?.design_json || '').replace(/[\\/][^\\/]+$/, '');
    if (!prevDir) {
      showToast('설계 JSON 경로를 찾지 못했습니다. 도면을 다시 변환하세요.', 'error');
      return;
    }
    addLog(`[REDO] 고친 값으로 다시 만들기 요청: ${JSON.stringify(edits)}`, 'info');
    try {
      const res = await redoLugshellWithEdits({ employeeId, workDir: prevDir, edits });
      redoRestoreRef.current = { resultInfo, analysisDbId };   // 실패하면 이 모델로 돌아간다
      handleRebuildStarted(res.data.job_id);
      setSolveResult(null);
      setSolveError('');
      setSolveResultsJson(null);
      setResultSubcaseIdx(0);
    } catch (err) {
      const status = err?.response?.status;
      const detail = err?.response?.data?.detail;
      const msg = status === 404 && !detail
        ? '서버가 이 기능을 아직 모릅니다(서버 업데이트 필요).'
        : (typeof detail === 'string' ? detail : (err?.message || '다시 만들기 요청 실패'));
      addLog(`다시 만들기 요청 실패: ${msg}`, 'error');
      showToast(`다시 만들기 요청 실패: ${msg}`, 'error');
    }
  };

  /** Support 재구축에 필요한 원본 PDF 경로
   *  → 백엔드가 work_dir(=재구축의 parent) 안에서 자동 탐색하므로 frontend 는 null 만 보낸다.
   */
  const originalPdfPath = null;

  /** 작업 폴더 (재구축 요청에 필요) */
  /** 작업 폴더 = 결과 파일 경로의 dirname.
   *  재구축 결과는 <원본>/rebuild_<ts>/ 인데, 그 안의 BDF dirname 을 또 work_dir 로 쓰면
   *  중첩(<원본>/rebuild_a/rebuild_b/) 이 되므로 마지막 /rebuild_.../ 세그먼트는 제거.
   */
  const workDir = useMemo(() => {
    const probe = resultInfo?.bdf || resultInfo?.params_json || resultInfo?.diagnostic_json;
    if (!probe) return null;
    let dir = probe.replace(/[\\/][^\\/]+$/, '');
    // 끝이 /rebuild_<timestamp> 이면 한 단계 위로
    dir = dir.replace(/[\\/]rebuild_\d{8}_\d{6}(?:_\d+)?$/, '');
    return dir;
  }, [resultInfo?.bdf, resultInfo?.params_json, resultInfo?.diagnostic_json]);

  const isImageResult = Boolean(resultInfo?.input_image || resultInfo?.detected_geometry_json || resultInfo?.source_kind === 'image');
  // 새 러그 엔진(LugShell) 결과: 설계 파라미터 편집·하중/경계 입력 대신 '확인 항목'과 '모델 하중으로 해석'
  const isLugshell = resultInfo?.engine === 'lugshell';
  const bookStale = Boolean(bookItem && bookRunSig && work.base && bookRunSig !== work.signature);
  // 치수 작업의 [해석 실행]: 변환(메시, BDF, 수계산)이 끝나면 같은 하중으로 Nastran 을 이어서 부른다
  useEffect(() => {
    if (!autoSolveRef.current || isRunning) return;
    if (!bookItem) { autoSolveRef.current = false; return; }
    if (failureReason) { autoSolveRef.current = false; return; }
    if (resultInfo?.engine !== 'lugshell' || !resultInfo?.bdf || !solveWorkDir) return;
    autoSolveRef.current = false;
    if (!solveResult && !solveError) handleSolveModelLoads();
  }, [isRunning, resultInfo, solveWorkDir, failureReason, solveResult, solveError, bookItem]); // eslint-disable-line react-hooks/exhaustive-deps
  const showInput = !(bookItem || resultInfo) || inputOpen;
  const primaryBtn = 'w-full h-10 rounded-lg bg-[#002554] text-white text-[13px] font-bold hover:bg-[#003366] disabled:bg-slate-200 disabled:text-slate-500 inline-flex items-center justify-center gap-2';
  const referenceImageUrl = imagePreviewUrl || resultImageUrl;

  return (
    <div className="h-full flex flex-col max-w-[1400px] mx-auto animate-fade-in-up pb-6 relative">
      <FileBasedPageBanner
        title="Drawing to Analysis"
        subtitle="설계 도면(PDF)을 구조 해석 BDF 모델로 변환"
        icon={FileText}
        onBack={() => setCurrentMenu('File-Based Apps')}
        actions={(
          <>
          <button
            type="button"
            onClick={resetDrawingPage}
            disabled={isRunning}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 border border-white/20 text-white text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <RotateCcw size={14} /> 초기화
          </button>
          {resultInfo ? (
            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-[11px] font-bold uppercase ${
              modelMode === 'support'
                ? 'bg-indigo-500/25 border-indigo-300/50 text-indigo-100'
                : 'bg-blue-500/25 border-blue-300/50 text-blue-100'
            }`}>
              <CheckCircle2 size={12} /> {modelMode === 'support' ? 'Block Support' : 'LUG'}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-white/10 border border-white/20 text-white/90 text-[11px] font-medium">
              LUG · Support 지원
            </span>
          )}
          </>
        )}
      />

      {/* 지원 범위 안내 — 아무것도 고르지 않은 첫 화면에만 */}
      {!bookItem && !resultInfo && (
      <div className="flex items-start gap-2.5 mb-4 px-3.5 py-2.5 bg-blue-50 border border-blue-200 rounded-xl shrink-0">
        <Info size={14} className="text-blue-500 shrink-0 mt-0.5" />
        <p className="text-[11px] text-blue-700 leading-relaxed">
          <span className="font-bold">지원 범위</span>
          {' — '}LUG 도면은 치공구표준집 L형(lap) 러그를 자동으로 읽어 하중 케이스까지 만듭니다(여러 쪽 PDF는 쪽 번호 지정).
          파일 이름에 'support'와 'SU-145'가 함께 들어간 PDF만 Block Support(SU-145 전용)로, JPG/PNG는 반자동 LUG 이미지로 처리합니다. DRM 적용 PDF는 지원하지 않습니다.
        </p>
      </div>
      )}

      {/* 본문: 좌우 분할 */}
      <div ref={bodyRef} className={`flex gap-5 flex-1 min-h-0 ${bodyFull ? 'bg-slate-100 p-4' : ''}`}>
        {/* 왼쪽 사이드바 — 자식들이 flex 로 압축돼 overflow-hidden 카드에 잘리지 않도록
            [&>*]:shrink-0 로 자연 높이를 유지하고, 넘치면 사이드바가 스크롤되게 한다. */}
        <div className="w-[340px] shrink-0 flex flex-col gap-3 overflow-y-auto custom-scrollbar pr-1 [&>*]:shrink-0">

          {/* 결과나 치수 작업이 있으면 입력 상자를 한 줄로 접는다 */}
          {!showInput && (
            <div className="bg-white rounded-2xl border border-slate-200 shadow-sm px-4 py-3">
              <div className="text-[11px] text-slate-500">{bookItem ? `치공구표준집 · 도면 ${bookItem.bookPage}쪽` : '입력 도면'}</div>
              <div className="text-[13px] font-bold text-slate-900 truncate">
                {bookItem
                  ? <><span className="font-mono">{bookItem.code}</span> <span className="font-normal text-slate-600">{bookItem.name}</span></>
                  : (pdfFile?.name || imageFile?.name || '변환한 도면')}
              </div>
              <div className="mt-2 flex gap-4 text-[12px]">
                <button type="button" onClick={() => setCatalogueOpen(true)} disabled={isRunning}
                  className="inline-flex items-center gap-1 font-semibold text-[#002554] hover:underline underline-offset-2 disabled:opacity-50">
                  <FileSearch size={12} /> 다른 도면
                </button>
                <button type="button" onClick={() => setInputOpen(true)} disabled={isRunning}
                  className="inline-flex items-center gap-1 text-slate-600 hover:text-[#002554] disabled:opacity-50">
                  <Upload size={12} /> 파일 올리기
                </button>
              </div>
            </div>
          )}
          {showInput && (<>
          {inputOpen && (bookItem || resultInfo) && (
            <button type="button" onClick={() => setInputOpen(false)} className="self-end text-[12px] text-slate-600 hover:text-[#002554]">
              입력 접기
            </button>
          )}
          {/* 입력 소스 선택 + 업로드 */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="p-1 bg-slate-100 border-b border-slate-200 flex gap-1">
              <button
                type="button"
                onClick={() => setInputMode('pdf')}
                disabled={isRunning}
                className={`flex-1 py-1.5 rounded-lg text-[11px] font-bold flex items-center justify-center gap-1.5 transition-colors ${
                  inputMode === 'pdf' ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                }`}
              >
                <FileText size={12} /> PDF
              </button>
              <button
                type="button"
                onClick={() => setInputMode('image')}
                disabled={isRunning}
                className={`flex-1 py-1.5 rounded-lg text-[11px] font-bold flex items-center justify-center gap-1.5 transition-colors ${
                  inputMode === 'image' ? 'bg-white text-emerald-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                }`}
              >
                <Image size={12} /> JPG/PNG
              </button>
            </div>

            {inputMode === 'pdf' ? (
              <>
                <div className="px-4 pt-4 pb-3">
                  <div className="text-[12px] font-bold text-slate-800 mb-0.5">치공구표준집에서 찾기</div>
                  <p className="text-[11px] text-slate-600 leading-relaxed mb-2.5">
                    표준 부재 155종을 기호·명칭·러그 형식과 하중으로 찾아, 고른 도면을 바로 변환합니다.
                  </p>
                  <button
                    type="button"
                    onClick={() => setCatalogueOpen(true)}
                    disabled={isRunning}
                    className="w-full flex items-center justify-center gap-2 h-9 rounded-lg border border-[#002554]/30 bg-white hover:bg-[#002554]/5 disabled:opacity-50 disabled:cursor-not-allowed text-[#002554] text-[12px] font-bold transition-colors cursor-pointer"
                  >
                    <FileSearch size={13} /> 도면 찾기
                  </button>
                </div>

                <div className="mx-4 border-t border-slate-100" />

                <div className="px-4 pt-3 pb-4">
                  <div className="flex items-center gap-2 mb-2">
                    <div className="w-1.5 h-1.5 rounded-full bg-blue-500 shrink-0" />
                    <span className="text-[11px] font-bold text-slate-600 uppercase tracking-wider">도면 PDF 직접 업로드</span>
                  </div>
                  <div
                    onClick={() => fileInputRef.current?.click()}
                    onDragOver={(e) => { e.preventDefault(); setIsDragOver(true); }}
                    onDragLeave={() => setIsDragOver(false)}
                    onDrop={handleDrop}
                    className={`border-2 border-dashed rounded-xl py-5 px-4 text-center cursor-pointer transition-[border-color,background-color,transform,box-shadow] duration-200 ease-out ${
                      isDragOver
                        ? 'border-blue-400 bg-blue-50 dropzone-armed'
                        : pdfFile
                        ? 'border-blue-300 bg-blue-50/50'
                        : 'border-slate-200 hover:border-blue-300 hover:bg-slate-50'
                    }`}
                  >
                    <Upload size={22} className={`mx-auto mb-1.5 ${pdfFile ? 'text-blue-400' : 'text-slate-300'}`} />
                    {pdfFile ? (
                      <div>
                        <p className="text-xs font-semibold text-blue-700 truncate px-2">{pdfFile.name}</p>
                        <p className="text-[10px] text-slate-400 mt-0.5">{formatBytes(pdfFile.size)}</p>
                      </div>
                    ) : (
                      <div>
                        <p className="text-xs text-slate-500">클릭하거나 PDF를 드래그하세요</p>
                        <p className="text-[10px] text-slate-400 mt-0.5">.pdf 파일</p>
                      </div>
                    )}
                  </div>
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,application/pdf"
                    className="hidden"
                    onChange={(e) => handleFile(e.target.files?.[0])}
                  />
                  {pdfFile && (
                    <button
                      type="button"
                      onClick={() => { setPdfFile(null); setResultInfo(null); setAnalysisDbId(null); }}
                      disabled={isRunning}
                      className="mt-1.5 w-full text-[11px] text-slate-400 hover:text-rose-500 font-semibold transition-colors disabled:opacity-50"
                    >
                      파일 제거
                    </button>
                  )}
                  {/* 쪽 번호: 표준집처럼 여러 쪽 PDF 에서 읽을 쪽 (새 러그 엔진, Block Support 는 무시) */}
                  <label className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                    <span className="font-semibold">도면 쪽 번호</span>
                    <input
                      type="number"
                      min={1}
                      step={1}
                      value={pdfPage}
                      onChange={(e) => setPdfPage(Math.max(1, Math.floor(Number(e.target.value) || 1)))}
                      disabled={isRunning}
                      className="w-20 px-2 py-1 rounded-lg border border-slate-200 text-right font-mono text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-200 disabled:opacity-50"
                    />
                  </label>
                </div>
              </>
            ) : (
              <div className="px-4 pt-4 pb-4 space-y-3">
                <div>
                  <div className="flex items-center gap-2 mb-2">
                    <div className="w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0" />
                    <span className="text-[11px] font-bold text-slate-600 uppercase tracking-wider">예제 이미지</span>
                  </div>
                  <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
                    <div className="relative h-32 border-b border-slate-100 bg-slate-50 flex items-center justify-center p-2">
                      <img
                        src={lugExampleImageDataUrl}
                        alt="손그림 LUG 입력 예제"
                        className="w-full h-full object-contain"
                      />
                      <span className="absolute top-2 right-2 rounded-md border border-slate-200 bg-white/95 px-1.5 py-0.5 text-[9px] font-bold text-slate-500 shadow-sm">
                        PNG 예제
                      </span>
                    </div>
                    <div className="p-3">
                      <div className="min-w-0 mb-2.5">
                        <p className="text-[11px] font-bold text-slate-700">손그림 LUG 도면</p>
                        <p className="text-[10px] font-mono text-slate-400 truncate">{LUG_EXAMPLE_FILENAME}</p>
                      </div>
                      <button
                        type="button"
                        onClick={handleExampleDownload}
                        className="w-full rounded-xl border border-transparent bg-brand-green px-3 py-1.5 text-xs font-semibold text-white inline-flex items-center justify-center gap-2 transition-all hover:opacity-90 focus:outline-none focus:ring-2 focus:ring-brand-blue/40 focus:ring-offset-1 active:scale-[0.98]"
                      >
                        <Download size={13} /> 예제 다운로드
                      </button>
                      <p className="mt-2 text-[10px] text-slate-500 leading-snug text-center">
                        다운로드한 뒤 아래 업로드 영역에서 직접 선택하세요.
                      </p>
                    </div>
                  </div>
                </div>

                <div className="border-t border-slate-100" />

                <div>
                  <div className="flex items-center gap-2 mb-2">
                    <div className="w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0" />
                    <span className="text-[11px] font-bold text-slate-600 uppercase tracking-wider">그림파일 직접 업로드</span>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed mb-2.5 pl-3.5">
                    JPG/PNG 도면 이미지를 올리고 기준선 두 점의 실제 길이를 지정합니다.
                  </p>
                  <div
                    onClick={() => imageInputRef.current?.click()}
                    onDragOver={(e) => { e.preventDefault(); setIsDragOver(true); }}
                    onDragLeave={() => setIsDragOver(false)}
                    onDrop={handleDrop}
                    className={`border-2 border-dashed rounded-xl py-5 px-4 text-center cursor-pointer transition-[border-color,background-color,transform,box-shadow] duration-200 ease-out ${
                      isDragOver
                        ? 'border-emerald-400 bg-emerald-50 dropzone-armed'
                        : imageFile
                        ? 'border-emerald-300 bg-emerald-50/50'
                        : 'border-slate-200 hover:border-emerald-300 hover:bg-slate-50'
                    }`}
                  >
                    <Image size={22} className={`mx-auto mb-1.5 ${imageFile ? 'text-emerald-500' : 'text-slate-300'}`} />
                    {imageFile ? (
                      <div>
                        <p className="text-xs font-semibold text-emerald-700 truncate px-2">{imageFile.name}</p>
                        <p className="text-[10px] text-slate-400 mt-0.5">{formatBytes(imageFile.size)}</p>
                      </div>
                    ) : (
                      <div>
                        <p className="text-xs text-slate-500">클릭하거나 이미지를 드래그하세요</p>
                        <p className="text-[10px] text-slate-400 mt-0.5">.jpg, .jpeg, .png 파일</p>
                      </div>
                    )}
                  </div>
                  <input
                    ref={imageInputRef}
                    type="file"
                    accept=".png,.jpg,.jpeg,image/png,image/jpeg"
                    className="hidden"
                    onChange={(e) => handleImageFile(e.target.files?.[0])}
                  />
                  {imageFile && (
                    <button
                      type="button"
                      onClick={() => { setImageFile(null); setResultInfo(null); setAnalysisDbId(null); }}
                      disabled={isRunning}
                      className="mt-1.5 w-full text-[11px] text-slate-400 hover:text-rose-500 font-semibold transition-colors disabled:opacity-50"
                    >
                      파일 제거
                    </button>
                  )}
                </div>

                <div className="rounded-xl border border-emerald-100 bg-emerald-50/60 p-3 space-y-2">
                  <div className="flex items-center gap-1.5 text-[11px] font-bold text-emerald-700">
                    <Ruler size={12} /> 기준 치수
                  </div>
                  <label className="block">
                    <span className="text-[10px] font-semibold text-slate-500">기준선 실제 길이 (mm)</span>
                    <input
                      type="number"
                      min="0"
                      step="0.1"
                      value={imageReferenceLength}
                      onChange={(e) => setImageReferenceLength(e.target.value)}
                      placeholder="예: 120"
                      className="mt-1 w-full rounded-lg border border-emerald-200 bg-white px-2.5 py-2 text-xs font-semibold text-slate-700 outline-none focus:border-emerald-400 focus:ring-2 focus:ring-emerald-100"
                    />
                  </label>
                  <p className="text-[10px] text-emerald-700/80 leading-snug">
                    다음 단계에서 이미지 위 기준선 두 점을 클릭해 픽셀-mm 스케일을 확정합니다.
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <div className="flex items-center gap-1.5 text-[11px] font-bold text-slate-600 mb-2">
                    <ScanLine size={12} /> 반자동 워크플로우
                  </div>
                  <ol className="space-y-1.5 text-[10px] text-slate-500">
                    <li>1. 라인/홀/치수 후보 자동 추출</li>
                    <li>2. 사용자가 기준선과 치수값 확인</li>
                    <li>3. 파라미터 수정 후 BDF 모델 생성</li>
                  </ol>
                </div>
              </div>
            )}
          </div>

          {/* 초기화 + 실행 — 사이드바 내 고정 접근 */}
          <div className="flex gap-2">
            <button
              type="button"
              onClick={resetDrawingPage}
              disabled={isRunning}
              title="페이지 상태를 처음처럼 초기화"
              className="shrink-0 px-3 py-2.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 hover:border-slate-400 text-slate-600 text-xs font-bold flex items-center justify-center gap-1.5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              <RotateCcw size={13} /> 초기화
            </button>
            <button
              type="button"
              onClick={handleRun}
              disabled={(inputMode === 'pdf' ? !pdfFile : !imageFile) || isRunning}
              title={
                inputMode === 'image'
                  ? (!imageFile ? 'JPG/PNG 파일을 먼저 선택하세요' : '이미지에서 LUG 모델 파라미터를 생성합니다')
                  : !pdfFile
                  ? 'PDF 파일을 먼저 선택하거나 카탈로그에서 선택하세요'
                  : 'PDF를 해석 모델로 변환'
              }
              className={`flex-1 py-2.5 rounded-xl font-bold text-sm flex items-center justify-center gap-2 transition-all ${
                (inputMode === 'pdf' ? !pdfFile : !imageFile) || isRunning
                  ? 'bg-slate-100 text-slate-400 cursor-not-allowed'
                  : inputMode === 'image'
                  ? 'bg-emerald-600 text-white hover:bg-emerald-700 cursor-pointer shadow-md hover:shadow-lg'
                  : 'bg-blue-600 text-white hover:bg-blue-700 cursor-pointer shadow-md hover:shadow-lg'
              }`}
            >
              {isRunning ? <RefreshCw size={15} className="animate-spin" /> : inputMode === 'image' ? <ScanLine size={15} /> : <Play size={15} />}
              {isRunning ? '변환 중...' : inputMode === 'image' ? '이미지 모델 변환' : '해석 모델 변환'}
            </button>
          </div>
          </>)}

          {/* 진행률 표시 — 실행 중일 때만 (사이드바 흰 카드와 톤 통일) */}
          {isRunning && (
            <div className="bg-blue-50 rounded-2xl border border-blue-200 px-4 py-3 shadow-sm">
              <div className="flex items-center justify-between mb-2">
                <span className="text-[11px] font-bold text-blue-700 flex items-center gap-1.5">
                  <RefreshCw size={10} className="animate-spin text-blue-500" />
                  진행 중...
                </span>
                <span className="text-[11px] font-mono text-blue-600 font-bold"><AnimatedNumber value={progress} />%</span>
              </div>
              {/* 실행 중일 때만 보이는 카드라 상태는 항상 running */}
              <ProgressBar value={progress} status="running" tone="blue" size="sm" trackClassName="bg-blue-100" />
              {statusMessage && (
                <p className="mt-2 text-[11px] text-blue-600/80 font-mono truncate">{statusMessage}</p>
              )}
            </div>
          )}

          {/* 표준집 러그 치수 작업: 치수 → 하중 및 경계 → 결과 */}
          {bookItem && (
            <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
              <nav className="flex border-b border-slate-200 text-[12px]" aria-label="작업 단계">
                {[['shape', '치수'], ['loads', '하중 및 경계'], ['result', '결과']].map(([k, label]) => (
                  <button key={k} type="button" onClick={() => goBookStep(k)}
                    disabled={k === 'result' && !resultInfo && !isRunning && !failureReason}
                    aria-current={bookStep === k ? 'step' : undefined}
                    className={`flex-1 h-9 font-semibold border-b-2 transition-colors ${bookStep === k
                      ? 'border-[#002554] text-[#002554]'
                      : 'border-transparent text-slate-500 hover:text-slate-800 disabled:text-slate-300 disabled:hover:text-slate-300'}`}>
                    {label}
                  </button>
                ))}
              </nav>
              {bookStep === 'shape' && <div className="px-4 py-3"><LugShapeFields work={work} /></div>}
              {bookStep === 'loads' && <div className="px-4 py-3"><LugLoadsForm work={work} /></div>}
              {bookStep !== 'result' && (
                <div className="px-4 py-3 border-t border-slate-100">
                  {bookStep === 'shape' ? (
                    <button type="button" onClick={() => goBookStep('loads')} disabled={!work.ready} className={primaryBtn}>
                      다음: 하중 및 경계 <ArrowRight size={14} />
                    </button>
                  ) : (
                    <>
                      <button type="button" onClick={runBookWork} disabled={!work.ready || !work.loadsOk || isRunning}
                        title={!work.loadsOk ? '빨간 칸을 먼저 고쳐 주세요' : undefined} className={primaryBtn}>
                        {isRunning ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
                        {bookRunSig ? '바꾼 값으로 다시 해석' : '해석 실행'}
                      </button>
                      <p className="mt-1.5 text-[11px] leading-snug text-slate-500">메시, BDF, 수계산을 만든 뒤 Nastran 해석까지 이어서 합니다.</p>
                    </>
                  )}
                </div>
              )}
              {bookStep === 'result' && !resultInfo && !isRunning && !failureReason && (
                <p className="px-4 py-3 text-[12px] text-slate-500">아직 해석하지 않았습니다. 하중 및 경계에서 [해석 실행]을 누르세요.</p>
              )}
              {bookStep === 'result' && failureReason && (
                <p className="px-4 py-3 text-[12px] text-rose-700">모델을 만들지 못했습니다. 가운데 안내를 보고 치수나 하중을 고쳐 다시 해석하세요.</p>
              )}
            </div>
          )}
          {bookItem && bookStep === 'result' && bookStale && !isRunning && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-[12px] text-amber-900 space-y-2">
              <p><span className="font-semibold">결과가 지금 값과 다릅니다.</span> 치수나 하중을 바꾼 뒤 아직 다시 해석하지 않았습니다. 보이는 결과는 바꾸기 전 값입니다.</p>
              <button type="button" onClick={runBookWork} disabled={!work.ready || !work.loadsOk} className={primaryBtn}>
                <Play size={14} /> 바꾼 값으로 다시 해석
              </button>
            </div>
          )}
          {bookItem && bookStep === 'result' && resultInfo && isLugshell && (
            <>
              <LugshellReviewPanel
                summary={resultInfo?.lugshell}
                resultInfo={resultInfo}
                onDownload={downloadResult}
                onSolve={handleSolveModelLoads}
                busy={isRunning || bookStale}
                paramsMode
                onEditLoads={() => goBookStep('loads')}
              />
              {(solveResult || solveError) && (
                <SolveResultStrip result={solveResult} error={solveError} onDownload={downloadResult} />
              )}
            </>
          )}

          {/* 새 러그 엔진 결과: 확인 항목 + 모델 하중으로 해석 (파라미터 편집·하중 입력 탭 없음) */}
          {!bookItem && resultInfo && isLugshell && (
            <>
              <LugshellReviewPanel
                summary={resultInfo?.lugshell}
                resultInfo={resultInfo}
                onDownload={downloadResult}
                onRedo={handleLugshellRedo}
                onSolve={handleSolveModelLoads}
                onFormChange={setLugshellForm}
                busy={isRunning}
              />
              {/* 해석 버튼은 패널 안(고친 값이 있으면 '다시 만들기'로 바뀜). sticky 로 두면 아래 결과 상자를 가렸다(2026-11-11) */}
              {(solveResult || solveError) && (
                <SolveResultStrip result={solveResult} error={solveError} onDownload={downloadResult} />
              )}
            </>
          )}

          {/* 설계 파라미터 / 하중·경계조건 탭 — 모델이 있을 때만 노출 (옛 엔진) */}
          {modelData && !isLugshell && (
            <>
              <div className="flex gap-1 p-1 bg-slate-100 rounded-xl">
                <button
                  type="button"
                  onClick={() => setActiveTab('params')}
                  className={`flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-[11px] font-bold transition-colors ${
                    activeTab === 'params' ? 'bg-white text-violet-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                  }`}
                >
                  <Sliders size={12} /> 설계 파라미터
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('loadbc')}
                  className={`flex-1 flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-[11px] font-bold transition-colors ${
                    activeTab === 'loadbc' ? 'bg-white text-cyan-700 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                  }`}
                >
                  <MousePointerClick size={12} /> 하중/경계조건
                  {(loadSets.length + bcSets.length) > 0 && (
                    <span className="px-1 rounded bg-cyan-100 text-cyan-700 text-[10px] font-mono">
                      {loadSets.length + bcSets.length}
                    </span>
                  )}
                </button>
              </div>

              {activeTab === 'params' && paramsJson && workDir && (
                <DrawingParamsPanel
                  params={paramsJson}
                  mode={modelMode}
                  workDir={workDir}
                  originalPdfPath={originalPdfPath}
                  employeeId={employeeId}
                  onRebuildStarted={handleRebuildStarted}
                  onFieldFocus={setHighlightedParam}
                  highlightedKey={highlightedParam}
                  disabled={isRunning || selectionMode !== 'none'}
                />
              )}

              {activeTab === 'loadbc' && (
                <DrawingLoadBcPanel
                  mode={modelMode}
                  selectionMode={selectionMode}
                  selectedNodeIds={selection}
                  loadSets={loadSets}
                  bcSets={bcSets}
                  holeRbe={holeRbe}
                  rbe3Sets={rbe3Sets}
                  loadCases={loadCases}
                  onStartSelection={startSelection}
                  onCancelSelection={cancelSelection}
                  onCommitLoad={commitLoad}
                  onCommitBc={commitBc}
                  onCommitRbe3={commitRbe3}
                  onRemoveLoad={removeLoad}
                  onRemoveBc={removeBc}
                  onRemoveRbe3={removeRbe3}
                  onCreateHoleRbe={createHoleRbe}
                  onRemoveHoleRbe={removeHoleRbe}
                  onAddLoadCase={addLoadCase}
                  onRemoveLoadCase={removeLoadCase}
                  onRenameLoadCase={renameLoadCase}
                  onToggleLcBc={toggleLcBc}
                  onToggleLcLoad={toggleLcLoad}
                  disabled={isRunning}
                />
              )}

              {/* 해석 결과 / 실패 스트립 (스크롤 흐름) */}
              {(solveResult || solveError) && (
                <SolveResultStrip
                  result={solveResult}
                  error={solveError}
                  onDownload={downloadResult}
                />
              )}

              {/* 구조 해석 실행 — 사이드바 하단 고정(sticky)으로 항상 접근 가능 */}
              <div className="sticky bottom-0 z-10 -mx-1 px-1 pt-2 pb-1 bg-gradient-to-t from-slate-50 via-slate-50/95 to-transparent">
                <button
                  type="button"
                  onClick={handleSolve}
                  disabled={isRunning || bcSets.length === 0}
                  title={bcSets.length === 0 ? '경계조건을 최소 1개 이상 추가하세요.' : '하중/경계조건을 BDF에 반영해 Nastran 해석'}
                  className={`w-full py-2.5 rounded-xl font-bold text-sm flex items-center justify-center gap-2 transition-all ${
                    isRunning || bcSets.length === 0
                      ? 'bg-slate-100 text-slate-400 cursor-not-allowed'
                      : 'bg-indigo-600 text-white hover:bg-indigo-700 cursor-pointer shadow-md hover:shadow-lg'
                  }`}
                >
                  {isRunning && currentJobKind.current === 'solve'
                    ? <><RefreshCw size={15} className="animate-spin" /> 해석 중...</>
                    : <><Cpu size={15} /> 구조 해석 실행 (Nastran)</>}
                </button>
                {bcSets.length === 0 && !isRunning && (
                  <p className="text-[11px] text-amber-600 text-center mt-1">
                    경계조건을 최소 1개 이상 추가해야 해석할 수 있습니다.
                  </p>
                )}
              </div>
            </>
          )}
        </div>

        {/* 오른쪽 본문 영역 */}
        <div className={`flex-1 min-w-0 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden flex ${bookItem ? 'flex-col' : 'items-center justify-center'}`}>
          {bookItem && (
            <div className="px-4 h-11 shrink-0 border-b border-slate-200 flex items-center gap-3">
              <div role="tablist" aria-label="가운데 보기" className="inline-flex p-0.5 rounded-lg bg-slate-100 text-[12px] font-semibold">
                {[['shape', '형상'], ['result', '해석 결과']].map(([k, label]) => (
                  <button key={k} type="button" role="tab" aria-selected={centerView === k} onClick={() => setCenterView(k)}
                    disabled={k === 'result' && !resultInfo && !failureReason && !isRunning}
                    className={`px-3 h-7 rounded-md transition-colors ${centerView === k
                      ? 'bg-white text-[#002554] shadow-sm'
                      : 'text-slate-600 hover:text-slate-900 disabled:text-slate-400'}`}>
                    {label}
                  </button>
                ))}
              </div>
              <span className={`text-[12px] truncate ${centerView === 'result' && bookStale ? 'text-amber-800 font-semibold' : 'text-slate-500'}`}>
                {centerView === 'shape'
                  ? (bookStep === 'loads' ? '화살표 = 핀에 걸리는 하중, 빨간 빗금 = 고정' : '형상만 표시합니다. 메시는 해석 때 만듭니다')
                  : (bookStale ? '바꾸기 전 값의 결과입니다' : '')}
              </span>
              <button type="button" onClick={toggleBodyFull} title={bodyFull ? '전체 화면 끝내기 (Esc)' : '전체 화면'}
                className="ml-auto shrink-0 inline-flex items-center gap-1 rounded border border-slate-300 px-2 h-7 text-[12px] text-slate-700 hover:bg-slate-50">
                {bodyFull ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                {bodyFull ? '전체 화면 끝내기' : '전체 화면'}
              </button>
            </div>
          )}
          {bookItem && centerView === 'shape' ? (
            <div className="flex-1 min-h-0 w-full bg-slate-50"><LugWorkView work={work} showLoads={bookStep === 'loads'} /></div>
          ) : bookItem && !resultInfo && !failureReason ? (
            <div className="flex-1 flex flex-col items-center justify-center gap-2 text-[13px] text-slate-500">
              {isRunning ? <><Loader2 size={18} className="animate-spin text-slate-400" />{statusMessage || '해석 중...'}</> : '아직 해석 결과가 없습니다.'}
            </div>
          ) : failureReason ? (
            <FailurePanel
              reason={failureReason}
              resultEntries={resultEntries}
              analysisDbId={analysisDbId}
              onDownload={downloadResult}
              onReset={resetDrawingPage}
            />
          ) : resultInfo ? (
            <div className={`w-full flex flex-col min-h-0 ${bookItem ? 'flex-1' : 'h-full'}`}>
              {/* 해석 결과가 있으면 결과 머리 + 케이스별 최대 응력 표(2026-11-16), 없으면 변환 완료 머리 */}
              {hasResults ? (
                <SolveCaseSummary
                  rows={resultView.summaryRows}
                  labels={resultView.caseLabels}
                  selected={resultView.idx}
                  onSelect={setResultSubcaseIdx}
                  field={resultField}
                  onField={setResultField}
                  stale={!!bookItem && bookStale}
                  downloads={resultEntries.filter(([key]) => key === 'bdf').map(([, path]) => ['BDF', () => downloadResult(path)])}
                  onFocusElement={focusElement}
                  criteria={resultInfo?.engine === 'lugshell' ? resultInfo?.lugshell?.criteria : null}
                />
              ) : (
              <div className="px-5 py-3 border-b border-slate-100 flex items-center justify-between shrink-0">
                <div className="flex items-center gap-3">
                  <div className="inline-flex items-center justify-center w-8 h-8 rounded-lg bg-emerald-100">
                    <CheckCircle2 size={16} className="text-emerald-600" />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <h2 className="text-sm font-bold text-slate-800">변환 완료</h2>
                      {analysisDbId && (
                        <span className="text-[10px] text-slate-400 font-mono bg-slate-100 px-1.5 py-0.5 rounded">
                          ID {analysisDbId}
                        </span>
                      )}
                      {modelMode && (
                        <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded uppercase ${
                          modelMode === 'support'
                            ? 'bg-indigo-100 text-indigo-700'
                            : 'bg-blue-100 text-blue-700'
                        }`}>
                          {modelMode}
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-slate-500 mt-0.5">
                      {modelData
                        ? (isLugshell
                          ? '모델을 만들었습니다. 왼쪽 확인 항목을 본 뒤 해석하세요.'
                          : 'Shell 요소 모델 렌더링 완료 — 좌측 파라미터 편집 후 재구축 가능')
                        : resultInfo?.model_json ? '모델 JSON을 불러오는 중입니다...' : '3D 모델을 만들지 못했습니다.'}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  {resultEntries.filter(([key]) => ['bdf', 'model_json'].includes(key)).map(([key, path]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => downloadResult(path)}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-600 text-[11px] font-bold transition-colors"
                      title={`${key} 다운로드`}
                    >
                      <Download size={12} /> {key === 'bdf' ? 'BDF' : 'JSON'}
                    </button>
                  ))}
                </div>
              </div>
              )}
              <div className="flex-1 min-h-0 relative overflow-hidden">
                {modelLoadError ? (
                  <div className="h-full flex items-center justify-center text-sm text-rose-500 gap-2">
                    <AlertCircle size={16} />
                    {modelLoadError}
                  </div>
                ) : !resultInfo.model_json ? (
                  // BDF → 3D 모델 JSON 변환(nastran_bridge)이 실패한 결과 — 빈 3D 대신 이유와 할 일을 알린다(2026-11-16 실례: 콘솔 Ctrl+C 로 bridge 종료)
                  <div className="h-full flex flex-col items-center justify-center gap-2 px-6 text-center bg-slate-50">
                    <AlertCircle size={18} className="text-amber-700" />
                    <p className="text-[13px] font-semibold text-slate-800">3D 모델을 만들지 못했습니다</p>
                    <p className="text-[12px] text-slate-600 max-w-md">
                      BDF 는 만들었지만 화면용 모델 변환이 중간에 끊겼습니다.{hasResults ? ' 표의 값은 그대로 볼 수 있습니다.' : ''}
                      3D 로 보려면 {bookItem ? '[하중 및 경계]에서 [해석 실행]' : '변환'}을 한 번 더 하세요.
                    </p>
                  </div>
                ) : (
                  <ShellModelViewer
                    modelData={viewerModelData}
                    paramsJson={paramsJson}
                    mode={modelMode}
                    highlightParam={highlightedParam}
                    selectionMode={selectionMode}
                    selectedNodeIds={selection}
                    onSelectionChange={setSelection}
                    loadSets={loadSets}
                    bcSets={bcSets}
                    holeRbe={holeRbe}
                    rbe3Sets={rbe3Sets}
                    pinLoads={pinLoads}
                    swapYZ={modelMode === 'lug' && !isImageResult && !isLugshell}
                    resultField={hasResults ? resultField : 'none'}
                    elementValues={resultView?.elementValues || null}
                    valueRange={resultView?.valueRange || null}
                    valueLabel={resultView?.valueLabel || ''}
                    valueUnit={resultView?.valueUnit || ''}
                    focusRequest={hasResults ? focusRequest : null}
                    onFocusDone={() => setFocusRequest(null)}
                  />
                )}
                {isImageResult && referenceImageUrl && (
                  <div className="absolute right-3 bottom-3 z-20 w-52 rounded-xl border border-slate-700/70 bg-slate-950/90 shadow-2xl overflow-hidden">
                    <div className="px-2.5 py-1.5 flex items-center justify-between border-b border-slate-700/70">
                      <span className="text-[10px] font-bold text-slate-200 flex items-center gap-1.5">
                        <Image size={11} /> 원본 이미지
                      </span>
                      <span className="text-[9px] text-slate-400">참조</span>
                    </div>
                    <div className="bg-white p-1.5">
                      <img
                        src={referenceImageUrl}
                        alt="Original drawing reference"
                        loading="lazy"
                        decoding="async"
                        className="w-full max-h-40 object-contain"
                      />
                    </div>
                  </div>
                )}
              </div>

              {/* 해석 결과 테이블 (변위 + 쉘 von Mises) — 결과가 있을 때만 하단에 표시 */}
              {hasResults && (
                <div className="h-64 shrink-0 border-t border-slate-200">
                  <SolveResultsPanel
                    field={resultField}
                    caseLabel={resultView.caseLabels[resultView.idx]}
                    focusedElementId={focusedElementId}
                    onFocusElement={focusElement}
                    dispRows={resultView.dispRows}
                    stressRows={resultView.stressRows}
                  />
                </div>
              )}
            </div>
          ) : inputMode === 'image' && imageFile ? (
            <ImageInputPreview
              file={imageFile}
              previewUrl={imagePreviewUrl}
              referenceLength={imageReferenceLength}
            />
          ) : (
            /* 빈 상태 */
            <div className="text-center px-8 py-12 max-w-sm">
              <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-gradient-to-br from-blue-50 to-blue-100 mb-5">
                <Construction size={26} className="text-blue-500" />
              </div>
              <h2 className="text-base font-bold text-slate-700 mb-2">
                {inputMode === 'image' ? 'JPG/PNG 도면을 선택하세요' : 'PDF를 선택하고 변환을 실행하세요'}
              </h2>
              <p className="text-xs text-slate-500 leading-relaxed mb-5">
                {inputMode === 'image'
                  ? '좌측 JPG/PNG 탭에서 그림파일을 올리고 기준선 실제 길이를 입력하세요.'
                  : (
                    <>
                      좌측 <span className="font-semibold text-violet-600">카탈로그</span>에서 표준 도면을 둘러보거나,
                      직접 PDF를 업로드한 뒤 변환을 시작하세요.
                    </>
                  )}
              </p>
              <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-400">
                <div className="flex items-start gap-1.5 bg-slate-50 rounded-lg p-2.5 text-left">
                  {inputMode === 'image' ? <Image size={12} className="text-emerald-500 shrink-0 mt-0.5" /> : <FileSearch size={12} className="text-violet-400 shrink-0 mt-0.5" />}
                  <span>{inputMode === 'image' ? <>이미지 파일<br />직접 업로드</> : <>카탈로그에서<br />표준 도면 선택</>}</span>
                </div>
                <div className="flex items-start gap-1.5 bg-slate-50 rounded-lg p-2.5 text-left">
                  {inputMode === 'image' ? <Ruler size={12} className="text-emerald-500 shrink-0 mt-0.5" /> : <Upload size={12} className="text-blue-400 shrink-0 mt-0.5" />}
                  <span>{inputMode === 'image' ? <>기준 길이<br />mm 단위 입력</> : <>로컬 PDF<br />직접 업로드</>}</span>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <DrawingCatalogueModal
        isOpen={catalogueOpen}
        onClose={() => setCatalogueOpen(false)}
        onSelect={handleCatalogueSelect}
        onSelectBookPage={handleBookPageSelect}
        onEditBookParams={handleBookEdit}
        running={isRunning}
      />
    </div>
  );
}

/* ──────────────────────────────────────────────────────────────────────────
   변환 실패 패널 — 사용자 친화 메시지 + 해결책 + 진단 파일 다운로드
   ──────────────────────────────────────────────────────────────────────── */

/* ──────────────────────────────────────────────────────────────────────────
   구조 해석 결과 스트립 — Nastran 실행 결과(성공/실패) + 결과 파일 다운로드
   ──────────────────────────────────────────────────────────────────────── */

function ImageInputPreview({ file, previewUrl, referenceLength }) {
  return (
    <div className="w-full h-full flex flex-col min-h-0">
      <div className="px-5 py-3 border-b border-emerald-100 bg-gradient-to-r from-emerald-50 to-white flex items-center justify-between shrink-0">
        <div className="flex items-center gap-3">
          <div className="inline-flex items-center justify-center w-8 h-8 rounded-lg bg-emerald-100">
            <Image size={16} className="text-emerald-600" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-slate-800">이미지 도면 입력</h2>
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700">
                SEMI-AUTO
              </span>
            </div>
            <p className="text-[11px] text-slate-500 mt-0.5">
              기준선 두 점 지정과 치수 확인 후 구조해석 파라미터로 변환하는 워크플로우입니다.
            </p>
          </div>
        </div>
        <div className="text-right">
          <p className="text-[11px] font-bold text-slate-600 max-w-[240px] truncate">{file?.name}</p>
          <p className="text-[10px] text-slate-400">{formatBytes(file?.size)}</p>
        </div>
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-[1fr_260px]">
        <div className="min-w-0 bg-slate-950 flex items-center justify-center p-5">
          {previewUrl ? (
            <img
              src={previewUrl}
              alt="Uploaded drawing preview"
              loading="lazy"
              decoding="async"
              className="max-w-full max-h-full object-contain rounded-lg shadow-2xl"
            />
          ) : (
            <div className="text-xs text-slate-400">이미지 미리보기를 준비 중입니다.</div>
          )}
        </div>
        <aside className="border-l border-slate-200 bg-slate-50 p-4 space-y-3 overflow-y-auto">
          <div className="rounded-xl border border-emerald-200 bg-white p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-emerald-700 mb-2">
              <Ruler size={12} /> 스케일 기준
            </div>
            <div className="text-2xl font-bold text-slate-800 tracking-normal">
              {referenceLength ? `${referenceLength} mm` : '-'}
            </div>
            <p className="text-[10px] text-slate-500 leading-snug mt-1.5">
              이미지 위 기준선 두 점을 선택하면 이 값으로 픽셀-mm 변환계수가 계산됩니다.
            </p>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-bold text-slate-600 mb-2">
              <ScanLine size={12} /> 처리 예정 단계
            </div>
            <div className="space-y-2 text-[11px] text-slate-500">
              <div className="flex gap-2">
                <span className="font-mono text-emerald-600">01</span>
                <span>라인, 원, 홀 후보 추출</span>
              </div>
              <div className="flex gap-2">
                <span className="font-mono text-emerald-600">02</span>
                <span>치수 OCR 및 사용자 보정</span>
              </div>
              <div className="flex gap-2">
                <span className="font-mono text-emerald-600">03</span>
                <span>params JSON 생성 후 BDF 재구축</span>
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}

function SolveResultStrip({ result, error, onDownload }) {
  const entries = result
    ? Object.entries(result).filter(([, p]) => typeof p === 'string' && p)
    : [];
  const fileBtns = entries.filter(([k]) => ['f06', 'op2', 'log', 'diagnostic_json'].includes(k));
  const ok = !error;
  return (
    <div className={`rounded-xl border bg-white px-4 py-3 space-y-1.5 ${ok ? 'border-slate-200' : 'border-rose-300'}`}>
      <div className="flex items-center gap-1.5">
        {ok ? <FileCheck2 size={14} className="text-emerald-700" /> : <XCircle size={14} className="text-rose-700" />}
        <span className={`text-[12px] font-bold ${ok ? 'text-slate-800' : 'text-rose-800'}`}>
          {ok ? '해석 완료' : '구조 해석 실패'}
        </span>
      </div>
      {error && <p className="text-[12px] text-rose-800 leading-snug">{error}</p>}
      {ok && (
        <p className="text-[11px] text-slate-600 leading-snug">
          케이스별 최대 응력은 오른쪽 위 표에서, 응력 분포는 3D 에서 봅니다.
        </p>
      )}
      {fileBtns.length > 0 && (
        <p className="text-[11px] text-slate-500">
          파일 받기:{' '}
          {fileBtns.map(([key, path], i) => (
            <span key={key}>
              {i > 0 && <span className="text-slate-300"> · </span>}
              <button
                type="button"
                onClick={() => onDownload(path)}
                className="text-slate-700 underline underline-offset-2 hover:text-[#002554]"
              >
                {key === 'diagnostic_json' ? '진단 정보' : key.toUpperCase()}
              </button>
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

function FailurePanel({ reason, resultEntries, analysisDbId, onDownload, onReset }) {
  const diagnostic = resultEntries.find(([k]) => k === 'diagnostic_json');
  const reasonText = reason || 'BDF 변환에 실패했습니다.';
  return (
    <div className="w-full h-full flex flex-col min-h-0 overflow-auto">
      <div className="px-5 py-3 border-b border-rose-100 flex items-center justify-between shrink-0 bg-gradient-to-r from-rose-50 to-orange-50">
        <div className="flex items-center gap-3">
          <div className="inline-flex items-center justify-center w-9 h-9 rounded-full bg-rose-100">
            <AlertCircle size={19} className="text-rose-600" />
          </div>
          <div>
            <h2 className="text-sm font-bold text-rose-700">변환 실패</h2>
            <p className="text-[11px] text-rose-500 mt-0.5">서버에서 PDF → BDF 변환을 완료하지 못했습니다.</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {analysisDbId && <span className="text-[11px] text-slate-400 font-mono">ID {analysisDbId}</span>}
          {diagnostic && (
            <button
              type="button"
              onClick={() => onDownload(diagnostic[1])}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-rose-200 hover:bg-rose-100 text-rose-700 text-[11px] font-bold transition-colors"
              title="진단 정보 다운로드 (관리자 분석용)"
            >
              <Download size={13} /> diagnostic.json
            </button>
          )}
          <button
            type="button"
            onClick={onReset}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-slate-600 text-[11px] font-bold transition-colors"
          >
            <RotateCcw size={13} /> 다시 시도
          </button>
        </div>
      </div>

      <div className="p-6 space-y-4">
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3">
          <p className="text-[11px] font-bold text-rose-500 uppercase tracking-widest mb-1">실패 사유</p>
          <p className="text-sm font-semibold text-rose-700 leading-relaxed">{reasonText}</p>
        </div>

        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3">
          <div className="flex items-center gap-1.5 mb-2">
            <Lightbulb size={14} className="text-amber-600" />
            <p className="text-[11px] font-bold text-amber-700 uppercase tracking-widest">조치 방법</p>
          </div>
          <ul className="text-xs text-amber-900 leading-relaxed space-y-1.5">
            <li className="flex gap-2"><span className="text-amber-500">①</span>
              <span><b>DRM/보안 PDF</b>는 변환할 수 없습니다. 회사 DRM이 적용된 PDF는 해제 후 다시 업로드하세요.</span>
            </li>
            <li className="flex gap-2"><span className="text-amber-500">②</span>
              <span><b>스캔 이미지 PDF</b>는 지원하지 않습니다. 원본 CAD에서 출력된 <b>벡터 형식</b> PDF를 사용하세요.</span>
            </li>
            <li className="flex gap-2"><span className="text-amber-500">③</span>
              <span>현재 자동 인식하는 <b>치공구표준집 L형(lap) 러그</b> 도면인지, 여러 쪽 PDF라면 <b>쪽 번호</b>가 맞는지 확인하세요.</span>
            </li>
            <li className="flex gap-2"><span className="text-amber-500">④</span>
              <span>위 항목으로 해결이 안 되면 <b>diagnostic.json</b>을 다운로드하여 관리자에게 전달하세요.</span>
            </li>
          </ul>
        </div>

      </div>
    </div>
  );
}
