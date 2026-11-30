// CAESAR II 중립 파일(.cii) 모델 → 그림 조각(순수 계산, three.js 없음). 화면은 components/analysis/psaReport/ciiScene.js 가 메시로 바꾼다.
// 모델 = 백엔드 services/psa_cii.py cii_model 응답 { zup, nodes: {id: [x,y,z] mm}, els: [{f,t,od,od2?,bendR?,rigid?,expjt?}], rest: [{n,type,dir}] }.
// 엘보: CAESAR 는 엘보가 붙은 요소의 TO 절점을 두 직선의 교점(모서리)에 둔다 → 앞뒤 직선을 R·tan(θ/2) 만큼 줄이고 그 사이를 원호로 잇는다.

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const len = (a) => Math.sqrt(dot(a, a));
const unit = (a) => { const l = len(a); return l > 1e-12 ? mul(a, 1 / l) : [0, 0, 0]; };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

/** CAESAR 의 수직축이 Y(zup=0)면 Z 가 위가 되게 돌린다(X 그대로, Y→Z, Z→-Y). */
const toZup = (v, zup) => (zup === 0 ? [v[0], -v[2], v[1]] : [v[0], v[1], v[2]]);

// Rigid 종류(백엔드 RIGID_TYPES): 1 Valve, 4 Flange Valve = 밸브 모양 / 2 Flange, 3 Flange Pair = 플랜지 모양
const rigidKind = (code) => (code === 1 || code === 4 ? 'valve' : 'flange');

/** 원호 위의 점 — t: 0(T1) ~ 1(T2) */
export function arcPoint(arc, t) {
  const f = t * arc.th;
  const c = add(arc.T1, mul(arc.n, arc.R));
  return add(add(c, mul(arc.n, -arc.R * Math.cos(f))), mul(arc.d1, arc.R * Math.sin(f)));
}

/** 지지 화살표 방향(배관 쪽을 향함). 회전 구속(RX…)은 그리지 않는다. pipeDir = 그 절점의 배관 방향 */
function supportDirs(type, dir, pipeDir) {
  const t = String(type || '').toUpperCase();
  if (/^[+-]?R[XYZ]/.test(t)) return [];
  const sign = t.startsWith('+') ? 1 : t.startsWith('-') ? -1 : 0;
  const body = t.replace(/^[+-]/, '');
  let d = len(dir || [0, 0, 0]) > 1e-9 ? unit(dir) : null;
  if (!d) {
    const axis = body.match(/^(X|Y|Z)/);
    if (axis) d = { X: [1, 0, 0], Y: [0, 1, 0], Z: [0, 0, 1] }[axis[1]];
    else if (body.startsWith('GUI')) d = unit(cross(pipeDir, [0, 0, 1])); // 가이드 = 배관에 수직인 수평 방향
    else if (body.includes('LIM')) d = pipeDir; // 리밋 스톱 = 배관 축 방향
  }
  if (!d || len(d) < 1e-9) return [];
  // +Y 는 +Y 로 움직일 수 있는 지지(아래에서 받침) → 아래에서 위로 향하는 화살표 하나
  if (sign > 0) return [d];
  if (sign < 0) return [mul(d, -1)];
  return [d, mul(d, -1)];
}

/**
 * 그림 조각.
 * pieces: [{ a, b, r1, r2, kind: 'pipe'|'reducer'|'valve'|'flange'|'expjt' }]  (r1 = a 쪽 반지름)
 * arcs: [{ T1, d1, n, R, th, r }]   supports: [{ p, r, anchor, dirs }]   bounds: { min, max, center, diag }
 */
export function ciiPlan(model) {
  const zup = Number(model?.zup ?? 1);
  const N = {};
  Object.entries(model?.nodes || {}).forEach(([k, v]) => { N[k] = toZup(v, zup); });
  const els = (model?.els || []).filter(e => N[e.f] && N[e.t]);
  const dirOf = (e) => sub(N[e.t], N[e.f]);
  const byFrom = {};
  els.forEach((e, i) => { (byFrom[e.f] ||= []).push(i); });
  const trimS = new Array(els.length).fill(0);
  const trimE = new Array(els.length).fill(0);
  const arcs = [];
  els.forEach((e, i) => {
    if (!(e.bendR > 0)) return;
    const next = byFrom[e.t] || [];
    const j = next.includes(i + 1) ? i + 1 : next[0]; // 입력 순서상 바로 다음 요소가 이어지면 그것
    if (j == null) return;
    const d1 = unit(dirOf(e));
    const d2 = unit(dirOf(els[j]));
    const th = Math.acos(Math.max(-1, Math.min(1, dot(d1, d2))));
    if (th < 1e-3 || th > Math.PI - 1e-3) return;
    const L = e.bendR * Math.tan(th / 2);
    if (L > len(dirOf(e)) + 1e-6 || L > len(dirOf(els[j])) + 1e-6) return; // 반경이 요소보다 길면 모서리 그대로
    trimE[i] = L;
    trimS[j] = Math.max(trimS[j], L);
    arcs.push({ T1: add(N[e.t], mul(d1, -L)), d1, n: unit(sub(d2, mul(d1, dot(d1, d2)))), R: e.bendR, th, r: e.od / 2 });
  });
  const pieces = [];
  els.forEach((e, i) => {
    const v = dirOf(e);
    const L = len(v);
    if (L < 1e-6) return;
    const d = mul(v, 1 / L);
    const a = add(N[e.f], mul(d, trimS[i]));
    const b = add(N[e.t], mul(d, -trimE[i]));
    const r = e.od / 2;
    let kind = 'pipe';
    if (e.expjt) kind = 'expjt';
    else if (e.rigid != null) kind = rigidKind(Number(e.rigid));
    else if (e.od2 > 0 && Math.abs(e.od2 - e.od) > 1e-6) kind = 'reducer';
    pieces.push({ a, b, r1: r, r2: kind === 'reducer' ? e.od2 / 2 : r, kind });
  });
  // 범위
  const pts = Object.values(N);
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  pts.forEach(p => { for (let k = 0; k < 3; k += 1) { min[k] = Math.min(min[k], p[k]); max[k] = Math.max(max[k], p[k]); } });
  const diag = pts.length ? len(sub(max, min)) : 0;
  const center = pts.length ? mul(add(min, max), 0.5) : [0, 0, 0];
  // 지지: 크기는 그 절점 배관 반지름 기준(너무 작으면 모델 크기에 비례한 최소값)
  const nodeR = {};
  const nodeDir = {};
  els.forEach(e => {
    nodeR[e.f] = Math.max(nodeR[e.f] || 0, e.od / 2);
    nodeR[e.t] = Math.max(nodeR[e.t] || 0, (e.od2 || e.od) / 2);
    const d = unit(dirOf(e));
    nodeDir[e.f] ||= d;
    nodeDir[e.t] ||= d;
  });
  const rMin = els.length ? Math.min(...els.map(e => e.od / 2)) : 1;
  const floor = Math.max(rMin, diag * 0.0005);
  const supports = [];
  (model?.rest || []).forEach(s => {
    const p = N[s.n];
    if (!p) return;
    const r = Math.max((nodeR[s.n] || rMin) * 0.7, floor);
    const anchor = String(s.type).toUpperCase() === 'ANC';
    const dirs = anchor ? [] : supportDirs(s.type, toZup(s.dir || [0, 0, 0], zup), nodeDir[s.n] || [1, 0, 0]);
    if (anchor || dirs.length) supports.push({ p, r, anchor, dirs, node: s.n });
  });
  return { pieces, arcs, supports, bounds: { min, max, center, diag } };
}
