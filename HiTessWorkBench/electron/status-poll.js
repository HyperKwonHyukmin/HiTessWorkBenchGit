// 해석 상태 조회(/api/analysis/status/<jobId>)를 되풀이할 때 쓰는 조회 함수.
//
// 2026-12-10: 세션은 로그인 후 8시간 고정으로 끝난다(백엔드 sessions.py SESSION_TTL, 연장 없음).
// 예전 Studio 해석 조회(GMU, Plate, Mooring, MB)는 요청 때 받은 토큰을 30분 내내 고정해 썼고
// 401 이 나도 건너뛰어, 조회 도중 세션이 끝나면 결과를 못 받고 30분 뒤 '시간 초과'로 끝났다.
// 모듈 안정성 조회는 401 때 다시 로그인했지만 새 토큰을 다음 조회에 넘기지 않아 매번 다시 로그인했다.
// 이 함수는 토큰을 들고 다니며 다시 로그인한 새 토큰을 다음 조회에도 쓰고,
// 다시 로그인도 실패해 401 이 연달아 나면 바로 오류를 던진다(핸들러의 catch 가 화면에 알린다).

const AUTH_LOST_LIMIT = 3;
const AUTH_LOST_MESSAGE =
  "로그인이 만료되었거나 로그아웃되어 해석 진행 상태를 받을 수 없습니다. 해석은 서버에서 계속될 수 있으니 WorkBench 에 다시 로그인한 뒤 결과를 확인하세요.";

/**
 * 401 뒤 다시 로그인할지 정한다(2026-12-10, 커밋 전 검토 지적).
 * 해석 조회는 30분까지 돌아서, 그 사이 사용자가 로그아웃했거나 같은 PC 에 다른 사람이 로그인했을 수 있다.
 * 그때 조회가 요청한 사람으로 조용히 다시 로그인해 본창 저장소에 세션을 쓰면 안 된다.
 * @param {{token?: string, employeeId?: string}} current 지금 본창 저장소의 세션
 * @param {string} employeeId 요청한 사람
 * @param {string} failedToken 방금 401 을 받은 토큰
 * @returns {{action: "stop"} | {action: "reuse", token: string} | {action: "login"}}
 */
function refreshPlan(current, employeeId, failedToken) {
  if (!employeeId || !current?.token) return { action: "stop" };            // 로그아웃함
  if (String(current.employeeId || "").toUpperCase() !== String(employeeId).toUpperCase()) {
    return { action: "stop" };                                              // 다른 사람이 로그인함
  }
  if (failedToken && current.token !== failedToken) return { action: "reuse", token: current.token }; // 이미 다시 로그인함
  return { action: "login" };
}

/**
 * @param {Function} fetchWithRefresh index.js 의 fetchWithSessionRefresh(url, options, runtimeConfig) → { res, token }
 * @param {string} url 상태 조회 주소
 * @param {object} runtimeConfig { serverUrl, employeeId, ... } (바꾸지 않음)
 * @param {string} token 해석 요청 때 쓴 토큰
 */
function createStatusFetcher(fetchWithRefresh, url, runtimeConfig, token, { authLostLimit = AUTH_LOST_LIMIT } = {}) {
  let current = token;
  let authFailures = 0;
  return async function fetchStatus() {
    const { res, token: next } = await fetchWithRefresh(url, { method: "GET" }, { ...runtimeConfig, token: current });
    if (next) current = next;
    if (res.status === 401) {
      authFailures += 1;
      if (authFailures >= authLostLimit) throw new Error(AUTH_LOST_MESSAGE);
    } else {
      authFailures = 0;
    }
    return res;
  };
}

module.exports = { createStatusFetcher, refreshPlan, AUTH_LOST_MESSAGE, AUTH_LOST_LIMIT };
