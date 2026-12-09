const test = require("node:test");
const assert = require("node:assert");
const {
  buildPipeViewerOpen, pipeViewerUrl, isOwnViewerUrl, viewerIdOfRequest, PIPE_VIEWER_CSP,
} = require("./pipe-viewer-window");

const ID = "0123456789abcdef0123456789abcdef";

test("HTML 이 아닌 내용은 거절한다", () => {
  assert.ok(buildPipeViewerOpen({ html: "" }).error);
  assert.ok(buildPipeViewerOpen({ html: "HHIDRMC\u0000" }).error);
  assert.ok(buildPipeViewerOpen(null).error);
});

test("정상 요청은 제목과 키를 다듬어 돌려준다", () => {
  const info = buildPipeViewerOpen({ key: "C:/job", title: "가\r\n나", html: "\n<!DOCTYPE html><html></html>" });
  assert.equal(info.error, undefined);
  assert.equal(info.key, "C:/job");
  assert.equal(info.title, "가 나");
  const fallback = buildPipeViewerOpen({ html: "<html></html>" });
  assert.equal(fallback.key, "default");
  assert.equal(fallback.title, "이중관 PSA 3D 결과 뷰어");
});

test("문서 주소와 요청 id", () => {
  const url = pipeViewerUrl(ID);
  assert.equal(url, `hitess-pv://viewer/${ID}/index.html#res=1`);
  assert.equal(viewerIdOfRequest(url), ID);
  assert.equal(viewerIdOfRequest("hitess-pv://viewer/../etc/index.html"), null);
  assert.equal(viewerIdOfRequest("https://example.com/" + ID + "/index.html"), null);
});

test("해시만 바뀐 이동은 같은 문서, 다른 주소는 막을 대상", () => {
  assert.ok(isOwnViewerUrl(pipeViewerUrl(ID, "lc=L28"), ID));
  assert.ok(!isOwnViewerUrl(pipeViewerUrl("f".repeat(32)), ID));
  assert.ok(!isOwnViewerUrl("https://example.com/", ID));
});

test("CSP 는 외부 통신을 막는다", () => {
  assert.match(PIPE_VIEWER_CSP, /connect-src 'none'/);
  assert.match(PIPE_VIEWER_CSP, /default-src 'none'/);
});
