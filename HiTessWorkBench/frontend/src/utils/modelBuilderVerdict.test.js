import test from 'node:test';
import assert from 'node:assert/strict';

import { computeModelBuilderVerdict, massBearingExclusions } from './modelBuilderVerdict.js';

const stage = (health = {}, diagnostics = {}) => ({
  stageIndex: 6, stageName: 'Validation',
  health: { freeEndCount: 178, disconnectedGroupCount: 0, unresolvedUboltCount: 0, ...health },
  diagnostics: { error: 0, warning: 721, info: 5, ...diagnostics },
});
const summaryOf = (final, totalErrors = 0) => ({ summary: { totalErrors }, stages: [final] });
const row = (kind, status, reasonCode, mass) => ({
  kind, status, reasonCode, rawFields: mass === undefined ? {} : { mass },
});

test('실측 모델(질량 0 장비 제외·자유단·경고 다수)은 통과', () => {
  const audit = { rowAudit: [
    row('Equipment', 'ignored', 'zero_mass_equipment', '0'),
    row('Pipe', 'ignored', 'zero_mass_attachment'),
    row('Structure', 'ignored', 'zero_length_structure'),
    row('Pipe', 'converted', 'csv_row_accepted'),
  ] };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(stage()), audit });
  assert.equal(v.level, 'pass');
  assert.deepEqual(v.reasons, []);
});

test('질량이 있는 행이 빠지면 검토 필요 — 종류별 건수를 알려준다', () => {
  const audit = { rowAudit: [
    row('Equipment', 'ignored', 'zero_mass_equipment', '1.25'),   // 코드와 달리 질량이 있으면 센다
    row('Pipe', 'error', 'pipe_outdia_zero'),
    row('Pipe', 'parseFailed', 'parse_failed'),
    row('Equipment', 'ignored', 'zero_mass_equipment', '0'),
  ] };
  assert.equal(massBearingExclusions(audit).length, 3);
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(stage()), audit });
  assert.equal(v.level, 'review');
  assert.equal(v.reasons[0].code, 'mass-excluded');
  assert.match(v.reasons[0].text, /장비 1건 · 배관 2건/);
});

test('분리 그룹·미해결 U-bolt 는 검토 필요', () => {
  const v = computeModelBuilderVerdict({
    jobStatus: 'Success',
    summary: summaryOf(stage({ disconnectedGroupCount: 2, unresolvedUboltCount: 1 })),
  });
  assert.equal(v.level, 'review');
  assert.deepEqual(v.reasons.map(r => r.code), ['disconnected-groups', 'unresolved-ubolt']);
});

test('편집 모델이 있으면 연결성은 편집 모델 기준', () => {
  const summary = summaryOf(stage({ disconnectedGroupCount: 3 }));
  const editedStage = { health: { disconnectedGroupCount: 0, unresolvedUboltCount: 0 }, diagnostics: { error: 0 } };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary, editedStage });
  assert.equal(v.level, 'pass');
  assert.equal(v.basis, 'edited');
});

test('진단 에러는 실패', () => {
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(stage({}, { error: 4 }), 4) });
  assert.equal(v.level, 'fail');
  assert.match(v.reasons[0].text, /4건/);
});

test('실행 실패·중단은 실패, 자료가 없으면 판정 보류', () => {
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Failed' }).level, 'fail');
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Cancelled' }).title, '실행 중단');
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Success' }).level, null);
  assert.equal(computeModelBuilderVerdict().level, null);
});

// 3529_m04 실측: 장비 =30137/754429 cog 가 부착점에서 49.6m (CSV cog X 오류)
const cogFar = {
  severity: 'warning', code: 'EQUIPMENT_COG_FAR', elemId: 911, nodeId: 1028,
  message: 'Equipment rigid 911 (COG N1028) is 49554mm from its nearest attachment; SourceName==30137/754429; distance=49554mm; massKg=715; cog=(61449, -2916, 33057)mm. Check the cog value in the equipment CSV.',
};
const withDetails = (final, details) => ({ ...final, diagnosticDetails: details });

test('장비 COG 가 부착점에서 멀면 검토 필요 — 장비 이름·거리·질량을 알린다', () => {
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(withDetails(stage(), [cogFar])) });
  assert.equal(v.level, 'review');
  const r = v.reasons.find(x => x.code === 'equipment-cog-far');
  assert.ok(r);
  assert.match(r.text, /=30137\/754429/);
  assert.match(r.text, /49\.6 m/);
  assert.match(r.text, /715 kg/);
});

test('편집 모델에서 그 장비 RBE 를 지웠으면 COG 사유는 사라진다', () => {
  const summary = summaryOf(withDetails(stage(), [cogFar]));
  const kept = computeModelBuilderVerdict({ jobStatus: 'Success', summary,
    editedStage: { health: {}, diagnostics: {}, rigids: [{ id: 911, remark: 'EQUIPMENT', sourceName: '=30137/754429' }] } });
  assert.ok(kept.reasons.some(x => x.code === 'equipment-cog-far'));
  const removed = computeModelBuilderVerdict({ jobStatus: 'Success', summary,
    editedStage: { health: {}, diagnostics: {}, rigids: [{ id: 5, remark: 'UBOLT' }] } });
  assert.equal(removed.level, 'pass');
});

test('엔진이 부착 노드를 못 찾아 뺀 장비 질량은 검토 필요 (3529_m04 =21945/1865951 8.2 kg)', () => {
  const audit = { rowAudit: [row('Equipment', 'error', 'equipment_mass_not_attached', '8.2')] };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(stage()), audit });
  assert.equal(v.level, 'review');
  assert.equal(v.reasons[0].code, 'mass-excluded');
  assert.match(v.reasons[0].text, /장비 1건/);
});

test('엔진 검증 표시에 사람이 볼 것이 남으면 검토 필요, 옛 엔진(파일 없음)·none 은 그대로 통과', () => {
  const summary = summaryOf(stage());
  const review = { status: 'required', unitCount: 2, units: [
    { id: 1, kind: 'floating_group', state: 'pending' }, { id: 2, kind: 'auto_rbe_assembly', state: 'pending' }] };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary, review });
  assert.equal(v.level, 'review');
  assert.equal(v.reasons.at(-1).code, 'review-required');
  assert.match(v.reasons.at(-1).text, /승인 필요 2건/);
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Success', summary }).level, 'pass');
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Success', summary,
    review: { status: 'none', unitCount: 0, units: [] } }).level, 'pass');
});

test('엔진 결함 중 빠진 질량점은 검토 필요, 떨어진 그룹·빠진 장비 질량 결함은 다른 사유가 맡으니 겹쳐 넣지 않는다(D13)', () => {
  const summary = summaryOf(stage());
  const review = { schemaVersion: '2.0', status: 'none', unitCount: 0, units: [], defectCount: 4, defects: [
    { kind: 'point_mass_lost', label: '빠진 질량점', title: '빠진 질량점 1건(12.5 kg)', count: 1 },
    { kind: 'floating_group', label: '이어지지 않은 그룹', title: '이어지지 않은 그룹 2개', count: 2 },
    { kind: 'equipment_mass_dropped', label: '빠진 장비 질량', title: '빠진 장비 질량 1건', count: 1 }] };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary, review });
  assert.equal(v.level, 'review');
  const r = v.reasons.filter(x => x.code === 'mass-defects');
  assert.equal(r.length, 1);
  assert.match(r[0].text, /빠진 질량점 1건\(12.5 kg\)/);
  assert.doesNotMatch(r[0].text, /이어지지 않은 그룹|빠진 장비 질량/);
  // 결함이 없으면 그대로 통과
  assert.equal(computeModelBuilderVerdict({ jobStatus: 'Success', summary, review: { ...review, defects: [] } }).level, 'pass');
});

test('엔진 결함 받침 없이 긴 배관은 검토 필요(2026-11-23)', () => {
  const summary = summaryOf(stage());
  const review = { schemaVersion: '2.0', status: 'none', unitCount: 0, units: [], defectCount: 2, defects: [
    { kind: 'pipe_long_unsupported', label: '받침 없이 긴 배관', title: '받침 없이 긴 배관 2곳(받침에서 가장 먼 곳 13.1 m)', count: 2 }] };
  const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary, review });
  assert.equal(v.level, 'review');
  assert.match(v.reasons.find(x => x.code === 'long-unsupported-pipe').text, /13.1 m/);
});

test('알려진 입력 문제는 판정 사유에 안내 문구와 위치로 나온다', () => {
  const inputIssues = [{
    rule: 'stru_far', notice: '구조 부재 일부가 떨어져 있습니다.', count: 3,
    samples: [{ at: [12000, -3400, 25000], gapMm: 1800, elements: 4, source: 'B12-ST3' }, { at: [1, 2, 3], gapMm: 1200, elements: 1, source: null }],
  }];
  const v = computeModelBuilderVerdict({
    jobStatus: 'Success', summary: summaryOf(stage({ disconnectedGroupCount: 3 })), inputIssues,
  });
  assert.equal(v.level, 'review');
  assert.deepEqual(v.reasons.map(r => r.code), ['input-stru_far', 'disconnected-groups']);
  assert.match(v.reasons[0].text, /^\[입력 확인\] 구조 부재 일부가 떨어져 있습니다\. \(떠 있는 그룹 3곳\)/);
  assert.match(v.reasons[0].text, /B12-ST3\(X 12,000, Y -3,400, Z 25,000, 본체에서 1\.8 m\)/);
  assert.match(v.reasons[0].text, /외 1곳\.$/);
});

test('편집 모델에서 떠 있는 그룹이 없어지면 입력 문제 안내도 뺀다', () => {
  const editedStage = { health: { disconnectedGroupCount: 0, unresolvedUboltCount: 0 }, diagnostics: { error: 0 } };
  const inputIssues = [{ rule: 'pipe_no_ubolt', notice: '받침 없음', count: 1, samples: [] }];
  const v = computeModelBuilderVerdict({
    jobStatus: 'Success', summary: summaryOf(stage({ disconnectedGroupCount: 1 })), editedStage, inputIssues,
  });
  assert.equal(v.level, 'pass');
});

test('입력 문제 목록이 비었거나 없으면 사유를 더하지 않는다', () => {
  for (const inputIssues of [[], null, undefined, [{ rule: 'x', notice: '', count: 2 }], [{ rule: 'y', notice: 'n', count: 0 }]]) {
    const v = computeModelBuilderVerdict({ jobStatus: 'Success', summary: summaryOf(stage()), inputIssues });
    assert.equal(v.level, 'pass');
  }
});
