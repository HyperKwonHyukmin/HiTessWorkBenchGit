// 해석 결과 파일 여러 개를 사용자가 고른 폴더 하나에 저장한다(Truss Structural Assessment '한 폴더에 모두 저장').
//
// 파일마다 저장 창을 띄우던 <a download> 대신, main 이 서버에서 받아 폴더에 바로 쓴다.
// OP2 는 수백 MB 일 수 있어 렌더러 메모리에 올리지 않고 받는 대로 디스크에 흘려 쓴다.
// 계획: 2026-12-03 요청(xlsx, f06, op2 를 한 번에 같은 폴더로).
//
// 지키는 것
// - 받을 수 있는 서버 경로는 ALLOWED_PATHS 두 개뿐(화면이 넘긴 값으로 아무 주소나 받지 않게).
// - 저장 이름은 파일 이름만 남기고 Windows 금지 글자와 예약 이름을 걸러 고른 폴더 밖으로 나가지 못하게.
// - 쓰기는 <이름>.part → rename. 받다가 끊겨도 반쪽 파일이 남거나 기존 파일을 망가뜨리지 않게.
const fs = require("fs");
const path = require("path");
const { pipeline } = require("stream/promises");

const ALLOWED_PATHS = new Set(["/api/download", "/api/analysis/export-xlsx"]);
const MAX_ITEMS = 50;
const RESERVED_NAMES = /^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)/i;

/** 저장할 파일 이름을 안전하게 — 경로 성분을 버리고 금지 글자를 '_' 로. 못 쓰면 null. */
function safeFileName(name) {
  let s = String(name ?? "").split(/[\\/]/).pop();
  s = s.replace(/[<>:"|?*\u0000-\u001f]/g, "_").replace(/[. ]+$/, "").trim();
  if (!s || s === "." || s === "..") return null;
  if (RESERVED_NAMES.test(s)) s = `_${s}`;
  return s.length > 200 ? null : s;
}

/** 화면이 넘긴 목록을 검사한다. 통과하면 { ok, items:[{url, fileName}] }. */
function validateBundleItems(items) {
  if (!Array.isArray(items) || items.length === 0) return { ok: false, error: "저장할 파일이 없습니다." };
  if (items.length > MAX_ITEMS) return { ok: false, error: `한 번에 ${MAX_ITEMS}개까지 저장할 수 있습니다.` };
  const out = [];
  const seen = new Set();
  for (const it of items) {
    let u;
    try { u = new URL(String(it?.url ?? "")); } catch { return { ok: false, error: "잘못된 주소가 있습니다." }; }
    if (u.protocol !== "http:" && u.protocol !== "https:") return { ok: false, error: "잘못된 주소가 있습니다." };
    if (!ALLOWED_PATHS.has(u.pathname)) return { ok: false, error: `허용되지 않은 경로입니다: ${u.pathname}` };
    const fileName = safeFileName(it?.fileName);
    if (!fileName) return { ok: false, error: "파일 이름이 비어 있거나 쓸 수 없습니다." };
    const key = fileName.toLowerCase();
    if (seen.has(key)) return { ok: false, error: `같은 이름이 두 번 있습니다: ${fileName}` };
    seen.add(key);
    out.push({ url: u.toString(), fileName });
  }
  return { ok: true, items: out };
}

/** 폴더에 이미 있는 이름(덮어쓰기 확인용). */
function existingNames(dir, items) {
  return items.filter((it) => fs.existsSync(path.join(dir, it.fileName))).map((it) => it.fileName);
}

/** 서버 오류 본문에서 사람이 읽을 문구를 꺼낸다(FastAPI 는 {"detail": ...}). */
async function errorDetail(res) {
  let text = "";
  try { text = (await res.text()).slice(0, 2000); } catch { /* 본문 없음 */ }
  try {
    const d = JSON.parse(text)?.detail;
    if (typeof d === "string" && d) return d;
  } catch { /* JSON 아님 */ }
  return text.trim().slice(0, 300);
}

async function renameWithRetry(from, to, tries = 4) {
  for (let i = 0; ; i++) {
    try { await fs.promises.rename(from, to); return; } catch (e) {
      // 갓 쓴 파일을 보안 프로그램(DRM 등)이 잠깐 잡고 있을 수 있다
      if (i >= tries - 1 || !["EBUSY", "EPERM", "EACCES"].includes(e?.code)) throw e;
      await new Promise((r) => setTimeout(r, 400 * (i + 1)));
    }
  }
}

/** 파일 하나를 받아 dest 에 쓴다. 실패하면 Error(status 포함)를 던지고 .part 를 지운다. */
async function downloadOne({ fetchImpl, url, headers, destPath, onBytes }) {
  const res = await fetchImpl(url, { method: "GET", headers });
  if (!res.ok) {
    const err = new Error((await errorDetail(res)) || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  const total = Number(res.headers.get("content-length")) || 0;
  const part = `${destPath}.part`;
  let received = 0;
  // 본문을 Buffer 조각으로 흘려 주는 원천. 받는 대로 바이트를 센다.
  // pipeline 이 실패하면 이 generator 를 닫고(finally) 남은 네트워크 본문을 취소한다.
  async function* chunks() {
    if (!res.body || typeof res.body.getReader !== "function") {
      const buf = Buffer.from(await res.arrayBuffer());
      received = buf.length;
      onBytes?.(received, total);
      yield buf;
      return;
    }
    const reader = res.body.getReader();
    let done = false;
    try {
      while (!done) {
        const step = await reader.read();
        done = step.done;
        if (done) break;
        const buf = Buffer.from(step.value);
        received += buf.length;
        onBytes?.(received, total);
        yield buf;
      }
    } finally {
      if (!done) { try { await reader.cancel(); } catch { /* 이미 끊김 */ } }
    }
  }
  try {
    // 쓰기 스트림을 만들자마자 pipeline 에 넘긴다(사이에 await 없음) — 파일 열기 실패(쓸 수 없는 폴더,
    // 끊긴 네트워크 드라이브)나 디스크 부족 오류가 리스너 없이 터져 main 이 죽거나 drain 을 영영
    // 기다리던 결함(2026-12-03 리뷰에서 재현)을 막는다. pipeline 이 오류 처리와 backpressure 를 맡는다.
    await pipeline(chunks, fs.createWriteStream(part));
    await renameWithRetry(part, destPath);
    return received;
  } catch (e) {
    try { fs.unlinkSync(part); } catch { /* 없으면 그만 */ }
    throw e;
  }
}

/**
 * 목록을 차례로 받아 dir 에 저장한다. 하나가 실패해도 나머지는 계속 받는다.
 * @returns {Promise<Array<{fileName, ok, bytes?, status?, error?}>>}
 */
async function saveBundle({ dir, items, headers = {}, fetchImpl, onProgress }) {
  const results = [];
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    let last = 0;
    const report = (received, total) => {
      const now = Date.now();
      if (now - last < 250 && received !== total) return;
      last = now;
      onProgress?.({ index: i, count: items.length, fileName: it.fileName, received, total });
    };
    report(0, 0);
    try {
      const bytes = await downloadOne({
        fetchImpl, url: it.url, headers, destPath: path.join(dir, it.fileName), onBytes: report,
      });
      last = 0;
      report(bytes, bytes); // 크기를 모르는 응답(content-length 없음)도 끝을 알린다
      results.push({ fileName: it.fileName, ok: true, bytes });
    } catch (e) {
      results.push({ fileName: it.fileName, ok: false, status: e?.status ?? null, error: e?.message || String(e) });
    }
  }
  return results;
}

/** 화면이 넘긴 머리말 중 인증만 통과시킨다. */
function pickAuthHeader(headers) {
  const v = headers?.Authorization ?? headers?.authorization;
  return typeof v === "string" && v ? { Authorization: v } : {};
}

module.exports = {
  ALLOWED_PATHS, safeFileName, validateBundleItems, existingNames, downloadOne, saveBundle, pickAuthHeader,
};
