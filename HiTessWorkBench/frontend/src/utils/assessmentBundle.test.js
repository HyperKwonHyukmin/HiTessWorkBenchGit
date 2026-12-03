import test from 'node:test';
import assert from 'node:assert/strict';
import { buildAssessmentBundle, describeBundle, bundleFailureText, bundleProgressText } from './assessmentBundle.js';

const INFO = {
  bdf: 'C:\\uc\\job\\177K-01.bdf',
  OP2_177K: 'C:\\uc\\job\\177K-01.op2',
  JSON_177K_LC1: 'C:\\uc\\job\\177K_LC1.json',
  F06_177K: 'C:\\uc\\job\\177K-01.f06',
  CSV_177K_LC1: 'C:\\uc\\job\\177K_LC1.csv',
  Excel_x: 'C:\\uc\\job\\x.xlsx',
  JSON_177K_LC2: 'C:\\uc\\job\\177K_LC2.json',
};

test('Excel, F06, OP2 순서로 모으고 다른 키(bdf, CSV, Excel_)는 뺀다', () => {
  const items = buildAssessmentBundle(INFO, 'http://h:9091/');
  assert.deepEqual(items.map((i) => i.fileName), [
    '177K_LC1_Results.xlsx', '177K_LC2_Results.xlsx', '177K-01.f06', '177K-01.op2',
  ]);
  assert.equal(items[0].url, 'http://h:9091/api/analysis/export-xlsx?json_path=' + encodeURIComponent(INFO.JSON_177K_LC1));
  assert.equal(items[3].url, 'http://h:9091/api/download?filepath=' + encodeURIComponent(INFO.OP2_177K));
  assert.equal(items[3].kind, 'op2');
});

test('결과 정보가 없거나 값이 비면 빈 목록', () => {
  assert.deepEqual(buildAssessmentBundle(null, 'x'), []);
  assert.deepEqual(buildAssessmentBundle({ F06_a: '' }, 'x'), []);
});

test('설명과 실패 문구와 진행 문구', () => {
  assert.equal(describeBundle(buildAssessmentBundle(INFO, '')), 'Excel 2개, F06 1개, OP2 1개');
  assert.match(bundleFailureText({ status: 404 }), /삭제/);
  assert.equal(bundleFailureText({ status: 500, error: '엔진 오류' }), '엔진 오류');
  assert.equal(bundleProgressText({ index: 1, count: 3, fileName: 'a.op2', received: 50, total: 200 }), '2/3 a.op2 25%');
  assert.equal(bundleProgressText({ index: 0, count: 3, fileName: 'a.f06', received: 2097152, total: 0 }), '1/3 a.f06 2.0 MB');
});
