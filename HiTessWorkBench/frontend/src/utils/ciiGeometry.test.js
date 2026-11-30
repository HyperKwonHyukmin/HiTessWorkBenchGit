import test from 'node:test';
import assert from 'node:assert/strict';
import { ciiPlan, arcPoint } from './ciiGeometry.js';
import {
  ciiForLine, ciiMatchSummary, lineNoFromCiiName, splitCiiFiles, isCiiFile, defaultCellCount, isDefaultCheckKey, serverFolderName, applyCiiInputs, markSources, sourceOf, srcKey,
  createDefaultInput, serializeInput, parseInputFile,
} from './psaReport.js';

const near = (a, b, tol = 1e-6) => a.every((v, i) => Math.abs(v - b[i]) < tol);

test('엘보: 앞뒤 직선을 R·tan(θ/2) 만큼 줄이고 원호가 두 끝을 잇는다', () => {
  const plan = ciiPlan({
    zup: 1,
    nodes: { 10: [0, 0, 0], 20: [1000, 0, 0], 30: [1000, 1000, 0] },
    els: [{ f: 10, t: 20, od: 100, bendR: 150 }, { f: 20, t: 30, od: 100 }],
    rest: [],
  });
  assert.equal(plan.arcs.length, 1);
  assert.ok(near(plan.pieces[0].b, [850, 0, 0]));
  assert.ok(near(plan.pieces[1].a, [1000, 150, 0]));
  assert.ok(near(arcPoint(plan.arcs[0], 0), [850, 0, 0]));
  assert.ok(near(arcPoint(plan.arcs[0], 1), [1000, 150, 0]));
  assert.equal(plan.arcs[0].r, 50);
});

test('부품 종류: 리듀서, 밸브, 플랜지, 벨로즈', () => {
  const plan = ciiPlan({
    zup: 1,
    nodes: { 1: [0, 0, 0], 2: [100, 0, 0], 3: [200, 0, 0], 4: [300, 0, 0], 5: [400, 0, 0] },
    els: [
      { f: 1, t: 2, od: 200, od2: 100 }, { f: 2, t: 3, od: 100, rigid: 1 },
      { f: 3, t: 4, od: 100, rigid: 2 }, { f: 4, t: 5, od: 100, expjt: 1 },
    ],
    rest: [],
  });
  assert.deepEqual(plan.pieces.map(p => p.kind), ['reducer', 'valve', 'flange', 'expjt']);
  assert.equal(plan.pieces[0].r2, 50);
});

test('지지: 앵커, 양방향, +Y 한 방향, 회전 구속은 빼고, 가이드는 배관에 수직인 수평', () => {
  const plan = ciiPlan({
    zup: 1,
    nodes: { 1: [0, 0, 0], 2: [1000, 0, 0] },
    els: [{ f: 1, t: 2, od: 100 }],
    rest: [
      { n: 1, type: 'ANC', dir: [0, 0, 0] }, { n: 2, type: 'Z', dir: [0, 0, 1] },
      { n: 2, type: '+Y', dir: [0, 0, 0] }, { n: 2, type: 'RX', dir: [0, 0, 0] }, { n: 1, type: 'GUI', dir: [0, 0, 0] },
    ],
  });
  assert.equal(plan.supports.length, 4);
  assert.equal(plan.supports[0].anchor, true);
  assert.equal(plan.supports[1].dirs.length, 2);
  assert.deepEqual(plan.supports[2].dirs, [[0, 1, 0]]);
  assert.ok(near(plan.supports[3].dirs[0].map(Math.abs), [0, 1, 0]));
});

test('수직축이 Y 인 모델은 Z 가 위로 돌린다', () => {
  const plan = ciiPlan({ zup: 0, nodes: { 1: [0, 0, 0], 2: [0, 500, 0] }, els: [{ f: 1, t: 2, od: 50 }], rest: [] });
  assert.ok(near(plan.pieces[0].b, [0, 0, 500]));
});

test('CII 파일 고르기와 Line 짝짓기', () => {
  const files = [{ name: 'A.CII' }, { name: 'TD-01.xlsx' }, { name: '~$b.cii' }, { name: 'c.cii' }];
  const { ciis, rest } = splitCiiFiles(files);
  assert.deepEqual(ciis.map(f => f.name), ['A.CII', 'c.cii']);
  assert.deepEqual(rest.map(f => f.name), ['TD-01.xlsx', '~$b.cii']);
  assert.equal(isCiiFile('x.cii.bak'), false);
  assert.equal(serverFolderName('CII'), null);

  const match = {
    ciis: [{ file: 'a.cii' }, { file: 'b.cii' }],
    lines: { TD01: { file: 'a.cii', by: 'job', candidates: ['a.cii'] }, TD02: { file: null, by: null, candidates: ['a.cii', 'b.cii'] } },
  };
  assert.equal(ciiForLine({ folder: { target: 'TD01' } }, match).by, 'job');
  assert.deepEqual(ciiForLine({ folder: { target: 'TD02' }, cii: 'b.cii' }, match), { file: 'b.cii', by: 'user', candidates: ['a.cii', 'b.cii'] });
  // 고른 파일이 서버에 없으면 자동 결과로
  assert.equal(ciiForLine({ folder: { target: 'TD01' }, cii: 'gone.cii' }, match).file, 'a.cii');
  assert.equal(ciiForLine({ folder: null }, match).file, null);
});

test('CII 파일 이름 = Line No. 로 지지 절점이 같은 대칭 Line 을 가른다', () => {
  assert.equal(lineNoFromCiiName('TD06-2.CII'), 'TD06-2');
  assert.equal(lineNoFromCiiName('sub/TD-06_3.cii'), 'TD06-3');
  assert.equal(lineNoFromCiiName('TD01.CII'), 'TD01');
  assert.equal(lineNoFromCiiName('3441_TD01 - ORI.CII'), '');
  const match = {
    ciis: ['TD01.CII', 'TD06-2.CII', 'TD06-3.CII', '3441_TD03 - ORI.CII', 'X.CII'].map(file => ({ file })),
    lines: {
      TD01: { file: 'TD01.CII', by: 'supports', candidates: ['TD01.CII'] },
      'TD06-2': { file: null, by: null, candidates: ['TD06-2.CII', 'TD06-3.CII'] },
      'TD06-3': { file: null, by: null, candidates: ['TD06-2.CII', 'TD06-3.CII'] },
      TD03: { file: '3441_TD03 - ORI.CII', by: 'job', candidates: ['3441_TD03 - ORI.CII'] },
      TD04: { file: null, by: null, candidates: [] },
    },
  };
  const line = (lineNo, extra = {}) => ({ lineNo, folder: { target: lineNo }, ...extra });
  assert.deepEqual(ciiForLine(line('TD06-2'), match), { file: 'TD06-2.CII', by: 'name', candidates: ['TD06-2.CII', 'TD06-3.CII'], supportsDiffer: false });
  assert.equal(ciiForLine(line('TD06-3'), match).file, 'TD06-3.CII');
  assert.equal(ciiForLine(line('TD01'), match).by, 'name');
  assert.equal(ciiForLine(line('TD03'), match).by, 'job'); // Job 이름이 먼저
  assert.equal(ciiForLine(line('TD06-2', { cii: 'X.CII' }), match).by, 'user'); // 직접 고른 것이 먼저
  // 이름은 같은데 지지 절점 짝에 없다 → 확인 표시
  const m2 = { ...match, ciis: [...match.ciis, { file: 'TD04.CII' }] };
  assert.equal(ciiForLine(line('TD04'), m2).supportsDiffer, true);
  // 엑셀이 아직 없는 Line 은 이름으로 짝짓되 지지 절점을 따지지 않는다
  assert.equal(ciiForLine({ lineNo: 'TD04', folder: null }, m2).supportsDiffer, false);
  const sum = ciiMatchSummary([line('TD01'), line('TD06-2'), line('TD05'), { lineNo: 'TD06', modelCount: 4 }], match);
  assert.deepEqual(sum, { files: 5, lines: 3, matched: 2, unmatched: ['TD05'] });
});

test('CII 입력값 채우기: 사용자가 고친 칸은 두고, 나머지는 채우고 출처를 cii 로', () => {
  let s = createDefaultInput();
  const td03 = s.lines.find(l => l.lineNo === 'TD03');
  // 사용자가 Max. temp. 를 고쳤다
  s = { ...s, process: { ...s.process, [td03.uid]: { ...s.process[td03.uid], maxTemp: { a: '50', b: '', join: '' } } } };
  s = markSources(s, [srcKey.process(td03.uid, 'maxTemp')], 'user');
  const inputs = { minTemp: '-196', maxTemp: '45', pressure: '10', density: ['500'], fluid: 'LNG', insulation: 'A', material: 'A312 TP316L', wallThickness: 'Sch. 40s' };
  const { input: out, changed } = applyCiiInputs(s, td03.uid, inputs);
  assert.equal(out.process[td03.uid].minTemp.a, '-196');
  assert.equal(out.process[td03.uid].maxTemp.a, '50'); // 사용자 값 그대로
  assert.equal(sourceOf(out, srcKey.process(td03.uid, 'maxTemp')), 'user');
  assert.equal(sourceOf(out, srcKey.process(td03.uid, 'minTemp')), 'cii');
  assert.equal(sourceOf(out, srcKey.process(td03.uid, 'pressure')), 'cii'); // 값이 같아도 출처는 cii
  assert.equal(out.lines.find(l => l.uid === td03.uid).wallThickness, 'Sch. 40s');
  assert.deepEqual(changed, ['Min. temp.', 'Wall thickness']);
  // 두 번째 적용은 바뀌는 것이 없다(같은 객체)
  assert.equal(applyCiiInputs(out, td03.uid, inputs).input, out);
  // 저장하고 불러와도 출처가 남는다
  const back = parseInputFile(serializeInput(out));
  assert.equal(sourceOf(back, srcKey.process(td03.uid, 'minTemp')), 'cii');
  assert.equal(sourceOf(back, srcKey.process(td03.uid, 'maxTemp')), 'user');
});

test('CII 입력값: 둘째 값((*) 보조 값)은 두고 주 값만, 밀도 둘이면 & 로', () => {
  const s = createDefaultInput();
  const td01 = s.lines.find(l => l.lineNo === 'TD01');
  const { input: out } = applyCiiInputs(s, td01.uid, { minTemp: '-170', density: ['500', '25'] });
  assert.deepEqual(out.process[td01.uid].minTemp, { a: '-170', b: '-196', join: 'alt' });
  assert.deepEqual(out.process[td01.uid].density, { a: '500', b: '25', join: 'and' });
});

test('기본값 그대로 칸: 세 단계에서 값이 있고 사용자가 고치지 않은 칸을 센다', () => {
  let s = createDefaultInput();
  const disp = defaultCellCount(s, 'displacement');
  const accel = defaultCellCount(s, 'accel');
  const man = defaultCellCount(s, 'manifold');
  assert.ok(disp > 0 && accel > 0 && man > 0);
  assert.equal(defaultCellCount(s, 'process'), 0); // 다른 단계는 세지 않는다
  const k = Object.keys(s.displacement).find(key => String(s.displacement[key]).trim() !== '');
  s = markSources(s, [srcKey.disp(k)], 'user');
  assert.equal(defaultCellCount(s, 'displacement'), disp - 1);
  // 빈 칸은 기본값이 아니다
  s = { ...s, accelPositions: [...s.accelPositions, { uid: 'P9', discipline: '', x: '', y: '', z: '' }] };
  assert.equal(defaultCellCount(s, 'accel'), accel);
  assert.equal(isDefaultCheckKey(srcKey.disp('sun')), true);
  assert.equal(isDefaultCheckKey(srcKey.process('L1', 'minTemp')), false);
  assert.equal(isDefaultCheckKey(srcKey.row('lines', 'L1', 'material')), false);
});
