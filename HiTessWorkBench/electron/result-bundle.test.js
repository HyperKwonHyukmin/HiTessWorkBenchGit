// 결과 묶음 저장 — 경로 제한, 이름 거르기, 받기 실패와 .part 정리, 하나 실패해도 나머지 저장.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");
const {
  safeFileName, validateBundleItems, existingNames, saveBundle, pickAuthHeader,
} = require("./result-bundle");

function tmpDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "result-bundle-"));
}

test("파일 이름은 경로 성분을 버리고 금지 글자와 예약 이름을 거른다", () => {
  assert.equal(safeFileName("..\\..\\evil.f06"), "evil.f06");
  assert.equal(safeFileName("a/b/177K-01.op2"), "177K-01.op2");
  assert.equal(safeFileName('x<y>:z?.xlsx'), "x_y__z_.xlsx");
  assert.equal(safeFileName("NUL.txt"), "_NUL.txt");
  assert.equal(safeFileName("name. "), "name");
  assert.equal(safeFileName(""), null);
  assert.equal(safeFileName(".."), null);
});

test("허용된 두 경로만, 이름 겹침은 거절", () => {
  const ok = validateBundleItems([
    { url: "https://10.14.42.145:9091/api/download?filepath=a", fileName: "a.f06" },
    { url: "http://127.0.0.1:9091/api/analysis/export-xlsx?json_path=b", fileName: "b_Results.xlsx" },
  ]);
  assert.equal(ok.ok, true);
  assert.equal(ok.items.length, 2);
  assert.equal(validateBundleItems([{ url: "https://x/api/admin/users", fileName: "a" }]).ok, false);
  assert.equal(validateBundleItems([{ url: "file:///C:/a", fileName: "a" }]).ok, false);
  assert.equal(validateBundleItems([]).ok, false);
  assert.equal(validateBundleItems([
    { url: "http://h/api/download?filepath=a", fileName: "A.f06" },
    { url: "http://h/api/download?filepath=b", fileName: "a.F06" },
  ]).ok, false);
});

test("인증 머리말만 통과", () => {
  assert.deepEqual(pickAuthHeader({ Authorization: "Bearer t", Cookie: "x" }), { Authorization: "Bearer t" });
  assert.deepEqual(pickAuthHeader(null), {});
});

test("저장 폴더에 쓸 수 없으면(본문이 늦게 와도) 멈추지 않고 실패로 알린다", { timeout: 5000 }, async (t) => {
  const server = http.createServer((req, res) => {
    res.writeHead(200);
    res.flushHeaders();
    setTimeout(() => res.end(Buffer.alloc(256 * 1024, 1)), 150); // 머리말 먼저, 본문은 나중에
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  t.after(() => { server.closeAllConnections?.(); server.close(); });
  const base = `http://127.0.0.1:${server.address().port}/api/download?filepath=`;
  const missingDir = path.join(tmpDir(), "없는폴더");
  const v = validateBundleItems([
    { url: base + "a", fileName: "a.op2" },
    { url: base + "b", fileName: "b.op2" },
  ]);
  const results = await saveBundle({ dir: missingDir, items: v.items, fetchImpl: fetch });
  assert.deepEqual(results.map((r) => r.ok), [false, false]);
  assert.match(results[0].error, /ENOENT/);
});

test("받아서 저장하고, 실패한 것은 따로 알려 주며 반쪽 파일을 남기지 않는다", async (t) => {
  const big = Buffer.alloc(3 * 1024 * 1024, 7);
  const server = http.createServer((req, res) => {
    const u = new URL(req.url, "http://x");
    if (req.headers.authorization !== "Bearer tok") { res.writeHead(401); res.end(); return; }
    const p = u.searchParams.get("filepath");
    if (p === "big") { res.writeHead(200); res.end(big); return; }
    if (p === "gone") {
      res.writeHead(404, { "content-type": "application/json" });
      res.end(JSON.stringify({ detail: "파일을 찾을 수 없습니다." }));
      return;
    }
    if (p === "cut") { res.writeHead(200, { "content-length": "1000" }); res.write("abc"); res.destroy(); return; }
    res.writeHead(200); res.end("hello");
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  t.after(() => { server.closeAllConnections?.(); server.close(); });
  const base = `http://127.0.0.1:${server.address().port}/api/download?filepath=`;
  const dir = tmpDir();
  fs.writeFileSync(path.join(dir, "small.f06"), "old");

  const v = validateBundleItems([
    { url: base + "small", fileName: "small.f06" },
    { url: base + "gone", fileName: "gone.op2" },
    { url: base + "cut", fileName: "cut.op2" },
    { url: base + "big", fileName: "big.op2" },
  ]);
  assert.deepEqual(existingNames(dir, v.items), ["small.f06"]);
  const progress = [];
  const results = await saveBundle({
    dir, items: v.items, headers: { Authorization: "Bearer tok" }, fetchImpl: fetch,
    onProgress: (p) => progress.push(p),
  });

  assert.deepEqual(results.map((r) => r.ok), [true, false, false, true]);
  assert.equal(results[1].status, 404);
  assert.equal(results[1].error, "파일을 찾을 수 없습니다.");
  assert.equal(fs.readFileSync(path.join(dir, "small.f06"), "utf8"), "hello");
  assert.equal(fs.statSync(path.join(dir, "big.op2")).size, big.length);
  assert.equal(fs.existsSync(path.join(dir, "gone.op2")), false);
  assert.equal(fs.existsSync(path.join(dir, "cut.op2")), false);
  assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith(".part")), []);
  assert.ok(progress.some((p) => p.fileName === "big.op2" && p.received === big.length));
  assert.equal(progress[0].count, 4);
});
