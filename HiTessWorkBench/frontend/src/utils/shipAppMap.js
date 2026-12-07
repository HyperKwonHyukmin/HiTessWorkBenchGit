/**
 * 대시보드 '선박 App 지도'의 자료와 계산(화면 없이 시험할 수 있는 것만 둔다).
 *
 * 그림: outputs/dashboard-ship-map-mockup/tools/build_scene.py(Blender) 가 만든 절개 LNG 운반선 렌더와 구역 마스크.
 *   assets/shipMap/ 의 ship.webp, 구역마다 fill_/edge_/veil_ 그림, zones.json(누르는 자리 격자, 구역 상자, 지시선 기준점).
 *   그림을 다시 뽑으면 ZONE_LABEL_AT(이름표 자리, 1600 x 620 좌표)과 layoutFor 의 확대 한계(1.8)를 같이 본다.
 * 구역 배치: Truss 3종(화물창)과 GMU 권상(엔진룸, Deck)만 사용자가 정했고, 나머지는 시안에서 정한 추정이다
 *   (docs/plans/2026-12-04-dashboard-ship-app-map-plan.md). 배치를 바꿀 때는 이 표 한 곳만 고친다.
 */

export const MAP_W = 1600;
export const MAP_H = 620;
const TOP = 0.07; // 그림 위쪽 하늘을 잘라 내는 비율(ShipAppMap.css 의 .sam-frame top 과 같은 값)

// 그림의 왼쪽부터. apps 는 앱 카탈로그의 title 그대로(앱 이름을 바꾸면 여기도 고친다).
export const SHIP_ZONES = [
  { id: 'office', name: '설계동', blurb: '배의 어느 한 곳에 묶이지 않는 범용 계산과 도구',
    apps: ['Simple Beam Assessment', 'Section Property Calculator', 'Plate Structure Analysis', 'Column Buckling Load Calculator',
      'Simplified Hole Fatigue Assessment', 'Carling Free Calculator', 'Carling Design Optimization', 'BDF Scanner', 'F06 Parser',
      'Analysis Report Generator'] },
  { id: 'engine', name: '엔진룸', blurb: '주기관, 배관, Module Unit',
    apps: ['Group & Module Unit 권상 구조 해석', 'HP-SCR 배관응력 해석', '이중관 구조 연료배관 해석', 'PSA 평가보고서 자동화 프로그램'] },
  { id: 'cargo', name: '화물창', blurb: 'LNG 화물창과 그 안에 세우는 Truss 작업대',
    apps: ['Truss Model Builder', 'Truss Structural Assessment', 'Truss Module Lifting', 'Independent Tank Assessment'] },
  { id: 'crane', name: '안벽 크레인', blurb: '블록 권상과 러그',
    apps: ['Heavy Block Lifting Simulation', 'BCC Lifting Calculator', 'D Type Lug Assessment', 'DrawingToAnalysis', 'Block Weld Assessment'] },
  { id: 'deck', name: 'Deck', blurb: '갑판 위 의장품과 Module Unit',
    apps: ['Group & Module Unit 권상 구조 해석', 'Side Passage Assessment', 'Mooring Fitting Assessment', 'Jib Rest Assessment', 'Mast Post Assessment'] },
  { id: 'bow', name: '선수부', blurb: 'Chain Locker 와 선수 구조', apps: ['Chain Locker Assessment'] },
  { id: 'hull', name: '선체 전체', blurb: '전선 모델과 선체 운동', apps: ['HiTESS Model Builder', '선급 Rule 기반 선체 가속도 Calculation'] },
  { id: 'barge', name: '바지선', blurb: 'Module Unit 해상 운송', apps: ['Module Unit 해상 운송 구조 해석'] },
];

// 이름표 자리(그림 1600 x 620 좌표). 지시선은 zones.json 의 ax, ay(구역 안 기준점)에서 여기로 그린다.
export const ZONE_LABEL_AT = {
  office: [224, 100], crane: [600, 104], deck: [1108, 184], barge: [1436, 180],
  bow: [1266, 236], hull: [246, 446], engine: [456, 480], cargo: [814, 484],
};

// 내 해석 기록 농도: 4단계. 경계는 그 사람의 가장 많은 구역 건수의 1/4, 1/2, 3/4 를 보기 좋은 수로 반올림한다.
// (2026-12-07 실제 기록 확인: 고정 경계 5, 15, 30 건이면 연 1,800건 쓰는 사람은 8구역 중 7곳이 가장 진한 색이 됐다)
export const HEAT_ALPHA = [0, 0.3, 0.5, 0.7, 0.9];

/** 구역별 건수 → { step(n): 0~4, legend: [[단계, '1~150'], ...] }. 범례와 칠하기가 같은 경계를 쓴다. */
export function heatScale(counts) {
  const max = Math.max(0, ...(counts || []).filter(Number.isFinite));
  let b = [1, 2, 3];
  if (max > 4) {
    const unit = max >= 200 ? 50 : max >= 40 ? 10 : max >= 20 ? 5 : 1;
    const r = (x) => Math.max(unit, Math.round(x / unit) * unit);
    b = [r(max / 4), r(max / 2), r((max * 3) / 4)];
    for (let i = 1; i < 3; i += 1) if (b[i] <= b[i - 1]) b[i] = b[i - 1] + 1;
  }
  const range = (lo, hi) => (lo === hi ? `${lo}` : `${lo}~${hi}`);
  return {
    step: (n) => (n > b[2] ? 4 : n > b[1] ? 3 : n > b[0] ? 2 : n > 0 ? 1 : 0),
    legend: [[1, range(1, b[0])], [2, range(b[0] + 1, b[1])], [3, range(b[1] + 1, b[2])], [4, `${b[2] + 1} 이상`]],
  };
}

/** 그림 위 비율 좌표(u, v: 0~1) → 구역 id. 구역 밖이면 null. */
export function zoneAtUV(map, u, v) {
  if (!map || !(u >= 0 && u < 1 && v >= 0 && v < 1)) return null;
  const row = map.grid[Math.floor(v * map.gh)];
  const ch = row ? row.charAt(Math.floor(u * map.gw)) : '.';
  return ch === '.' || ch === '' ? null : map.order[Number(ch)] ?? null;
}

/**
 * 무대 크기(W x Hs)와 고른 구역 → 그림 확대와 이동, 이름표마다 보일지.
 * 1.8 배 넘게 키우면 3200px 그림이 흐려진다. 받침대 아래 빈 곳과 왼쪽 위 단추 자리는 피한다.
 */
export function layoutFor(map, W, Hs, zoneId) {
  const Hf = (W * MAP_H) / MAP_W;
  const T = -TOP * Hf;
  let k = 1; let tx = 0; let ty = 0;
  const b = zoneId && map?.zones?.[zoneId];
  if (b && W > 0 && Hs > 0) {
    const bw = (b.x1 - b.x0) * W; const bh = (b.y1 - b.y0) * Hf;
    k = Math.max(1.12, Math.min(1.8, (0.58 * W) / bw, (0.6 * Hs) / bh));
    tx = W / 2 - (k * (b.x0 + b.x1) / 2) * W;
    ty = Hs * 0.56 - T - (k * (b.y0 + b.y1) / 2) * Hf;
    tx = Math.min(0, Math.max(W - k * W, tx));
    ty = Math.min(-T, Math.max(Hs - T - k * 0.88 * Hf, ty));
  }
  const labels = {};
  for (const [id, [px, py]] of Object.entries(ZONE_LABEL_AT)) {
    const sx = tx + (k * px / MAP_W) * W; const sy = T + ty + (k * py / MAP_H) * Hf;
    labels[id] = !zoneId || (id !== zoneId && sx > 70 && sx < W - 70 && sy > 24 && sy < Hs - 24 && !(sx < 360 && sy < 64));
  }
  return { k, tx, ty, labels };
}

/** 내 해석 이력(최신순)을 since(ms) 이후만 앱별로 센다. resolveTitle(program_name) → 앱 title 또는 null. */
export function aggregateMyRuns(items, resolveTitle, since) {
  const byApp = {};
  let total = 0;
  for (const it of items || []) {
    const t = Date.parse(it?.created_at);
    if (!(t >= since)) continue;
    total += 1;
    const title = resolveTitle(it.program_name);
    if (!title) continue;
    const e = byApp[title] || (byApp[title] = { count: 0, last: null });
    e.count += 1;
    if (!e.last || t > e.last.time) e.last = { time: t, status: it.status };
  }
  return { byApp, total };
}

/** 구역의 내 기록 건수 = 그 구역 App 들의 건수 합(두 구역에 걸친 App 은 두 곳 모두에 센다). */
export const zoneRunCount = (zoneApps, byApp) => zoneApps.reduce((s, title) => s + (byApp?.[title]?.count || 0), 0);

/** 해석 상태 → 짧은 낱말과 색 구분. */
export function runStatusTone(status) {
  if (status === 'Success') return ['성공', 'ok'];
  if (status === 'Failed' || status === 'Interrupted') return ['실패', 'bad'];
  return ['진행 중', 'muted'];
}

/**
 * 올해 이력만 받는다. 서버는 최신순이라 마지막 줄이 since 보다 오래되면 멈춘다(최대 maxPages 쪽).
 * getPage(skip, limit) → axios 응답({ data: { items } }).
 */
export async function fetchRunsSince(getPage, since, { pageSize = 500, maxPages = 20 } = {}) {
  const out = [];
  for (let i = 0; i < maxPages; i += 1) {
    const res = await getPage(i * pageSize, pageSize);
    const items = res?.data?.items ?? [];
    out.push(...items);
    if (items.length < pageSize) break;
    if (Date.parse(items[items.length - 1]?.created_at) < since) break;
  }
  return out;
}
