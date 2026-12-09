// 앱 시작 때 한 번 — 저장된(또는 기본) 서버 주소가 145 평문이면 HTTPS 로 바꿔 저장한다.
// 사용자가 서버 설정에서 직접 넣은 주소(MANUAL_SERVER_URL_KEY)는 그대로 둔다.
// main.jsx 의 첫 import 여야 한다: API 모듈들이 API_BASE_URL 을 읽기 전에 바뀌어 있어야 한다.
import { API_BASE_URL, DEFAULT_API_BASE_URL, setApiBaseUrl } from './config';
import { MANUAL_SERVER_URL_KEY, fixPlainHttpsPort, secureServerUrl } from './utils/secureServerUrl';

// 개발 모드(npm run dev, 스트림덱 Local Client)는 config.js 의 DEFAULT_API_BASE_URL 토글을 따른다.
// 예전에 서버 설정 창에서 145 를 넣어 두면 그 server_url 이 토글을 덮어, 70 으로 바꿔도 145 로 뜨던 문제(2026-12-09).
// 배포 exe 는 그대로 — 사용자가 저장한 주소를 존중한다.
if (import.meta.env.DEV && API_BASE_URL !== DEFAULT_API_BASE_URL) {
  try {
    setApiBaseUrl(DEFAULT_API_BASE_URL);
    localStorage.removeItem(MANUAL_SERVER_URL_KEY);
  } catch { /* localStorage 를 못 쓰면 저장된 주소 그대로 */ }
}

let manual = false;
try { manual = localStorage.getItem(MANUAL_SERVER_URL_KEY) === '1'; } catch { /* 없으면 자동 */ }
// 직접 넣은 주소도 http://…:9443 오타만은 고친다(그 주소로는 어디에도 붙지 않는다).
// API_BASE_URL 은 config 의 live binding 이라 위에서 바꾼 값이 보인다.
const upgraded = manual ? fixPlainHttpsPort(API_BASE_URL) : secureServerUrl(API_BASE_URL);
if (upgraded !== API_BASE_URL) {
  try {
    setApiBaseUrl(upgraded);
  } catch { /* localStorage 를 못 쓰면 이번 실행은 옛 주소 그대로 */ }
}
