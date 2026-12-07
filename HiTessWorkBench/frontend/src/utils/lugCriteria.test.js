import test from 'node:test';
import assert from 'node:assert/strict';
import { DEFAULT_SAFETY_FACTOR, designMinFy, lugAllowables, safetyFactorError, safetyFactorValue } from './lugCriteria.js';

test('안전율 기본값과 허용응력(백엔드 lug_criteria 와 같은 규칙)', () => {
  assert.equal(DEFAULT_SAFETY_FACTOR, 1.67);
  const a = lugAllowables(235, 1.67);
  assert.ok(Math.abs(a.sigma - 140.72) < 0.01);
  assert.ok(Math.abs(a.shear - 140.72 / Math.sqrt(3)) < 0.01);
  assert.ok(Math.abs(a.bearing - 211.08) < 0.01);   // 0.9 fy
  assert.equal(lugAllowables(0, 1.67), null);
});

test('안전율 칸 검사 — 빈 칸은 기본값, 범위 밖은 오류', () => {
  assert.equal(safetyFactorError(''), null);
  assert.equal(safetyFactorValue(''), 1.67);
  assert.equal(safetyFactorValue('2'), 2);
  assert.equal(safetyFactorError('0.9'), '1~5');
  assert.equal(safetyFactorError('abc'), '1~5');
  assert.equal(safetyFactorValue('6'), null);
});

test('설계 재질 중 가장 작은 fy', () => {
  assert.equal(designMinFy({ materials: [{ fy: 315 }, { fy: 235 }] }), 235);
  assert.equal(designMinFy({}), null);
});
