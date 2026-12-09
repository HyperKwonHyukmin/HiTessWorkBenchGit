// 이중관 PSA 3D 결과 뷰어 — 서버가 만든 PipeViewer3D HTML 을 WorkBench 별도 창으로 띄운다.
// 창은 Electron main 이 메모리에서 띄운다(electron/pipe-viewer-window.js, IPC 'pipeViewer:open').
// ⚠ 브라우저 새 탭(Blob 주소)으로 대신 열지 않는다: Blob 문서는 본체와 출처가 같아 뷰어 HTML 이
//   본체의 로그인 정보에 닿을 수 있고(뷰어는 CSV 글자를 그대로 화면에 넣는다), 서버 생성을 기다린 뒤라
//   팝업 차단에도 걸린다(2026-12-09 Codex 검토). 창을 못 열면 안내만 한다.

export const PSA_VIEWER_CHANNEL = 'pipeViewer:open';
export const PSA_VIEWER_NEEDS_UPDATE = '3D 결과 뷰어는 WorkBench 최신 버전에서 열 수 있습니다. WorkBench 를 업데이트해 주세요.';

/** 창 제목: 작업표시줄에서 앞부분만 보이므로 CSV(모델) 이름을 먼저, 작업 폴더 이름을 뒤에 둔다. */
export function psaViewerTitle({ csv, jobName } = {}) {
  const model = String(csv || '').replace(/\.csv$/i, '').trim();
  const job = String(jobName || '').trim();
  const head = model ? `${model} — 3D 결과 뷰어` : '이중관 PSA 3D 결과 뷰어';
  return job ? `${head} (${job})` : head;
}

/** 이 WorkBench 가 결과 뷰어 창을 열 수 있는지(Electron 본체). 서버에 HTML 을 만들게 하기 전에 본다. */
export function canOpenPsaViewer(env = globalThis.window) {
  return typeof env?.electron?.invoke === 'function';
}

/**
 * HTML 을 별도 창으로 연다. 반환 = { ok, error? }
 * env 는 시험용(기본 window).
 */
export async function openPsaViewerWindow({ html, title, key }, env = globalThis.window) {
  if (!canOpenPsaViewer(env)) return { ok: false, error: PSA_VIEWER_NEEDS_UPDATE };
  const res = await env.electron.invoke(PSA_VIEWER_CHANNEL, { html, title, key });
  if (res && res.ok) return { ok: true };
  // res 가 null: 이 exe 의 preload 에 채널이 없다(옛 WorkBench)
  if (!res) return { ok: false, error: PSA_VIEWER_NEEDS_UPDATE };
  return { ok: false, error: res.error || '창을 열지 못했습니다.' };
}
