import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_INPUT, FIELD_KEYS, checkLimitText, failReasons, fieldError, inputErrors, sanitizeDraftInputs,
  serverErrorText, toPayload,
} from './chainLocker.js';

test('입력 칸은 백엔드 요청 키 8개와 같다', () => {
  assert.deepEqual([...FIELD_KEYS].sort(), [
    'chain_diameter_mm', 'chain_length_m', 'chain_weight_ton', 'density_kg_m3',
    'locker_diameter_m', 'locker_height_m', 'panel_breadth_mm', 'panel_length_mm',
  ]);
});

test('fieldError 는 빈 칸, 숫자 아님, 0 이하를 막는다', () => {
  assert.equal(fieldError(''), '값을 입력하세요');
  assert.equal(fieldError('abc'), '숫자를 입력하세요');
  assert.equal(fieldError('0'), '0보다 커야 합니다');
  assert.equal(fieldError('-1'), '0보다 커야 합니다');
  assert.equal(fieldError('3.2'), null);
  assert.equal(fieldError('1e200', 1000), '1000 이하로 입력하세요');
});

test('inputErrors 는 b > a 를 b 칸에서 막고 b = a 는 허용한다', () => {
  assert.deepEqual(inputErrors(DEFAULT_INPUT), {});
  assert.match(inputErrors({ ...DEFAULT_INPUT, panel_length_mm: '300' }).panel_breadth_mm, /길이 a/);
  assert.deepEqual(inputErrors({ ...DEFAULT_INPUT, panel_breadth_mm: '825' }), {});
  assert.match(inputErrors({ ...DEFAULT_INPUT, chain_diameter_mm: '5000' }).chain_diameter_mm, /이하/);
});

test('serverErrorText 는 문자열과 422 목록을 문구로 바꾼다', () => {
  assert.equal(serverErrorText('엔진 오류'), '엔진 오류');
  assert.match(serverErrorText([{ msg: 'Value error, 바닥 판 패널 폭 b 는' }]), /허용 범위/);
  assert.equal(serverErrorText(undefined), null);
});

test('toPayload 는 숫자로 바꾼다', () => {
  const p = toPayload(DEFAULT_INPUT);
  assert.equal(p.locker_diameter_m, 3.2);
  assert.equal(p.chain_diameter_mm, 111);
  assert.equal(Object.keys(p).length, 8);
});

test('sanitizeDraftInputs 는 모르는 키를 버리고 빠진 키는 기본값으로 채운다', () => {
  const s = sanitizeDraftInputs({ locker_height_m: 12, junk: 'x', panel_length_mm: { bad: 1 } });
  assert.equal(s.locker_height_m, '12');
  assert.equal(s.panel_length_mm, DEFAULT_INPUT.panel_length_mm);
  assert.equal(s.junk, undefined);
  assert.deepEqual(sanitizeDraftInputs(null), DEFAULT_INPUT);
});

test('checkLimitText 는 범위와 하한을 구분한다', () => {
  assert.equal(checkLimitText({ limit_min: 2.886, limit_max: 3.552 }), '2.886 ~ 3.552');
  assert.equal(checkLimitText({ limit_min: 7.98798, limit_max: null }), '≥ 7.988');
});

test('failReasons 는 불합격 검사만 사유로 만든다', () => {
  const r = failReasons([
    { key: 'diameter', label: '지름 범위', value: 3.6, unit: 'm', limit_min: 2.886, limit_max: 3.552, ok: false },
    { key: 'height', label: '최소 높이', value: 10, unit: 'm', limit_min: 7.988, limit_max: null, ok: true },
  ]);
  assert.equal(r.length, 1);
  assert.equal(r[0].code, 'diameter');
  assert.match(r[0].text, /3\.600 m/);
});
