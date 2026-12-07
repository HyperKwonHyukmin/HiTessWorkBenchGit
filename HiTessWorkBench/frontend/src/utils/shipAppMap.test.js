import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  HEAT_ALPHA, SHIP_ZONES, ZONE_LABEL_AT, aggregateMyRuns, fetchRunsSince, heatScale, layoutFor, runStatusTone, zoneAtUV, zoneRunCount,
} from './shipAppMap.js';

const MAP = {
  gw: 4, gh: 2, order: ['cargo', 'deck'], grid: ['0.1.', '..11'],
  zones: { cargo: { x0: 0.3, x1: 0.7, y0: 0.44, y1: 0.62 }, deck: { x0: 0.4, x1: 0.8, y0: 0.3, y1: 0.4 } },
};

test('구역 정의: 이름표 자리가 구역마다 있고 App 이름이 겹치지 않는다(GMU 권상만 두 구역)', () => {
  assert.deepEqual(new Set(SHIP_ZONES.map(z => z.id)), new Set(Object.keys(ZONE_LABEL_AT)));
  const seen = new Map();
  for (const z of SHIP_ZONES) for (const t of z.apps) seen.set(t, (seen.get(t) || 0) + 1);
  assert.deepEqual([...seen].filter(([, n]) => n > 1).map(([t]) => t), ['Group & Module Unit 권상 구조 해석']);
  assert.equal(seen.size, 31);
});

test('농도 단계 경계는 범례와 같다', () => {
  assert.equal(HEAT_ALPHA.length, 5);
  // 2026-12-07 실제 기록(올해 1,841건)의 구역 건수: 경계 150, 250, 400
  const big = heatScale([268, 292, 152, 277, 527, 4, 448, 33]);
  assert.deepEqual(big.legend, [[1, '1~150'], [2, '151~250'], [3, '251~400'], [4, '401 이상']]);
  assert.deepEqual([0, 4, 33, 152, 268, 448, 527].map(big.step), [0, 1, 1, 2, 3, 4, 4]);
  // 기록이 적은 사람: 1~4건은 건수 그대로 단계, 경계가 겹치지 않는다
  const small = heatScale([0, 1, 3, 0]);
  assert.deepEqual(small.legend.map(([, t]) => t), ['1', '2', '3', '4 이상']);
  assert.deepEqual([0, 1, 2, 3, 4, 9].map(small.step), [0, 1, 2, 3, 4, 4]);
  const mid = heatScale([12, 6, 0]);
  assert.deepEqual(mid.legend.map(([, t]) => t), ['1~3', '4~6', '7~9', '10 이상']);
  assert.equal(heatScale([]).step(0), 0);
});

test('격자에서 구역 찾기', () => {
  assert.equal(zoneAtUV(MAP, 0.1, 0.1), 'cargo');
  assert.equal(zoneAtUV(MAP, 0.3, 0.1), null);
  assert.equal(zoneAtUV(MAP, 0.9, 0.9), 'deck');
  assert.equal(zoneAtUV(MAP, 1, 0.5), null);
  assert.equal(zoneAtUV(MAP, -0.1, 0.5), null);
});

test('다가가기: 전체 지도는 그대로, 구역을 고르면 1.12~1.8 배이고 그 구역 이름표는 숨는다', () => {
  const all = layoutFor(MAP, 1280, 392, null);
  assert.deepEqual([all.k, all.tx, all.ty], [1, 0, 0]);
  assert.ok(Object.values(all.labels).every(Boolean));
  const z = layoutFor(MAP, 1280, 392, 'cargo');
  assert.ok(z.k >= 1.12 && z.k <= 1.8);
  assert.ok(z.tx <= 0 && z.tx >= 1280 - z.k * 1280);
  assert.equal(z.labels.cargo, false);
});

test('내 기록 집계: 올해만, 앱별 건수와 마지막 상태', () => {
  const since = Date.parse('2026-01-01T00:00:00');
  const items = [
    { program_name: 'A', created_at: '2026-11-02T10:00:00', status: 'Failed' },
    { program_name: 'A', created_at: '2026-03-02T10:00:00', status: 'Success' },
    { program_name: 'B', created_at: '2026-05-02T10:00:00', status: 'Success' },
    { program_name: 'X', created_at: '2026-05-03T10:00:00', status: 'Success' },
    { program_name: 'A', created_at: '2025-12-30T10:00:00', status: 'Success' },
  ];
  const r = aggregateMyRuns(items, p => ({ A: 'App A', B: 'App B' })[p] || null, since);
  assert.equal(r.total, 4);
  assert.equal(r.byApp['App A'].count, 2);
  assert.equal(r.byApp['App A'].last.status, 'Failed');
  assert.equal(zoneRunCount(['App A', 'App B', 'App C'], r.byApp), 3);
  assert.deepEqual(runStatusTone('Interrupted'), ['실패', 'bad']);
});

test('이력 받기: 마지막 줄이 기준보다 오래되면 멈춘다', async () => {
  const since = Date.parse('2026-01-01T00:00:00');
  const pages = [
    [{ created_at: '2026-06-01T00:00:00' }, { created_at: '2026-02-01T00:00:00' }],
    [{ created_at: '2026-01-05T00:00:00' }, { created_at: '2025-12-01T00:00:00' }],
    [{ created_at: '2025-11-01T00:00:00' }, { created_at: '2025-10-01T00:00:00' }],
  ];
  const calls = [];
  const out = await fetchRunsSince(async (skip, limit) => { calls.push(skip); return { data: { items: pages[skip / limit] || [] } }; }, since, { pageSize: 2 });
  assert.deepEqual(calls, [0, 2]);
  assert.equal(out.length, 4);
});
