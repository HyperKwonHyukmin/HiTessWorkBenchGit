// PSA 보고서 그림 — 모든 Line 의 ISO 도면을 PDF 하나로 받기(2026-11-26 사용자 지시 '버튼 한 번에 PDF 전체').
// 요청 하나로 다 그리면 3441 TD 9개 기준 약 2분이라 화면의 5분 제한에 가깝고 진행이 안 보인다.
// 그래서 Line 을 하나씩 서버에 그리게 하고(/cii-iso-ready, 이미 본 Line 은 서버가 기억해 바로 넘어감) 마지막에 잇는다(/cii-iso-bundle, 책갈피 = Line, 시트).
// 만드는 동안은 전체 화면 창으로 지난 시간과 Line 별 진행을 보여 준다(2026-11-26 사용자 지시). 창이 화면을 덮어 도중에 단계를 옮겨 작업이 끊기는 일도 막는다.
import React, { useEffect, useRef, useState } from 'react';
import { FileDown, Loader2, Square, CheckCircle2, XCircle, Circle, X } from 'lucide-react';
import { getPsaCiiIsoReady, getPsaCiiIsoBundle } from '../../../api/psaReport';
import { detailOf, saveBlob } from './PsaIsoViewer';

const IDLE = { phase: 'idle', rows: [], startedAt: 0, endedAt: 0, mergeAt: 0, result: null, mergeError: '' };
const MERGE = 'PDF 잇기';

// 초 → '1분 05초' / '42초'
export const fmtSecs = (ms) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s >= 60 ? `${Math.floor(s / 60)}분 ${String(s % 60).padStart(2, '0')}초` : `${s}초`;
};

const isCancel = (err) => err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';

export default function PsaIsoBundle({ workspace, items }) {
  const [state, setState] = useState(IDLE);
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(Date.now());
  const ctrl = useRef(null);
  const dialogRef = useRef(null);
  const running = state.phase === 'draw' || state.phase === 'merge';

  useEffect(() => () => { ctrl.current?.abort(); }, []);
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);
  useEffect(() => { if (open) dialogRef.current?.focus(); }, [open]);
  useEffect(() => {
    if (!open || running) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, running]);

  const patchRow = (i, patch) => setState(s => ({ ...s, rows: s.rows.map((r, k) => (k === i ? { ...r, ...patch } : r)) }));

  const run = async () => {
    if (running || !items.length || !workspace) return;
    const ac = new AbortController();
    ctrl.current = ac;
    const t0 = Date.now();
    setNow(t0);
    setOpen(true);
    setState({ ...IDLE, phase: 'draw', startedAt: t0, rows: items.map(it => ({ ...it, status: 'wait', t0: 0, ms: 0, sheets: 0, error: '' })) });
    const ok = [];
    for (let i = 0; i < items.length; i += 1) {
      const it = items[i];
      const ts = Date.now();
      patchRow(i, { status: 'run', t0: ts });
      try {
        const r = await getPsaCiiIsoReady(workspace, it.file, it.label, { signal: ac.signal });
        ok.push({ ...it, sheets: r.sheets || 0 });
        patchRow(i, { status: 'ok', ms: Date.now() - ts, sheets: r.sheets || 0 });
      } catch (err) {
        if (isCancel(err)) {
          patchRow(i, { status: 'wait', t0: 0 });
          setState(s => ({ ...s, phase: 'stopped', endedAt: Date.now() }));
          return;
        }
        patchRow(i, { status: 'fail', ms: Date.now() - ts, error: await detailOf(err, '그리지 못함') });
      }
    }
    if (!ok.length) {
      setState(s => ({ ...s, phase: 'done', endedAt: Date.now() }));
      return;
    }
    setState(s => ({ ...s, phase: 'merge', mergeAt: Date.now() }));
    try {
      const { blob, filename, skipped } = await getPsaCiiIsoBundle(workspace, ok.map(it => ({ file: it.file, line: it.label })), { signal: ac.signal });
      saveBlob(blob, filename);
      const skippedBy = new Map(skipped.map(s => [s.line, s.error]));
      const made = ok.filter(it => !skippedBy.has(it.label));
      setState(s => ({
        ...s,
        phase: 'done',
        endedAt: Date.now(),
        rows: s.rows.map(r => (skippedBy.has(r.label) ? { ...r, status: 'fail', error: skippedBy.get(r.label) } : r)),
        result: { lines: made.length, sheets: made.reduce((n, it) => n + it.sheets, 0), filename },
      }));
    } catch (err) {
      if (isCancel(err)) {
        setState(s => ({ ...s, phase: 'stopped', endedAt: Date.now() }));
        return;
      }
      const msg = await detailOf(err, '실패');
      setState(s => ({ ...s, phase: 'done', endedAt: Date.now(), mergeError: msg }));
    }
  };

  const total = state.rows.length;
  const finished = state.rows.filter(r => r.status === 'ok' || r.status === 'fail').length;
  const failed = state.rows.filter(r => r.status === 'fail');
  const current = state.rows.find(r => r.status === 'run');
  const elapsed = (state.endedAt || now) - state.startedAt;
  // 막대: Line 하나당 같은 몫, 잇기는 마지막 한 칸
  const pct = !total ? 0 : state.phase === 'done' ? 100 : Math.round((finished / (total + 1)) * 100);

  const headline = state.phase === 'draw'
    ? (current ? `${current.label} 그리는 중 (${finished + 1}/${total}), 이 Line ${fmtSecs(now - current.t0)}째` : '준비 중')
    : state.phase === 'merge'
      ? `Line PDF 를 하나로 잇는 중 (${fmtSecs(now - state.mergeAt)}째)`
      : state.phase === 'stopped'
        ? `${finished}개 Line 까지 그리고 멈췄습니다. 다시 받으면 그려 둔 Line 은 바로 넘어갑니다.`
        : state.result
          ? `${state.result.lines}개 Line, ${state.result.sheets}장을 '${state.result.filename}' 로 받았습니다.${failed.length ? ` ${failed.map(r => r.label).join(', ')} 은 빠졌습니다(아래 이유).` : ''}`
          : 'PDF 를 만들지 못했습니다.';

  const inline = running
    ? `만드는 중 ${Math.min(finished + 1, total)}/${total}`
    : state.phase === 'done' && state.result
      ? `마지막으로 받은 파일: '${state.result.filename}' (${state.result.lines}개 Line, ${state.result.sheets}장)`
      : 'Line 마다 그린 뒤 책갈피(Line, 시트)가 있는 PDF 하나로 받습니다. 이미 본 Line 은 바로 넘어갑니다.';

  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <span className="text-sm font-semibold text-slate-800">ISO 도면 한 번에 받기</span>
        <button
          type="button"
          onClick={run}
          disabled={!items.length || running || !workspace}
          className="inline-flex h-8 items-center gap-1.5 rounded-md bg-brand-blue px-3 text-xs font-bold text-white hover:bg-brand-blue-dark disabled:bg-slate-200 disabled:text-slate-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
        >
          {running ? <Loader2 size={13} className="animate-spin" aria-hidden="true" /> : <FileDown size={13} aria-hidden="true" />}
          전체 ISO PDF ({items.length}개 Line)
        </button>
        <span className="min-w-0 text-xs text-slate-600">{inline}</span>
      </div>

      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4">
          <div
            ref={dialogRef}
            tabIndex={-1}
            role="dialog"
            aria-modal="true"
            aria-labelledby="psa-iso-bundle-title"
            className="flex max-h-[88vh] w-[min(560px,94vw)] flex-col overflow-hidden rounded-xl bg-white shadow-2xl focus:outline-none"
          >
            <header className="flex items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div className="min-w-0">
                <h2 id="psa-iso-bundle-title" className="text-base font-bold text-slate-900">전체 ISO PDF 만들기</h2>
                <p className="mt-0.5 text-xs text-slate-600">{total}개 Line 을 차례로 그린 뒤 책갈피가 있는 PDF 하나로 잇습니다.</p>
              </div>
              {!running && (
                <button type="button" onClick={() => setOpen(false)} aria-label="닫기" className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50">
                  <X size={18} aria-hidden="true" />
                </button>
              )}
            </header>

            <section className="border-b border-slate-200 px-5 py-4">
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-xs font-semibold text-slate-600">{running ? '지난 시간' : '걸린 시간'}</span>
                <span className="text-2xl font-bold tabular-nums text-slate-900">{fmtSecs(elapsed)}</span>
              </div>
              <div
                className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={pct}
                aria-label="진행률"
              >
                <div className={`h-full rounded-full transition-[width] duration-500 ${state.phase === 'stopped' ? 'bg-slate-400' : failed.length || state.mergeError ? 'bg-amber-500' : 'bg-brand-blue'}`} style={{ width: `${pct}%` }} />
              </div>
              <p role="status" aria-live="polite" className={`mt-2 text-sm font-semibold ${running ? 'text-blue-800' : state.result ? 'text-emerald-800' : 'text-slate-800'}`}>
                {headline}
              </p>
              {running && <p className="mt-1 text-xs text-slate-600">처음 그리는 Line 은 수십 초 걸립니다(3441 TD03 55장 약 50초). 이미 본 Line 은 바로 넘어갑니다.</p>}
              {state.mergeError && <p className="mt-1 text-xs font-semibold text-red-800">PDF 잇기 실패: {state.mergeError}</p>}
            </section>

            <ol className="min-h-0 flex-1 overflow-y-auto px-5 py-2" aria-label="Line 별 진행">
              {[...state.rows, { label: MERGE, status: state.phase === 'merge' ? 'run' : state.phase === 'done' && state.result ? 'ok' : state.mergeError ? 'fail' : 'wait', merge: true }].map((r) => (
                <li key={r.label} className="flex items-start gap-2.5 border-b border-slate-100 py-1.5 last:border-b-0">
                  <span className="mt-0.5 shrink-0">
                    {r.status === 'run' && <Loader2 size={15} className="animate-spin text-blue-700" aria-label="진행 중" />}
                    {r.status === 'ok' && <CheckCircle2 size={15} className="text-emerald-700" aria-label="완료" />}
                    {r.status === 'fail' && <XCircle size={15} className="text-red-700" aria-label="실패" />}
                    {r.status === 'wait' && <Circle size={15} className="text-slate-300" aria-label="대기" />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className={`text-sm font-semibold ${r.status === 'wait' ? 'text-slate-500' : 'text-slate-900'}`}>{r.label}</span>
                      <span className="shrink-0 text-xs tabular-nums text-slate-600">
                        {r.merge
                          ? (r.status === 'run' ? fmtSecs(now - state.mergeAt) : '')
                          : r.status === 'run' ? fmtSecs(now - r.t0)
                            : r.status === 'ok' ? `${r.sheets}장, ${r.ms < 1000 ? '그려 둔 것' : fmtSecs(r.ms)}`
                              : r.status === 'fail' ? '빠짐' : ''}
                      </span>
                    </div>
                    {r.error && <p className="text-xs text-red-800">{r.error}</p>}
                  </div>
                </li>
              ))}
            </ol>

            <footer className="flex items-center justify-end gap-2 border-t border-slate-200 px-5 py-3">
              {running ? (
                <button
                  type="button"
                  onClick={() => ctrl.current?.abort()}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
                >
                  <Square size={13} aria-hidden="true" /> 멈춤
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="inline-flex h-9 items-center rounded-lg bg-brand-blue px-4 text-sm font-bold text-white hover:bg-brand-blue-dark focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
                >
                  닫기
                </button>
              )}
            </footer>
          </div>
        </div>
      )}
    </>
  );
}
