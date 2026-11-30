// PSA 보고서 그림 — Line ISO 도면 보기와 PDF 받기(2026-11-26).
// 서버가 CII 로 시트를 그린다(services/psa_cii_iso.py: 지지와 앵커 절점 번호, 시트당 18개, 밀집 구간 상세도, 시트가 여럿이면 key plan).
// 화면은 시트 PNG 를 넘겨 보고, [PDF 받기]는 같은 그림을 A3 가로 벡터 PDF 로 받는다(서버가 방금 그린 것을 잠깐 기억해 다시 그리지 않음).
import React, { useEffect, useState } from 'react';
import { X, Loader2, FileDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { getPsaCiiIso, getPsaCiiIsoPdf } from '../../../api/psaReport';

// 서버가 이유(detail)를 주면 그것, 없으면 무엇이 끊겼는지(시간 초과, 연결, 응답 코드)를 붙인다.
export const detailOf = async (err, fallback) => {
  const res = err?.response;
  if (!res) {
    return err?.code === 'ECONNABORTED'
      ? `${fallback} 서버 응답을 5분 넘게 기다리다 멈췄습니다. 다른 Line 의 ISO 를 그리는 중이면 끝난 뒤 다시 열어 주세요.`
      : `${fallback} 서버와 연결이 끊겼습니다(${err?.message || '네트워크 오류'}).`;
  }
  let detail = res.data?.detail;
  if (res.data instanceof Blob) {
    try { detail = JSON.parse(await res.data.text())?.detail; } catch { detail = ''; }
  }
  return typeof detail === 'string' && detail ? detail : `${fallback} (서버 응답 ${res.status})`;
};

export function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export default function PsaIsoViewer({ workspace, file, line, onClose }) {
  const [state, setState] = useState({ pages: [], loading: true, error: '' });
  const [idx, setIdx] = useState(0);
  const [pdf, setPdf] = useState({ busy: false, error: '' });
  useEffect(() => {
    let alive = true;
    setState({ pages: [], loading: true, error: '' });
    setIdx(0);
    getPsaCiiIso(workspace, file, line)
      .then(d => { if (alive) setState({ pages: d.pages || [], loading: false, error: '' }); })
      .catch(async err => { if (alive) setState({ pages: [], loading: false, error: await detailOf(err, 'ISO 도면을 그리지 못했습니다.') }); });
    return () => { alive = false; };
  }, [workspace, file, line]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
      else if (e.key === 'ArrowRight') setIdx(i => Math.min(i + 1, Math.max(0, state.pages.length - 1)));
      else if (e.key === 'ArrowLeft') setIdx(i => Math.max(0, i - 1));
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, state.pages.length]);

  const download = async () => {
    setPdf({ busy: true, error: '' });
    try {
      saveBlob(await getPsaCiiIsoPdf(workspace, file, line), `${line} ISO.pdf`);
      setPdf({ busy: false, error: '' });
    } catch (err) {
      setPdf({ busy: false, error: await detailOf(err, 'PDF 를 만들지 못했습니다.') });
    }
  };

  const page = state.pages[idx];
  const navBtn = 'inline-flex h-8 w-8 items-center justify-center rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50';
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4" role="dialog" aria-modal="true" aria-label={`${line} ISO 도면`}>
      <div className="flex h-[92vh] w-[min(1500px,96vw)] flex-col overflow-hidden rounded-xl bg-white shadow-2xl">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
          <div className="min-w-0">
            <p className="truncate text-sm font-bold text-slate-900">{line} ISO 도면</p>
            <p className="truncate text-xs text-slate-600">CII: {file}{state.pages.length ? `, 시트 ${state.pages.length}장` : ''}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {pdf.error && <span className="text-xs font-semibold text-red-800">{pdf.error}</span>}
            <button
              type="button"
              onClick={download}
              disabled={pdf.busy || !state.pages.length}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-brand-blue px-4 text-sm font-bold text-white hover:bg-brand-blue-dark disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
            >
              {pdf.busy ? <Loader2 size={15} className="animate-spin" aria-hidden="true" /> : <FileDown size={15} aria-hidden="true" />}
              PDF 받기
            </button>
            <button type="button" onClick={onClose} aria-label="닫기" className="inline-flex h-9 w-9 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50">
              <X size={18} aria-hidden="true" />
            </button>
          </div>
        </header>
        <div className="flex min-h-0 flex-1">
          <nav className="w-52 shrink-0 overflow-y-auto border-r border-slate-200 bg-slate-50 p-2" aria-label="시트">
            {state.pages.map((p, i) => (
              <button
                key={p.title}
                type="button"
                onClick={() => setIdx(i)}
                aria-current={i === idx ? 'page' : undefined}
                className={`mb-1 block w-full rounded-md px-2.5 py-1.5 text-left text-xs font-semibold focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50 ${
                  i === idx ? 'bg-blue-100 text-blue-900' : 'text-slate-700 hover:bg-slate-100'}`}
              >
                {p.title}
              </button>
            ))}
          </nav>
          <main className="flex min-w-0 flex-1 flex-col">
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-slate-100 p-3">
              {state.loading && (
                <p className="inline-flex items-center gap-2 text-sm font-semibold text-blue-800">
                  <Loader2 size={16} className="animate-spin" aria-hidden="true" /> ISO 도면을 그리는 중입니다. 표기 절점이 많은 Line 은 처음 한 번 1분쯤 걸리고(3441 TD03 55장 약 60초), 다른 Line 을 그리는 중이면 그 뒤에 차례로 그립니다.
                </p>
              )}
              {state.error && <p className="text-sm font-semibold text-red-800">{state.error}</p>}
              {page && <img src={`data:image/png;base64,${page.png}`} alt={page.title} className="max-h-full max-w-full bg-white shadow" />}
            </div>
            {state.pages.length > 1 && (
              <div className="flex items-center justify-center gap-3 border-t border-slate-200 py-2">
                <button type="button" className={navBtn} onClick={() => setIdx(i => Math.max(0, i - 1))} disabled={idx === 0} aria-label="이전 시트">
                  <ChevronLeft size={16} aria-hidden="true" />
                </button>
                <span className="text-xs font-semibold text-slate-700">{idx + 1} / {state.pages.length}</span>
                <button type="button" className={navBtn} onClick={() => setIdx(i => Math.min(state.pages.length - 1, i + 1))} disabled={idx >= state.pages.length - 1} aria-label="다음 시트">
                  <ChevronRight size={16} aria-hidden="true" />
                </button>
              </div>
            )}
          </main>
        </div>
      </div>
    </div>
  );
}
