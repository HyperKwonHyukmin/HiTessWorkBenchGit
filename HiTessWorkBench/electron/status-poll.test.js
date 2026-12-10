// 해석 상태 조회 — 401 때 다시 로그인한 새 토큰을 다음 조회에도 쓰는지, 다시 로그인도 실패하면 빨리 멈추는지.
const test = require("node:test");
const assert = require("node:assert/strict");
const { createStatusFetcher, refreshPlan, AUTH_LOST_MESSAGE } = require("./status-poll");

// fetchWithSessionRefresh 흉내: 받은 토큰과 정해 둔 응답을 기록한다.
function fakeRefresh(script) {
  const seen = [];
  const fn = async (url, options, cfg) => {
    seen.push({ url, method: options.method, token: cfg.token, employeeId: cfg.employeeId });
    const step = script[seen.length - 1] || script[script.length - 1];
    return { res: { status: step.status, ok: step.status >= 200 && step.status < 300 }, token: step.token ?? cfg.token };
  };
  return { fn, seen };
}

const CFG = { serverUrl: "https://srv:9091", employeeId: "A123", token: "old-from-config" };
const URL = "https://srv:9091/api/analysis/status/job1";

test("처음에는 요청 때 받은 토큰으로 조회한다", async () => {
  const { fn, seen } = fakeRefresh([{ status: 200 }]);
  const fetchStatus = createStatusFetcher(fn, URL, CFG, "t-request");
  const res = await fetchStatus();
  assert.equal(res.status, 200);
  assert.deepEqual(seen[0], { url: URL, method: "GET", token: "t-request", employeeId: "A123" });
});

test("401 뒤 다시 로그인해 받은 새 토큰을 다음 조회에도 쓴다", async () => {
  // 1번째: 401 → 안에서 다시 로그인해 t-new 로 재시도 성공(fetchWithSessionRefresh 가 새 토큰을 돌려줌)
  const { fn, seen } = fakeRefresh([{ status: 200, token: "t-new" }, { status: 200 }, { status: 200 }]);
  const fetchStatus = createStatusFetcher(fn, URL, CFG, "t-expired");
  await fetchStatus();
  await fetchStatus();
  await fetchStatus();
  assert.deepEqual(seen.map(s => s.token), ["t-expired", "t-new", "t-new"]);
});

test("runtimeConfig 원본을 바꾸지 않는다", async () => {
  const cfg = { ...CFG };
  const { fn } = fakeRefresh([{ status: 200, token: "t-new" }]);
  await createStatusFetcher(fn, URL, cfg, "t1")();
  assert.deepEqual(cfg, CFG);
});

test("다시 로그인도 실패해 401 이 연달아 3번이면 30분을 기다리지 않고 멈춘다", async () => {
  const { fn } = fakeRefresh([{ status: 401 }]);
  const fetchStatus = createStatusFetcher(fn, URL, CFG, "t-expired");
  assert.equal((await fetchStatus()).status, 401);
  assert.equal((await fetchStatus()).status, 401);
  await assert.rejects(fetchStatus(), { message: AUTH_LOST_MESSAGE });
});

test("401 사이에 정상 응답이 끼면 횟수를 다시 센다", async () => {
  const { fn } = fakeRefresh([{ status: 401 }, { status: 401 }, { status: 200 }, { status: 401 }, { status: 401 }, { status: 200 }]);
  const fetchStatus = createStatusFetcher(fn, URL, CFG, "t");
  for (let i = 0; i < 6; i++) await fetchStatus(); // 던지지 않아야 한다
});

test("401 이 아닌 실패(서버 재시작 중 502 등)는 멈추는 횟수에 넣지 않는다", async () => {
  const { fn } = fakeRefresh([{ status: 502 }]);
  const fetchStatus = createStatusFetcher(fn, URL, CFG, "t");
  for (let i = 0; i < 5; i++) assert.equal((await fetchStatus()).status, 502);
});

test("로그아웃해 본창 저장소에 토큰이 없으면 다시 로그인하지 않는다", () => {
  assert.deepEqual(refreshPlan({ token: "", employeeId: "" }, "A123", "t-old"), { action: "stop" });
  assert.deepEqual(refreshPlan(null, "A123", "t-old"), { action: "stop" });
});

test("같은 PC 에 다른 사번이 로그인해 있으면 요청한 사람으로 되살리지 않는다", () => {
  assert.deepEqual(refreshPlan({ token: "t-b", employeeId: "B999" }, "A123", "t-old"), { action: "stop" });
});

test("같은 사람이 이미 다시 로그인했으면 새로 로그인하지 않고 그 토큰을 쓴다(사번 대소문자 무시)", () => {
  assert.deepEqual(refreshPlan({ token: "t-new", employeeId: "a123" }, "A123", "t-old"), { action: "reuse", token: "t-new" });
});

test("같은 사람이 아직 같은 만료 토큰이면 다시 로그인한다", () => {
  assert.deepEqual(refreshPlan({ token: "t-old", employeeId: "A123" }, "A123", "t-old"), { action: "login" });
});
