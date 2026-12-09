import test from 'node:test';
import assert from 'node:assert/strict';
import {
  psaViewerTitle, openPsaViewerWindow, canOpenPsaViewer, PSA_VIEWER_CHANNEL, PSA_VIEWER_NEEDS_UPDATE,
} from './doublePipeResultViewer.js';

test('창 제목은 모델 이름을 먼저 둔다', () => {
  assert.equal(psaViewerTitle({ csv: 'H3445_Y-15000.csv', jobName: '20261209_A1_DoublePipeFuelLine' }),
    'H3445_Y-15000 — 3D 결과 뷰어 (20261209_A1_DoublePipeFuelLine)');
  assert.equal(psaViewerTitle({}), '이중관 PSA 3D 결과 뷰어');
});

function fakeEnv(invokeResult) {
  const calls = [];
  return {
    calls,
    env: { electron: { invoke: async (ch, data) => { calls.push([ch, data]); return invokeResult; } } },
  };
}

test('Electron 이면 IPC 로 창을 연다', async () => {
  const { env, calls } = fakeEnv({ ok: true });
  assert.deepEqual(await openPsaViewerWindow({ html: '<html>', title: 't', key: 'k' }, env), { ok: true });
  assert.deepEqual(calls[0], [PSA_VIEWER_CHANNEL, { html: '<html>', title: 't', key: 'k' }]);
});

test('창 열기 실패는 그 이유를 돌려준다', async () => {
  const { env } = fakeEnv({ ok: false, error: '본체 창에서만 열 수 있습니다.' });
  assert.deepEqual(await openPsaViewerWindow({ html: '<html>' }, env), { ok: false, error: '본체 창에서만 열 수 있습니다.' });
});

test('옛 exe(채널 없음)와 브라우저는 새 탭으로 열지 않고 업데이트를 안내한다', async () => {
  const old = fakeEnv(null);
  assert.deepEqual(await openPsaViewerWindow({ html: '<html>' }, old.env), { ok: false, error: PSA_VIEWER_NEEDS_UPDATE });
  assert.equal(canOpenPsaViewer({}), false);
  assert.deepEqual(await openPsaViewerWindow({ html: '<html>' }, {}), { ok: false, error: PSA_VIEWER_NEEDS_UPDATE });
});
