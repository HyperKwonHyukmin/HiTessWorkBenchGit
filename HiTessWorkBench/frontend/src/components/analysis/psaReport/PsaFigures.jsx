// PSA 평가보고서 — 보고서 그림 단계.
// 호선마다 다른 그림(P&ID, Hogging/Sagging, Line 별 배관 모델, 노즐 하중 표)은 그림 파일로 받는다.
// 그림 폴더를 통째로 올리면 서버가 파일 이름으로 자리를 맞춘다(규칙 = 백엔드 psa_report_docx.py match_figure).
// 파일 이름 = 보고서 그림(표) 제목 그대로(2026-11-19 사용자 결정). 번호, 대소문자, 띄어쓰기, 기호는 보지 않는다.
// 없는 그림은 보고서 그 자리에 '[ Figure not provided ]' 가 찍힌다.
import React, { useEffect, useState } from 'react';
import { CheckCircle2, XCircle, FolderOpen, RefreshCw, Loader2, Copy, Check, ImagePlus, Box, FileUp, Info, Ruler } from 'lucide-react';
import { FolderPickButton, ExcelPickButton, ExcelDropZone } from './PsaInputTables';
import PsaCiiViewer from './PsaCiiViewer';
import PsaCiiInfo from './PsaCiiInfo';
import PsaIsoViewer from './PsaIsoViewer';
import PsaIsoBundle from './PsaIsoBundle';
import { VIEW_PRESETS, createOffscreenCiiRenderer } from './ciiScene.js';
import { ciiPlan } from '../../../utils/ciiGeometry.js';
import { ciiForLine, CII_MATCH_REASON, lineModelCount, modelLabel, splitCiiFiles } from '../../../utils/psaReport';
import { getPsaCiiModel } from '../../../api/psaReport';

const GRID = 'border border-slate-200';

// 서버 자리 → { number: 'Figure 1.1' | '6장', name: 파일 이름으로 쓸 제목 }. 옛 서버(caption 없음)는 hint 를 그대로.
const slotName = (s) => (s.caption
  ? { number: String(s.label || '').replace(s.caption, '').trim(), name: s.caption }
  : { number: s.label, name: String(s.hint || '').replace(/\.png$/i, '') });

/** 파일 이름 칸 — 제목을 눌러 복사(탐색기에서 이름 바꿀 때 붙여 넣기) */
function NameCell({ name }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(name);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 복사가 막히면 글자를 직접 고르면 된다
    }
  };
  return (
    <div className="flex items-center gap-1.5">
      <span className="min-w-0 select-all break-words text-slate-900">{name}</span>
      <button
        type="button"
        onClick={copy}
        aria-label={`'${name}' 복사`}
        title="파일 이름 복사"
        className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-slate-500 hover:bg-slate-100 hover:text-blue-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
      >
        {copied ? <Check size={13} className="text-emerald-700" aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      </button>
    </div>
  );
}
const th = `${GRID} bg-slate-100 px-3 py-2 text-left align-bottom text-xs font-semibold text-slate-700`;

/**
 * status = 서버 응답 { slots: [{slot, label, hint, file}], unmatched: [파일] } 또는 null(아직 모름)
 * folder = input.figureFolder, upload = { doneFiles, totalFiles } 또는 undefined
 */
const REASON_TEXT = (line, m, match) => {
  if (m.by === 'name' && m.supportsDiffer) return `${CII_MATCH_REASON.name}. 지지 절점은 엑셀과 다름(같은 모델인지 확인)`;
  if (m.by) return CII_MATCH_REASON[m.by];
  if (!line.folder?.target) return '결과 엑셀을 먼저 올리세요';
  if (m.candidates?.length > 1) return `후보 ${m.candidates.length}개(지지 절점이 같음) — 골라 주세요`;
  if (!match?.ciis?.length) return 'CII 없음';
  return '맞는 CII 없음(Job 이름, 파일 이름, 지지 절점 모두 다름)';
};

/**
 * CII → Line 별 배관 모델 그림. 서버가 짝지은 CII 를 보여 주고(바꿀 수 있음), [3D 보기]에서 돌려 보고 캡처하면
 * 'Piping model for <Line>' 그림으로 들어간다. 모델이 여럿인 옛 Line(TD06 한 줄에 4모델)은 Line 을 나눠야 넣을 수 있다.
 */
function CiiModelSection({ workspace, lines, slots, cii, onAddCii, onRefreshCii, onChooseCii, onCapture }) {
  const match = cii?.match;
  const [viewer, setViewer] = useState(null); // { title, file, figureName }
  const [model, setModel] = useState({ data: null, loading: false, error: '' });
  const [openInfo, setOpenInfo] = useState(null); // 정보를 펼친 Line uid
  const [iso, setIso] = useState(null); // { file, line } — ISO 도면 창
  // 한 번에 만들기(2026-11-26 — Line 마다 3D 창을 열어 캡처하던 수고를 줄인다). 화면 밖에서 차례로 그려 한 번에 올린다.
  const [view, setView] = useState('iso1');
  const [batch, setBatch] = useState({ running: false, done: 0, total: 0, current: '', errors: [], made: null, confirmAll: false });
  useEffect(() => {
    if (!batch.confirmAll) return undefined;
    const t = setTimeout(() => setBatch(b => ({ ...b, confirmAll: false })), 6000);
    return () => clearTimeout(t);
  }, [batch.confirmAll]);
  useEffect(() => {
    if (!viewer?.file || !workspace) return undefined;
    let alive = true;
    setModel({ data: null, loading: true, error: '' });
    getPsaCiiModel(workspace, viewer.file)
      .then(data => { if (alive) setModel({ data, loading: false, error: '' }); })
      .catch(err => {
        const d = err?.response?.data?.detail;
        if (alive) setModel({ data: null, loading: false, error: typeof d === 'string' && d ? d : '서버에 연결하지 못했거나 읽지 못했습니다.' });
      });
    return () => { alive = false; };
  }, [viewer?.file, workspace]);

  const rows = lines.filter(l => lineModelCount(l) === 1).map(l => {
    const label = modelLabel(l, 0);
    const slot = slots.find(s => s.slot === `model:${label}`);
    return { line: l, label, figureName: slot?.caption || `Piping model for ${label}`, figureFile: slot?.file || '', m: ciiForLine(l, match) };
  });
  const files = (match?.ciis || []).map(c => c.file);
  const multiModel = lines.filter(l => lineModelCount(l) > 1);
  const ready = rows.filter(r => r.m.file).length;
  const drawn = rows.filter(r => r.figureFile).length;
  const drawable = rows.filter(r => r.m.file);
  const missingRows = drawable.filter(r => !r.figureFile);
  const runBatch = async (targets) => {
    if (!targets.length || batch.running || !workspace) return;
    setBatch({ running: true, done: 0, total: targets.length, current: '', errors: [], made: null, confirmAll: false });
    const files = [];
    const errors = [];
    let renderer = null;
    try {
      renderer = createOffscreenCiiRenderer();
      for (let i = 0; i < targets.length; i += 1) {
        const t = targets[i];
        setBatch(b => ({ ...b, done: i, current: t.label }));
        try {
          const data = await getPsaCiiModel(workspace, t.m.file);
          const blob = await renderer.render(ciiPlan(data), { view });
          files.push(new File([blob], `${t.figureName}.png`, { type: 'image/png' }));
        } catch (err) {
          const d = err?.response?.data?.detail;
          errors.push(`${t.label}(${typeof d === 'string' && d ? d : err?.message || '읽지 못함'})`);
        }
      }
      if (files.length) await onCapture(files);
    } catch (err) {
      errors.push(`그리기 준비 실패(${err?.message || err})`);
    } finally {
      renderer?.dispose();
      setBatch({ running: false, done: targets.length, total: targets.length, current: '', errors, made: files.length, confirmAll: false });
    }
  };
  return (
    <div className="mb-6">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-900">배관 모델 그림: CAESAR II 중립 파일(.cii)로 그리기</p>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-700">
            CII 를 끌어 놓거나 고르면 Line 과 짝지어(엑셀 Job 이름 = CII 파일 이름, 아니면 CII 파일 이름 = Line No., 아니면 지지 절점이 모두 같은 것) CAESAR 모양으로 그립니다.
            [3D 보기]에서 방향을 맞추고 캡처하면 그 Line 의 'Piping model for …' 그림이 됩니다(먼저 올린 같은 그림은 캡처로 바뀝니다).
            짝지은 CII 의 온도, 압력, 밀도, 유체, 단열, 재질, 두께는 입력 칸에 초록으로 채워집니다(직접 고친 파란 칸은 그대로).
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <ExcelPickButton
            multiple
            accept=".cii"
            onPick={(fl) => onAddCii?.(Array.from(fl))}
            disabled={cii?.uploading}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-800 hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            <FileUp size={15} aria-hidden="true" /> {cii?.uploading ? 'CII 올리는 중' : 'CII 파일 선택'}
          </ExcelPickButton>
          <button
            type="button"
            onClick={onRefreshCii}
            disabled={cii?.loading || !workspace}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg px-2 text-sm font-semibold text-blue-700 hover:bg-blue-50 disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            {cii?.loading ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <RefreshCw size={14} aria-hidden="true" />} 다시 짝짓기
          </button>
        </div>
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2">
        <span className="text-sm font-semibold text-slate-800">모델 그림 한 번에 만들기</span>
        <label className="flex items-center gap-1.5 text-xs text-slate-700">
          보기 방향
          <select
            value={view}
            onChange={e => setView(e.target.value)}
            disabled={batch.running}
            className="h-8 rounded border border-slate-300 bg-white px-1.5 text-xs text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            {VIEW_PRESETS.map(p => <option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
        </label>
        <button
          type="button"
          onClick={() => runBatch(missingRows)}
          disabled={!missingRows.length || batch.running}
          className="inline-flex h-8 items-center gap-1.5 rounded-md bg-brand-blue px-3 text-xs font-bold text-white hover:bg-brand-blue-dark disabled:bg-slate-200 disabled:text-slate-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
        >
          {batch.running ? <Loader2 size={13} className="animate-spin" aria-hidden="true" /> : <ImagePlus size={13} aria-hidden="true" />}
          빠진 그림 만들기 ({missingRows.length})
        </button>
        <button
          type="button"
          onClick={() => (batch.confirmAll ? runBatch(drawable) : setBatch(b => ({ ...b, confirmAll: true })))}
          disabled={!drawable.length || batch.running}
          className={`inline-flex h-8 items-center rounded-md border px-3 text-xs font-semibold disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50 ${
            batch.confirmAll ? 'border-amber-400 bg-amber-50 text-amber-900' : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-50'}`}
        >
          {batch.confirmAll ? `한 번 더 누르면 ${drawable.length}개를 모두 바꿉니다` : '모두 다시 만들기'}
        </button>
        <span role="status" className={`min-w-0 text-xs ${batch.errors.length ? 'font-semibold text-red-800' : batch.running ? 'font-semibold text-blue-800' : 'text-slate-600'}`}>
          {batch.running ? `그리는 중 ${batch.done + 1}/${batch.total} (${batch.current})`
            : batch.made != null ? `${batch.made}개를 만들어 넣었습니다.${batch.errors.length ? ` 못 만든 것: ${batch.errors.join(', ')}` : ''}`
              : '모양을 다듬고 싶은 Line 만 [3D 보기]에서 캡처하면 그 그림이 대신 들어갑니다.'}
        </span>
      </div>
      <PsaIsoBundle workspace={workspace} items={drawable.map(r => ({ label: r.label, file: r.m.file }))} />
      <p role="status" className={`mb-2 text-sm font-semibold ${cii?.error ? 'text-red-800' : cii?.loading ? 'text-blue-800' : 'text-slate-700'}`}>
        {cii?.error ? `짝짓지 못했습니다: ${cii.error}`
          : cii?.loading ? 'Line 결과 엑셀과 CII 를 읽어 짝짓는 중입니다(수 초).'
            : !match ? (workspace ? 'CII 를 올리면 짝지은 결과가 나옵니다.' : '결과 엑셀이나 CII 를 올리면 시작합니다.')
              : `CII ${files.length}개 — Line ${rows.length}개 중 ${ready}개에 짝지었습니다. 모델 그림은 ${rows.length}개 중 ${drawn}개 있습니다.`}
      </p>
      <div className="overflow-x-auto rounded-lg border border-slate-300 bg-white">
        <table className="w-full table-fixed border-collapse border-hidden text-sm" style={{ minWidth: 760 }}>
          <colgroup><col style={{ width: 96 }} /><col style={{ width: '30%' }} /><col /><col style={{ width: 92 }} /><col style={{ width: 256 }} /></colgroup>
          <thead>
            <tr>
              <th className={th}>Line</th><th className={th}>CII 파일</th><th className={th}>짝지은 근거</th><th className={th}>모델 그림</th><th className={th}><span className="sr-only">동작</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && <tr><td colSpan={5} className={`${GRID} px-3 py-3 text-slate-500`}>Line 이 없습니다.</td></tr>}
            {rows.map(({ line, label, figureName, figureFile, m }) => (
              <React.Fragment key={line.uid}>
              <tr>
                <th scope="row" className={`${GRID} px-3 py-1.5 text-left text-xs font-semibold text-slate-800`}>{label}</th>
                <td className={`${GRID} px-2 py-1`}>
                  <select
                    value={m.file || ''}
                    onChange={e => onChooseCii?.(line.uid, e.target.value)}
                    disabled={!files.length}
                    aria-label={`${label} CII 파일`}
                    className="h-8 w-full truncate rounded border border-slate-300 bg-white px-1.5 text-sm text-slate-900 disabled:bg-slate-50 disabled:text-slate-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
                  >
                    <option value="">{files.length ? '선택 안 함' : 'CII 없음'}</option>
                    {files.map(f => <option key={f} value={f}>{f}</option>)}
                  </select>
                </td>
                <td className={`${GRID} px-3 py-1.5 text-xs ${m.by === 'supports' || m.supportsDiffer ? 'font-semibold text-amber-900' : m.file ? 'text-slate-700' : 'text-slate-500'}`}>
                  {REASON_TEXT(line, m, match)}
                  {(match?.ciis || []).find(c => c.file === m.file)?.inputs?.notes?.map(n => (
                    <span key={n} className="mt-0.5 block font-normal text-slate-500">{n}</span>
                  ))}
                </td>
                <td className={`${GRID} px-3 py-1.5 text-xs`}>
                  {figureFile
                    ? <span className="inline-flex items-center gap-1 font-semibold text-emerald-700" title={figureFile}><CheckCircle2 size={13} aria-hidden="true" />있음</span>
                    : <span className="inline-flex items-center gap-1 font-semibold text-red-700"><XCircle size={13} aria-hidden="true" />없음</span>}
                </td>
                <td className={`${GRID} px-2 py-1`}>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      disabled={!m.file}
                      aria-expanded={openInfo === line.uid}
                      onClick={() => setOpenInfo(o => (o === line.uid ? null : line.uid))}
                      className={`inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-md border px-2 text-xs font-semibold disabled:border-slate-200 disabled:bg-slate-50 disabled:text-slate-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50 ${
                        openInfo === line.uid ? 'border-blue-300 bg-blue-50 text-blue-800' : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-50'}`}
                    >
                      <Info size={13} aria-hidden="true" /> 정보
                    </button>
                    <button
                      type="button"
                      disabled={!m.file}
                      onClick={() => setIso({ file: m.file, line: label })}
                      title="CII 로 ISO 도면을 그려 보고 PDF 로 받습니다"
                      className="inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-md border border-slate-300 bg-white px-2 text-xs font-semibold text-slate-800 hover:bg-slate-50 disabled:border-slate-200 disabled:bg-slate-50 disabled:text-slate-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
                    >
                      <Ruler size={13} aria-hidden="true" /> ISO
                    </button>
                    <button
                      type="button"
                      disabled={!m.file}
                      onClick={() => setViewer({ title: `${figureName}`, file: m.file, figureName })}
                      className="inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-md bg-brand-blue px-2 text-xs font-bold text-white hover:bg-brand-blue-dark disabled:bg-slate-200 disabled:text-slate-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
                    >
                      <Box size={13} aria-hidden="true" /> 3D 보기
                    </button>
                  </div>
                </td>
              </tr>
              {openInfo === line.uid && m.file && (
                <tr>
                  <td colSpan={5} className={`${GRID} px-2 py-2`}>
                    <PsaCiiInfo workspace={workspace} file={m.file} />
                  </td>
                </tr>
              )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      </div>
      {match?.errors?.length > 0 && (
        <p className="mt-2 text-xs font-semibold text-red-800">
          읽지 못한 CII {match.errors.length}개: {match.errors.slice(0, 4).map(e => `${e.file}(${e.error})`).join(', ')}
        </p>
      )}
      {multiModel.length > 0 && (
        <p className="mt-2 text-xs text-slate-600">
          모델이 여럿인 Line({multiModel.map(l => l.lineNo).join(', ')})은 여기서 그릴 수 없습니다. 엑셀을 모델마다 따로(예: TD-06_1.xlsx) 올리면 Line 이 나뉩니다.
        </p>
      )}
      {iso && <PsaIsoViewer workspace={workspace} file={iso.file} line={iso.line} onClose={() => setIso(null)} />}
      {viewer && (
        <PsaCiiViewer
          title={viewer.title}
          ciiFile={viewer.file}
          model={model.data}
          loading={model.loading}
          error={model.error}
          figureName={viewer.figureName}
          onCapture={async (f) => { await onCapture(f); setViewer(null); }}
          onClose={() => setViewer(null)}
        />
      )}
    </div>
  );
}

export default function PsaFigures({
  status, loading, error, folder, upload, onPick, onAddFiles, onRefresh, hasWorkspace,
  workspace, lines = [], cii, onAddCii, onRefreshCii, onChooseCii,
}) {
  const allSlots = status?.slots || [];
  // 한 모델 Line 의 배관 모델 그림은 위 CII 표에서 캡처하고 상태도 거기서 본다 — 아래 표에는 나머지(P&ID, Hogging, Bending, 노즐 표, 여러 모델 Line)만
  const ciiLabels = new Set(lines.filter(l => lineModelCount(l) === 1).map(l => `model:${modelLabel(l, 0)}`));
  const slots = allSlots.filter(s => !ciiLabels.has(s.slot));
  const missing = slots.filter(s => !s.file);
  const uploading = !!folder?.uploading;
  // 끌어 놓은 것 중 CII 는 CII 폴더로, 나머지는 그림으로
  const onDropFiles = (fileList) => {
    const { ciis, rest } = splitCiiFiles(fileList);
    if (ciis.length) onAddCii?.(ciis);
    if (rest.length || !ciis.length) onAddFiles(rest);
  };
  return (
    <ExcelDropZone onFiles={onDropFiles} disabled={uploading || cii?.uploading} message="놓으면 그림을 더합니다(같은 이름은 바꿈). CII 는 모델 그림용으로 올립니다">
    <section>
      <CiiModelSection
        workspace={workspace}
        lines={lines}
        slots={allSlots}
        cii={cii}
        onAddCii={onAddCii}
        onRefreshCii={onRefreshCii}
        onChooseCii={onChooseCii}
        onCapture={async (f) => { await onAddFiles(Array.isArray(f) ? f : [f]); }}
      />
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-900">그 밖의 그림 올리기: 여기로 끌어 놓기, 파일 여러 개 선택, 폴더 선택</p>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-700">
            그림 파일 이름을 <b>보고서 그림 제목 그대로</b> 붙인 폴더를 고르세요(아래 표의 '파일 이름', 확장자 png, jpg, bmp, gif).
            예: Piping & Instrument Diagram for Cargo System.png. 앞에 'Figure 1.1' 같은 번호를 붙여도 되고 대소문자와 띄어쓰기는 보지 않습니다.
            배관 모델 그림은 위 표에서 CII 로 캡처합니다(직접 만든 'Piping model for TD01.png' 를 여기 올려도 위 표에 '있음'으로 잡힙니다).
            <span className="mt-0.5 block">파일을 고르거나 끌어 놓으면 있던 그림에 더하고(같은 이름은 바꿈), 폴더를 고르면 그 폴더의 그림으로 모두 바꿉니다.</span>
            {folder?.name && <span className="mt-0.5 block font-semibold">지금 올라간 그림: {folder.name === '그림 파일' ? '' : `${folder.name}, `}파일 {folder.fileCount}개</span>}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          <ExcelPickButton
            multiple
            accept=".png,.jpg,.jpeg,.bmp,.gif"
            onPick={onAddFiles}
            disabled={uploading}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-brand-blue px-4 text-sm font-bold text-white hover:bg-brand-blue-dark disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            <ImagePlus size={15} aria-hidden="true" />
            {uploading ? `올리는 중 ${upload ? `${upload.doneFiles}/${upload.totalFiles}` : ''}` : '그림 파일 선택'}
          </ExcelPickButton>
          <FolderPickButton
            onPick={onPick}
            disabled={uploading}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-800 hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            <FolderOpen size={15} aria-hidden="true" /> 폴더 선택
          </FolderPickButton>
        </div>
      </div>

      <div className="mb-2 flex items-center justify-between gap-2">
        <p
          role="status"
          className={`text-sm font-semibold ${error ? 'text-red-800' : loading || uploading ? 'text-blue-800' : missing.length ? 'text-amber-900' : 'text-emerald-800'}`}
        >
          {error ? `그림을 확인하지 못했습니다: ${error}`
            : loading || uploading ? '그림을 확인하는 중입니다.'
              : !status ? (hasWorkspace ? '그림 자리를 확인하려면 [다시 확인]을 누르세요.' : '입력을 시작하면 그림 자리가 나옵니다.')
                : missing.length ? `배관 모델 말고 그림 ${slots.length}개 중 ${missing.length}개가 없습니다. 없는 그림은 보고서에 [ Figure not provided ] 로 찍힙니다.`
                  : `배관 모델 말고 그림 ${slots.length}개가 모두 있습니다.`}
        </p>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading || !hasWorkspace}
          className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2 text-sm font-semibold text-blue-700 hover:bg-blue-50 disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
        >
          {loading ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <RefreshCw size={14} aria-hidden="true" />} 다시 확인
        </button>
      </div>

      <div className="overflow-x-auto rounded-lg border border-slate-300 bg-white">
        <table className="w-full table-fixed border-collapse border-hidden text-sm" style={{ minWidth: 680 }}>
          <colgroup><col style={{ width: 96 }} /><col /><col style={{ width: '32%' }} /></colgroup>
          <thead>
            <tr><th className={th}>보고서 자리</th><th className={th}>파일 이름 (보고서 제목 그대로, 확장자 제외)</th><th className={th}>찾은 파일</th></tr>
          </thead>
          <tbody>
            {slots.length === 0 && (
              <tr><td colSpan={3} className={`${GRID} px-3 py-3 text-slate-500`}>아직 그림 자리를 모릅니다.</td></tr>
            )}
            {slots.map(s => (
              <tr key={s.slot}>
                <th scope="row" className={`${GRID} px-3 py-1.5 text-left text-xs font-semibold text-slate-700`}>{slotName(s).number}</th>
                <td className={`${GRID} px-3 py-1.5`}><NameCell name={slotName(s).name} /></td>
                <td className={`${GRID} px-3 py-1.5`}>
                  {s.file ? (
                    <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-700" title={s.file}>
                      <CheckCircle2 size={14} aria-hidden="true" /><span className="truncate">{s.file}</span>
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 font-semibold text-red-700">
                      <XCircle size={14} aria-hidden="true" />없음
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {status?.unmatched?.length > 0 && (
        <p className="mt-2 text-xs text-slate-600">
          자리를 못 찾은 그림 {status.unmatched.length}개: {status.unmatched.slice(0, 6).join(', ')}{status.unmatched.length > 6 ? ' …' : ''}. 이름을 표의 '파일 이름'(보고서 제목)으로 바꿔 다시 올리세요.
        </p>
      )}
      <p className="mt-2 text-xs text-slate-500">
        좌표계, Manifold 하중 방향, Stress range factor 그림은 사내 공통이라 서식 그림을 그대로 씁니다. Figure 2.1(Hogging and sagging)은 서식의 두 그림 자리를 그림 한 장으로 받습니다.
      </p>
    </section>
    </ExcelDropZone>
  );
}
