/// <summary>
/// 대시보드 '선박 App 지도'(내 작업 아래, 참고 지표 위) (2026-12-07, 시안 7판을 옮김).
/// 절개 LNG 운반선 그림에서 구역을 누르면 그 구역의 App 이 그림 아래에 나온다. '내 해석 기록' 보기는
/// 올해 내 해석 건수를 구역별 농도로 칠한다. 자료와 계산은 utils/shipAppMap.js, 그림은 assets/shipMap/.
/// 입력 규칙: 다가간 상태에서 고른 구역 밖(다른 구역, 빈 곳)을 누르면 전체 지도로, 보이는 다른 구역의 이름표를
/// 누르면 그 구역으로. Esc 는 대시보드가 보일 때만 받는다(앱 페이지는 keep-alive 라 window 단축키가 겹친다).
/// </summary>
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, ChevronRight, Lock, Ship } from 'lucide-react';
import { getAnalysisHistory } from '../../api/analysis';
import { findAppByProgramName } from '../../contexts/DashboardContext';
import { DashboardSectionTitle } from './dashboardShared';
import MAP from '../../assets/shipMap/zones.json';
import {
  HEAT_ALPHA, MAP_H, MAP_W, SHIP_ZONES, ZONE_LABEL_AT,
  aggregateMyRuns, fetchRunsSince, heatScale, layoutFor, runStatusTone, zoneAtUV, zoneRunCount,
} from '../../utils/shipAppMap';
import { isServiceActive } from '../../utils/appCatalogueGroups';
import './ShipAppMap.css';

const IMG = import.meta.glob('../../assets/shipMap/*.webp', { eager: true, query: '?url', import: 'default' });
const img = (name) => IMG[`../../assets/shipMap/${name}.webp`];
const MODE_KEY = 'workbench:dashboard-shipmap-mode';
const MODE_LABEL = { File: 'File-Based', Interactive: 'Interactive', Parametric: 'Parametric', Productivity: 'Productivity' };
const MODE_CLS = { File: 'sam-m-file', Interactive: 'sam-m-int', Parametric: 'sam-m-par', Productivity: 'sam-m-pro' };
const LAYERS = ['veil', 'fill', 'edge'];
const yearStart = () => new Date(new Date().getFullYear(), 0, 1).getTime();
const monthDay = (t) => { const d = new Date(t); return `${d.getMonth() + 1}/${d.getDate()}`; };
const reducedMotion = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/** 이름 뒤 조사: 영문으로 끝나면 띄어 쓴다('Deck 에도'). */
const alsoText = (names) => (names.length ? `${names.join(', ')}${/[A-Za-z]$/.test(names[names.length - 1]) ? ' ' : ''}에도 있음` : '');

const ModeSwitch = ({ value, onChange }) => (
  <div className="inline-flex rounded-lg bg-slate-100 p-0.5" role="group" aria-label="보기 전환">
    {[['apps', 'App 지도'], ['mine', '내 해석 기록']].map(([id, label]) => (
      <button
        key={id}
        type="button"
        aria-pressed={value === id}
        onClick={() => onChange(id)}
        className={`rounded-md px-2 py-1 text-xs font-bold transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 ${
          value === id ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-500 hover:text-slate-800'
        }`}
      >
        {label}
      </button>
    ))}
  </div>
);

const AppTile = ({ app, index, zoneId, zones, mine, record, onOpen }) => {
  const dev = app.devStatus && app.devStatus !== 'Active';
  const also = alsoText(zones.filter(z => z.id !== zoneId && z.apps.some(a => a.title === app.title)).map(z => z.name));
  let foot;
  if (!mine) foot = <span>{MODE_LABEL[app.mode] || app.mode}</span>;
  else if (!record) foot = <span className="sam-rc none">아직 내 기록이 없습니다</span>;
  else {
    const [word, tone] = runStatusTone(record.last?.status);
    foot = (
      <>
        <span className="sam-rc num">내 기록 <b>{record.count}건</b></span>
        {record.last && <span className="num">최근 {monthDay(record.last.time)} <em className={tone}>{word}</em></span>}
      </>
    );
  }
  return (
    <li style={{ '--i': index }}>
      <button type="button" className={`sam-app ${MODE_CLS[app.mode] || MODE_CLS.File}`} title={app.description} onClick={() => onOpen(app.title)}>
        <span className="sam-body">
          <b>{app.title}</b>
          <span className="sam-ds">{app.description}</span>
        </span>
        <span className="sam-foot">
          <span className="sam-fm">
            {dev && <span className="sam-devb"><Lock size={11} aria-hidden="true" />개발 중</span>}
            {foot}
            {also && <span className="g">{also}</span>}
          </span>
          <span className="sam-go">열기<ArrowRight size={14} aria-hidden="true" /></span>
        </span>
      </button>
    </li>
  );
};

export default function ShipAppMap({ catalogue, admin, employeeId, active, refreshKey, onOpenApp, onAllApps }) {
  const [mode, setMode] = useState(() => {
    try { return localStorage.getItem(MODE_KEY) === 'mine' ? 'mine' : 'apps'; } catch { return 'apps'; }
  });
  const [zone, setZone] = useState(null);
  const [hover, setHover] = useState(null);
  const [out, setOut] = useState(false);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [live, setLive] = useState('');
  // 내 기록: null = 아직 안 받음, { loading } / { error } / { byApp, total }
  const [runs, setRuns] = useState(null);
  const stageRef = useRef(null);
  const frameRef = useRef(null);
  const panelRef = useRef(null);
  const headRef = useRef(null);
  const labelRefs = useRef({});
  const focusNext = useRef(null);

  // 카탈로그에 있는 App 만(관리자가 숨긴 앱, 이름이 바뀐 앱은 빠진다).
  // 개발 중 App 은 관리자에게만 보인다(2026-12-08 사용자 지시). App 이 하나도 없는 구역은 이름표를 숨기고 고를 수 없다.
  const zones = useMemo(() => {
    const byTitle = new Map((catalogue || []).filter(a => admin || isServiceActive(a)).map(a => [a.title, a]));
    return SHIP_ZONES.map(z => ({ ...z, apps: z.apps.map(t => byTitle.get(t)).filter(Boolean) }));
  }, [catalogue, admin]);
  const zoneOf = useCallback((id) => zones.find(z => z.id === id), [zones]);
  const usable = useMemo(() => zones.filter(z => z.apps.length), [zones]);
  const isUsable = useCallback((id) => !!id && usable.some(z => z.id === id), [usable]);
  const mapApps = useMemo(() => [...new Map(zones.flatMap(z => z.apps).map(a => [a.title, a])).values()], [zones]);

  const mine = mode === 'mine';
  const byApp = runs?.byApp;
  const countOf = useCallback((z) => zoneRunCount(z.apps.map(a => a.title), byApp), [byApp]);
  const scale = useMemo(() => heatScale(zones.map(countOf)), [zones, countOf]);
  const ready = !!byApp;

  // ── 내 기록 받기: '내 해석 기록'을 처음 열 때, 그리고 새 작업이 끝나 이력이 바뀌면 다시 ──
  const loadRuns = useCallback(() => {
    if (!employeeId) return () => {};
    let cancelled = false;
    setRuns(prev => (prev?.byApp ? prev : { loading: true }));
    const since = yearStart();
    fetchRunsSince((skip, limit) => getAnalysisHistory(employeeId, skip, limit), since)
      .then(items => {
        if (cancelled) return;
        setRuns(aggregateMyRuns(items, p => findAppByProgramName(p)?.title || null, since));
      })
      // 다시 받기가 실패해도 이미 그린 기록은 남긴다(서버 재시작 중 작업 완료 등). 처음 받기 실패만 오류 문구.
      .catch(() => { if (!cancelled) setRuns(prev => (prev?.byApp ? prev : { error: true })); });
    return () => { cancelled = true; };
  }, [employeeId]);
  const lastKey = useRef(null);
  useEffect(() => {
    if (mode !== 'mine') return undefined;
    if (runs?.byApp && lastKey.current === refreshKey) return undefined;
    lastKey.current = refreshKey;
    return loadRuns();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, refreshKey, loadRuns]);

  const changeMode = (m) => {
    setMode(m);
    try { localStorage.setItem(MODE_KEY, m); } catch { /* 이번 화면에서만 */ }
  };

  // ── 무대 크기 ──
  useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el) return undefined;
    const measure = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const lay = useMemo(() => layoutFor(MAP, size.w, size.h, zone), [size.w, size.h, zone]);

  // ── 고르기, 돌아오기 ──
  const reveal = () => {
    requestAnimationFrame(() => {
      const r = panelRef.current?.getBoundingClientRect();
      if (r && r.bottom > window.innerHeight) panelRef.current.scrollIntoView({ block: 'end', behavior: reducedMotion() ? 'auto' : 'smooth' });
    });
  };
  const select = (id, byKey) => {
    const z = zoneOf(id);
    if (!z || !z.apps.length) return;
    setZone(id); setHover(null); setOut(false);
    setLive(`${z.name}, ${mine ? `내 기록 ${countOf(z)}건` : `App ${z.apps.length}개`}`);
    focusNext.current = byKey ? 'detail' : null;
    reveal();
  };
  const reset = (byKey) => {
    if (!zone) return;
    focusNext.current = byKey ? zone : null;
    setZone(null); setOut(false); setLive('전체 지도');
  };
  useEffect(() => {
    const f = focusNext.current;
    if (!f) return;
    focusNext.current = null;
    if (f === 'detail') headRef.current?.focus({ preventScroll: true });
    else labelRefs.current[f]?.focus({ preventScroll: true });
  }, [zone]);

  // Esc: 대시보드가 보이고 열린 창이 없을 때만
  useEffect(() => {
    if (!active || !zone) return undefined;
    const onKey = (e) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      if (document.querySelector('[aria-modal="true"], [role="dialog"]')) return;
      reset(true);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, zone]);
  useEffect(() => { if (!active) { setHover(null); setOut(false); } }, [active]);
  // 카탈로그가 늦게 바뀌어 고른 구역의 App 이 모두 빠지면 전체 지도로 돌아간다
  useEffect(() => { if (zone && !isUsable(zone)) setZone(null); }, [zone, isUsable]);

  // ── 그림 위 위치 → 구역 ──
  const zoneAt = (cx, cy) => {
    const r = frameRef.current?.getBoundingClientRect();
    if (!r || !r.width) return null;
    return zoneAtUV(MAP, (cx - r.left) / r.width, (cy - r.top) / r.height);
  };
  const onMove = (e) => {
    const t = e.target.closest?.('.sam-lbl');
    if (t) { setOut(false); setHover(t.dataset.z); return; }
    if (e.target.closest?.('.sam-bar') || e.target.closest?.('.sam-density')) { setOut(false); setHover(null); return; }
    const id = zoneAt(e.clientX, e.clientY);
    // 확대 중에는 그림 어디를 눌러도(고른 구역을 다시 눌러도) 전체 지도로 돌아간다(2026-12-10 사용자 요청)
    if (zone) { setOut(true); setHover(null); } else setHover(isUsable(id) ? id : null);
  };
  const onClick = (e) => {
    if (e.target.closest?.('.sam-bar') || e.target.closest?.('.sam-density') || e.target.closest?.('.sam-lbl')) return;
    const id = zoneAt(e.clientX, e.clientY);
    if (zone) { reset(false); return; }
    if (isUsable(id)) select(id, false);
  };
  const onLabel = (e, id) => {
    const byKey = e.detail === 0;
    if (!byKey) e.currentTarget.blur();
    if (zone === id) { reset(byKey); return; }   // 고른 구역의 이름표를 다시 누르면 전체 지도로
    select(id, byKey);
  };

  // ── 그리기 값 ──
  const heat = mine && !zone && ready;
  const cur = zone ? zoneOf(zone) : null;
  const activeCount = mapApps.filter(isServiceActive).length;
  let meta;
  if (!mine) meta = activeCount === mapApps.length ? `App ${mapApps.length}개` : `App ${mapApps.length}개, 운영 중 ${activeCount}개`;
  else if (ready) meta = `올해 내 해석 ${runs.total}건`;
  else if (runs?.error) meta = '';
  else meta = '불러오는 중';

  const zoneBadge = (z) => (mine ? (ready ? `${countOf(z)}건` : '') : `${z.apps.length}개`);

  let panel;
  if (cur) {
    const order = [...cur.apps];
    if (mine && ready) order.sort((a, b) => (byApp[b.title]?.count || 0) - (byApp[a.title]?.count || 0));
    panel = (
      <>
        <div className="sam-zh">
          <h3 ref={headRef} tabIndex={-1}>{cur.name}</h3>
          <p className="num">{cur.blurb}{mine ? (ready ? `, 내 기록 ${countOf(cur)}건` : '') : `, App ${cur.apps.length}개`}</p>
          {mine && ready && cur.apps.length > 1 && <span className="sort">기록 많은 순</span>}
        </div>
        <ul className="sam-apps" key={`${cur.id}-${mode}`}>
          {order.map((app, i) => (
            <AppTile key={app.title} app={app} index={i} zoneId={cur.id} zones={zones} mine={mine && ready} record={byApp?.[app.title]} onOpen={onOpenApp} />
          ))}
        </ul>
      </>
    );
  } else if (mine && runs?.error) {
    panel = (
      <div className="sam-idle">
        <span className="sam-hint">내 해석 기록을 불러오지 못했습니다.</span>
        <button type="button" className="sam-retry" onClick={() => loadRuns()}>다시 시도</button>
      </div>
    );
  } else if (mine && !ready) {
    panel = <p className="sam-idle sam-hint">내 해석 기록을 불러오는 중입니다.</p>;
  } else if (mine) {
    const used = mapApps.filter(a => byApp[a.title]?.count).length;
    // 고를 수 있는 구역에서만 — App 이 없어 숨긴 구역을 '가장 많이 쓴 구역'으로 보이지 않는다
    const top = [...usable].sort((a, b) => countOf(b) - countOf(a))[0];
    panel = !runs.total ? (
      <p className="sam-idle sam-hint">올해 해석 기록이 아직 없습니다. App 에서 해석을 실행하면 구역별 농도가 그림에 쌓입니다.</p>
    ) : (
      <div className="sam-idle num">
        {top && countOf(top) > 0 && <span className="sam-stat">가장 많이 쓴 구역<b>{top.name} {countOf(top)}건</b></span>}
        <span className="sam-stat">써 본 App<b>{used}개 / 전체 {mapApps.length}개</b></span>
        <span className="sam-hint">구역을 누르면 그 구역의 내 기록이 나옵니다.</span>
      </div>
    );
  } else {
    panel = <p className="sam-idle sam-hint">그림에서 구역을 누르면 그 구역에서 쓰는 App 이 여기에 나옵니다.</p>;
  }

  return (
    <section aria-labelledby="dashboard-shipmap-title" className="sam relative mt-4">
      {/* section 의 relative = 맨 아래 sr-only(absolute) 문구의 기준. 없으면 문구가 문서 맨 아래(2000px 넘게)에 놓여
          문서 전체가 스크롤 가능해지고, 지도 아래까지 휠을 내리면 앱 전체가 위로 밀려 빈 띠가 생긴다(2026-12-08) */}
      <div className="mb-2 flex min-h-[32px] flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div className="flex min-w-0 items-center gap-2">
          <DashboardSectionTitle icon={Ship} title={<span id="dashboard-shipmap-title">선박 App 지도</span>} />
          {meta && <span className="num text-xs font-semibold text-slate-500">{meta}</span>}
        </div>
        <div className="flex items-center gap-2">
          <ModeSwitch value={mode} onChange={changeMode} />
          <button
            type="button"
            onClick={onAllApps}
            className="inline-flex shrink-0 items-center gap-0.5 rounded-lg px-2 py-1 text-xs font-bold text-blue-700 transition-colors hover:bg-blue-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
          >
            전체 앱 <ChevronRight size={14} />
          </button>
        </div>
      </div>
      <div className="relative overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        {/* 그림 누르기는 마우스용이고, 키보드는 이름표 단추로 구역을 고른다 */}
        <div
          ref={stageRef}
          className={`sam-stage${hover ? ' point' : ''}${zone && out ? ' out' : ''}${heat ? ' heat' : ''}${size.w && size.w < 880 ? ' compact' : ''}`}
          role="group"
          aria-label="안벽에 계류된 LNG 운반선의 절개 그림. 구역 이름표를 누르면 그 구역의 App 이 그림 아래에 나옵니다. 같은 구역을 다시 누르면 전체 지도로 돌아갑니다."
          onMouseMove={onMove}
          onMouseLeave={() => { setOut(false); setHover(null); }}
          onClick={onClick}
        >
          <div
            ref={frameRef}
            className="sam-frame"
            style={{ '--k': lay.k, transform: `translate(${lay.tx.toFixed(1)}px,${lay.ty.toFixed(1)}px) scale(${lay.k.toFixed(3)})` }}
          >
            <img className="sam-base" src={img('ship')} alt="" width="3200" height="1240" draggable="false" />
            {LAYERS.map(kind => usable.map(z => {
              const sel = zone === z.id; const hov = hover === z.id && !sel;
              let opacity;
              if (kind === 'fill') opacity = heat ? HEAT_ALPHA[scale.step(countOf(z))] * (hover && !hov ? 0.3 : 1) : 0;
              else if (kind === 'edge') opacity = sel || hov ? 1 : 0;
              const cls = kind === 'veil' ? `${sel ? ' on' : ''}${hov && !zone ? ' hov' : ''}` : '';
              return <img key={`${kind}-${z.id}`} className={`sam-lay sam-${kind}${cls}`} style={opacity === undefined ? undefined : { opacity }} src={img(`${kind}_${z.id}`)} alt="" draggable="false" />;
            }))}
            <svg className="sam-leads" viewBox={`0 0 ${MAP_W} ${MAP_H}`} preserveAspectRatio="none" aria-hidden="true">
              {usable.map(z => {
                const a = MAP.zones[z.id]; const [px, py] = ZONE_LABEL_AT[z.id];
                const on = zone === z.id || hover === z.id;
                return (
                  <g key={z.id} className={on ? 'on' : ''} style={{ opacity: lay.labels[z.id] ? 1 : 0 }}>
                    <line x1={a.ax * MAP_W} y1={a.ay * MAP_H} x2={px} y2={py} />
                    <circle cx={a.ax * MAP_W} cy={a.ay * MAP_H} r="3" />
                  </g>
                );
              })}
            </svg>
            <div onFocus={(e) => { const t = e.target.closest('.sam-lbl'); if (t) setHover(t.dataset.z); }} onBlur={() => setHover(null)}>
              {usable.map(z => {
                const [px, py] = ZONE_LABEL_AT[z.id];
                const vis = lay.labels[z.id];
                const n = mine && ready ? countOf(z) : null;
                return (
                  <button
                    key={z.id}
                    ref={el => { labelRefs.current[z.id] = el; }}
                    type="button"
                    data-z={z.id}
                    tabIndex={vis ? 0 : -1}
                    aria-hidden={vis ? undefined : true}
                    className={`sam-lbl${hover === z.id && zone !== z.id ? ' hov' : ''}${n === 0 ? ' none' : ''}${vis ? '' : ' off'}`}
                    style={{ left: `${(px / MAP_W) * 100}%`, top: `${(py / MAP_H) * 100}%` }}
                    aria-label={`${z.name}, ${mine ? (ready ? `내 기록 ${n}건` : '내 기록') : `App ${z.apps.length}개`}${zone === z.id ? ', 다시 누르면 전체 지도' : ''}`}
                    onClick={(e) => onLabel(e, z.id)}
                  >
                    <b>{z.name}</b><small className="num">{zoneBadge(z)}</small>
                  </button>
                );
              })}
            </div>
          </div>
          {cur && (
            <div className="sam-bar">
              <button type="button" className="sam-reset" onClick={(e) => reset(e.detail === 0)}>전체 지도 <kbd>Esc</kbd></button>
              <span className="sam-now"><i />{cur.name}<small className="num">{zoneBadge(cur)}</small></span>
            </div>
          )}
          {heat && (
            <div className="sam-density">
              <span className="h">내 해석 건수</span><span className="e">적음</span>
              {scale.legend.map(([s, t]) => <span key={s}><i style={{ opacity: HEAT_ALPHA[s] }} /><b className="t num">{t}</b></span>)}
              <span className="e">많음</span>
            </div>
          )}
        </div>
        <div className="sam-panel" ref={panelRef}>{panel}</div>
      </div>
      <div className="sr-only" aria-live="polite">{live}</div>
    </section>
  );
}
