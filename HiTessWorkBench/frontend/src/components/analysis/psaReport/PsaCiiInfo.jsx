// PSA 보고서 그림 — Line 에 짝지은 CII 의 모델 정보 요약과 엑셀 받기(2026-11-26).
// 요약은 서버 /cii-info(services/psa_cii_info.py cii_summary), 엑셀 13시트는 /cii-excel. 절점과 요소 전체 표는 화면에 두지 않고 엑셀로 본다.
import React, { useEffect, useState } from 'react';
import { Loader2, FileDown } from 'lucide-react';
import { getPsaCiiInfo, getPsaCiiExcel } from '../../../api/psaReport';

const SECTION_ROWS = 8; // 단면은 길이 비중이 큰 것부터 — 나머지는 엑셀 '단면' 시트

const errorText = (err, fallback) => {
  const d = err?.response?.data?.detail;
  return typeof d === 'string' && d ? d : fallback;
};

function Card({ title, children }) {
  return (
    <div className="min-w-0 rounded-md border border-slate-200 bg-white px-3 py-2">
      <p className="mb-1 text-xs font-bold text-slate-800">{title}</p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">{children}</dl>
    </div>
  );
}
const Row = ({ k, v }) => (
  <>
    <dt className="whitespace-nowrap text-slate-500">{k}</dt>
    <dd className="min-w-0 break-words text-slate-900">{v}</dd>
  </>
);

export default function PsaCiiInfo({ workspace, file }) {
  const [state, setState] = useState({ data: null, loading: true, error: '' });
  const [excel, setExcel] = useState({ busy: false, error: '' });
  useEffect(() => {
    let alive = true;
    setState({ data: null, loading: true, error: '' });
    getPsaCiiInfo(workspace, file)
      .then(data => { if (alive) setState({ data, loading: false, error: '' }); })
      .catch(err => { if (alive) setState({ data: null, loading: false, error: errorText(err, '정보를 읽지 못했습니다.') }); });
    return () => { alive = false; };
  }, [workspace, file]);

  const download = async () => {
    setExcel({ busy: true, error: '' });
    try {
      const blob = await getPsaCiiExcel(workspace, file);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${String(file).split('/').pop().replace(/\.cii$/i, '')}_CII 정보.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      setExcel({ busy: false, error: '' });
    } catch (err) {
      // 오류 본문도 Blob — detail 을 꺼낸다
      let msg = '엑셀을 만들지 못했습니다.';
      if (err?.response?.data instanceof Blob) {
        try { msg = JSON.parse(await err.response.data.text())?.detail || msg; } catch { /* JSON 아님 */ }
      }
      setExcel({ busy: false, error: msg });
    }
  };

  const s = state.data;
  const U = s?.units || {};
  const len = (v) => (U.len === 'mm' ? `${(v / 1000).toLocaleString('ko-KR', { maximumFractionDigits: 1 })} m` : `${v} ${U.len || ''}`);
  const shares = (items, unit) => (items?.length ? items.map(it => `${it.value}${unit ? ` ${unit}` : ''} (${it.share}%)`).join(', ') : '-');
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-semibold text-slate-700">CII 정보: {file}{s ? ` (${s.unitSystem || '단위계 모름'}, 수직축 ${s.vertical})` : ''}</p>
        <div className="flex items-center gap-2">
          {excel.error && <span className="text-xs font-semibold text-red-800">{excel.error}</span>}
          <button
            type="button"
            onClick={download}
            disabled={excel.busy || !s}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2.5 text-xs font-semibold text-slate-800 hover:bg-slate-100 disabled:cursor-wait disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50"
          >
            {excel.busy ? <Loader2 size={13} className="animate-spin" aria-hidden="true" /> : <FileDown size={13} aria-hidden="true" />}
            엑셀로 받기 (13시트)
          </button>
        </div>
      </div>
      {state.loading && <p className="text-xs text-blue-800">CII 를 읽는 중입니다.</p>}
      {state.error && <p className="text-xs font-semibold text-red-800">{state.error}</p>}
      {s && (
        <>
          <div className="grid gap-2 md:grid-cols-3">
            <Card title="모델">
              <Row k="요소, 절점" v={`${s.elements.toLocaleString()}개, ${s.nodes.toLocaleString()}개`} />
              <Row k="배관 길이" v={len(s.length)} />
              <Row k="끝단, 분기 절점" v={`${s.ends}개, ${s.branches}개`} />
              <Row k="끊긴 조각" v={s.pieces > 1 ? `${s.pieces}개(따로 떨어진 배관이 있음)` : '없음'} />
            </Card>
            <Card title="운전 조건">
              <Row k="온도 T1~T9" v={s.temps.length ? `${s.temps.join(' ~ ')} ${U.temp}` : '-'} />
              <Row k="압력 최대" v={s.pressure != null ? `${s.pressure} ${U.pres}` : '-'} />
              {s.hydro != null && <Row k="수압시험" v={`${s.hydro} ${U.pres}`} />}
              <Row k="유체 밀도" v={shares(s.densities, U.dens)} />
              <Row k="단열 두께" v={shares(s.insulation, U.len)} />
              <Row k="재질 번호" v={s.materials.length ? s.materials.map(m => `${m.value}${m.name ? ` ${m.name}` : ''} (${m.share}%)`).join(', ') : '-'} />
            </Card>
            <Card title="지지와 부품">
              <Row k="지지" v={`${s.supports.reduce((n, x) => n + x.count, 0)}개(${s.supportNodes}개 절점): ${s.supports.map(x => `${x.type} ${x.count}`).join(', ') || '-'}`} />
              <Row k="엘보, 리듀서" v={`${s.parts.bends}개, ${s.parts.reducers}개`} />
              <Row k="Rigid" v={Object.entries(s.parts.rigids).map(([k, v]) => `${k} ${v}`).join(', ') || '없음'} />
              <Row k="신축이음, Tee" v={`${s.parts.expjts}개, ${s.parts.tees}개`} />
              {s.loads.ok
                ? <Row k="강제 변위, 집중 하중" v={`${s.loads.disp}개, ${s.loads.forc}개 절점`} />
                : <Row k="하중 구역" v="옛 형식 CII 라 읽지 않음" />}
              {s.loads.uniform.length > 0 && (
                <Row k="등분포" v={s.loads.uniform.map(u => `${[u.x, u.y, u.z].find(x => x) ?? 0} ${u.unit}(${['X', 'Y', 'Z'][[u.x, u.y, u.z].findIndex(x => x)] || '-'})`).join(', ')} />
              )}
            </Card>
          </div>
          <div className="mt-2 overflow-x-auto rounded-md border border-slate-200 bg-white">
            <table className="w-full border-collapse text-xs">
              <thead>
                <tr className="bg-slate-100 text-left text-slate-700">
                  {['외경', '두께', 'Schedule', '요소 수', '길이', '길이 비중'].map(h => <th key={h} className="px-2 py-1 font-semibold">{h}{h === '외경' || h === '두께' ? ` (${U.len})` : ''}</th>)}
                </tr>
              </thead>
              <tbody>
                {s.sections.slice(0, SECTION_ROWS).map(x => (
                  <tr key={`${x.od}-${x.wall}`} className="border-t border-slate-100">
                    <td className="px-2 py-0.5 tabular-nums">{x.od}</td>
                    <td className="px-2 py-0.5 tabular-nums">{x.wall}</td>
                    <td className="px-2 py-0.5">{x.sch || <span className="text-slate-400">표에 없음</span>}</td>
                    <td className="px-2 py-0.5 tabular-nums">{x.count}</td>
                    <td className="px-2 py-0.5 tabular-nums">{len(x.length)}</td>
                    <td className="px-2 py-0.5 tabular-nums">{x.share}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {s.sections.length > SECTION_ROWS && (
              <p className="border-t border-slate-100 px-2 py-1 text-xs text-slate-500">단면 {s.sections.length}개 중 길이가 긴 {SECTION_ROWS}개만 보입니다. 나머지는 엑셀 '단면' 시트에 있습니다.</p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
