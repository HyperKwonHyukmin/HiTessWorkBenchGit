/**
 * '한 폴더에 모두 저장' — Truss Structural Assessment 결과(Excel, F06, OP2)를 고른 폴더 하나에 저장한다.
 *
 * 파일마다 저장 창이 뜨던 개별 버튼과 달리, 폴더를 한 번만 고르면 Electron main 이 서버에서 받아
 * 그 폴더에 바로 쓴다(electron/result-bundle.js, IPC 'results:saveBundle'). 같은 이름이 있으면 main 이
 * 덮어쓰기 전에 한 번 묻는다. 일부만 실패하면 실패한 것만 같은 폴더로 다시 받는다.
 * Electron 이 아닌 브라우저에서는 그리지 않는다(개별 버튼은 그대로 있다).
 *
 * @param {object} props
 * @param {Record<string, string>|null} props.resultInfo - 해석 기록의 result_info
 * @param {boolean} [props.disabled]
 * @param {() => void} [props.onSaved] - 한 파일이라도 저장했을 때
 * @param {() => void} [props.onFilesMissing] - 모든 파일이 404(보관 기간이 지나 서버에서 삭제)일 때
 * @param {'panel'|'inline'} [props.variant='panel'] - panel = 결과 파일 창 맨 위 상자, inline = 3단계 카드 안 버튼
 */
import { useEffect, useMemo, useState } from 'react';
import { FolderDown, FolderOpen, RefreshCw, CheckCircle2, AlertTriangle } from 'lucide-react';
import { API_BASE_URL } from '../../config';
import { getAuthHeaders, handleUnauthorized } from '../../utils/auth';
import { useToast } from '../../contexts/ToastContext';
import {
  buildAssessmentBundle, describeBundle, bundleFailureText, bundleProgressText,
} from '../../utils/assessmentBundle';

export default function AssessmentBundleSave({ resultInfo, disabled = false, onSaved, onFilesMissing, variant = 'panel' }) {
  const { showToast } = useToast();
  const supported = typeof window !== 'undefined' && typeof window.electron?.invoke === 'function';
  const items = useMemo(() => buildAssessmentBundle(resultInfo, API_BASE_URL), [resultInfo]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(null);
  const [outcome, setOutcome] = useState(null); // { dir, results: [{fileName, ok, status?, error?}] }

  // 다른 해석 결과로 바뀌면 지난 저장 결과를 지운다
  useEffect(() => { setOutcome(null); }, [resultInfo]);

  if (!supported || items.length === 0) return null;

  const run = async (subset, dir) => {
    setBusy(true);
    setProgress(null);
    const off = window.electron.onMessage?.('results:bundle-progress', setProgress) ?? (() => {});
    try {
      const res = await window.electron.invoke('results:saveBundle', {
        items: subset.map(({ url, fileName }) => ({ url, fileName })),
        headers: getAuthHeaders(),
        ...(dir ? { dir } : {}),
      });
      if (res == null) {
        showToast('이 WorkBench 버전은 한 폴더 저장을 지원하지 않습니다. 최신 버전으로 업데이트해 주세요.', 'warning');
        return;
      }
      if (res.canceled) return;
      if (!Array.isArray(res.results)) {
        showToast(res.error || '저장하지 못했습니다.', 'error');
        return;
      }
      // 실패한 것만 다시 받았으면 앞 결과에 덮어 합친다
      const merged = dir && outcome
        ? outcome.results.map((r) => res.results.find((n) => n.fileName === r.fileName) ?? r)
        : res.results;
      setOutcome({ dir: res.dir, results: merged });
      const saved = res.results.filter((r) => r.ok).length;
      const failed = res.results.length - saved;
      if (saved > 0) onSaved?.();
      if (res.results.some((r) => r.status === 401)) handleUnauthorized(401);
      if (!dir && res.results.length > 0 && res.results.every((r) => r.status === 404)) {
        onFilesMissing?.(); // 개별 버튼이 404 때 그러듯 창을 '파일 없음' 으로
        return;
      }
      if (failed === 0) showToast(`${saved}개 파일을 한 폴더에 저장했습니다.`, 'success');
      else showToast(`${saved}개 저장, ${failed}개는 받지 못했습니다.`, saved > 0 ? 'warning' : 'error');
    } catch (error) {
      console.error('result bundle save failed:', error);
      showToast('저장 중 오류가 났습니다.', 'error');
    } finally {
      off();
      setBusy(false);
      setProgress(null);
    }
  };

  const failedNames = new Set((outcome?.results ?? []).filter((r) => !r.ok).map((r) => r.fileName));
  const savedCount = (outcome?.results ?? []).filter((r) => r.ok).length;
  const retryItems = items.filter((it) => failedNames.has(it.fileName));
  const openFolder = () => { window.electron.invoke('shell:openPath', outcome.dir); };

  const button = (
    <button
      type="button"
      onClick={() => run(items)}
      disabled={disabled || busy}
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg bg-blue-700 font-semibold text-white hover:bg-blue-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer ${variant === 'panel' ? 'w-full px-4 py-2.5 text-sm' : 'px-3 py-1.5 text-xs'}`}
    >
      {busy ? <RefreshCw size={variant === 'panel' ? 15 : 13} className="animate-spin" aria-hidden="true" /> : <FolderDown size={variant === 'panel' ? 15 : 13} aria-hidden="true" />}
      {busy ? '저장 중' : '한 폴더에 모두 저장'}
    </button>
  );

  const status = (busy || outcome) && (
    <div className="mt-2 space-y-1.5 text-xs" aria-live="polite">
      {busy && <p className="font-mono text-slate-600">{bundleProgressText(progress) || '폴더를 고르세요'}</p>}
      {!busy && outcome && (
        <>
          {savedCount > 0 && (
            <p className="flex flex-wrap items-center gap-2 text-emerald-700">
              <CheckCircle2 size={13} className="shrink-0" aria-hidden="true" />
              <span className="font-semibold">{savedCount}개 저장</span>
              <span className="min-w-0 truncate font-mono text-slate-600" title={outcome.dir}>{outcome.dir}</span>
              <button type="button" onClick={openFolder} className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer">
                <FolderOpen size={12} aria-hidden="true" /> 폴더 열기
              </button>
            </p>
          )}
          {failedNames.size > 0 && (
            <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900">
              <p className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle size={13} aria-hidden="true" /> {failedNames.size}개를 받지 못했습니다
              </p>
              <ul className="mt-1 space-y-0.5">
                {outcome.results.filter((r) => !r.ok).map((r) => (
                  <li key={r.fileName}><span className="font-mono">{r.fileName}</span>: {bundleFailureText(r)}</li>
                ))}
              </ul>
              {retryItems.length > 0 && (
                <button type="button" onClick={() => run(retryItems, outcome.dir)} className="mt-1.5 inline-flex items-center gap-1 rounded border border-amber-300 bg-white px-2 py-0.5 font-semibold text-amber-900 hover:bg-amber-100 cursor-pointer">
                  <RefreshCw size={12} aria-hidden="true" /> 받지 못한 것만 다시 받기
                </button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );

  if (variant === 'inline') {
    return <div className="flex flex-col items-end">{button}{status}</div>;
  }
  return (
    <div className="rounded-xl border border-blue-200 bg-blue-50/60 p-4">
      <p className="text-sm font-bold text-slate-800">한 폴더에 모두 저장</p>
      <p className="mb-3 mt-0.5 text-xs text-slate-600">{describeBundle(items)}를 고른 폴더 하나에 저장합니다. 저장 창은 폴더를 고를 때 한 번만 뜹니다.</p>
      {button}
      {status}
    </div>
  );
}
