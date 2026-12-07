/**
 * Hi-TESS 사용자 게시판(메인 페이지 hitess.hd.com/board). 요청과 의견은 여기 하나로 받는다(2026-12-07 사용자 결정).
 * WorkBench 의 예전 창구(User Requests, App 게시판)는 없앴다.
 */
export const HITESS_BOARD_URL = 'http://hitess.hd.com/board';

/** 시스템 브라우저로 연다 — 앱(Electron) 본창의 window.open 은 앱 창을 하나 더 띄울 뿐이다(api/updates.js 와 같은 방식). */
export function openHitessBoard() {
  if (window.electron?.send) window.electron.send('open-external', HITESS_BOARD_URL);
  else window.open(HITESS_BOARD_URL, '_blank', 'noopener');
}
