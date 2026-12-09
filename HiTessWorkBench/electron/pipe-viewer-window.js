// 이중관 PSA 3D 결과 뷰어 창 (2026-12-09).
//
// 서버가 PipeViewer3D 로 만든 HTML 한 장(three.js 와 모델 데이터가 모두 들어 있음, 1~3 MB)을 별도 창에 띄운다.
//  - 디스크에 쓰지 않는다: 회사 DRM 이 C: 에 쓴 파일을 감쌀 수 있어서, HTML 은 메모리에 두고 전용 프로토콜
//    (hitess-pv://)로 이 창에만 내준다. data: URL 은 2 MB 한도라 큰 모델이 안 열린다.
//  - 외부 통신 없음: CSP 로 connect-src 'none', 새 창과 다른 주소로 이동은 막는다. preload 없음, sandbox.
//  - 같은 해석 작업이면 열린 창을 다시 쓴다. 창을 닫으면 HTML 을 메모리에서 지운다.
//  - 화면 테마와 색상 선택은 뷰어가 localStorage 에 기억한다(persist 세션).
const crypto = require("crypto");

const PIPE_VIEWER_SCHEME = "hitess-pv";
const PIPE_VIEWER_HOST = "viewer";
const PIPE_VIEWER_PARTITION = "persist:pipe-viewer";
const MAX_HTML_CHARS = 80 * 1024 * 1024;
const PIPE_VIEWER_CSP =
  "default-src 'none'; " +
  "script-src 'unsafe-inline'; " +
  "style-src 'unsafe-inline'; " +
  "img-src data: blob:; " +
  "font-src data:; " +
  "connect-src 'none'; " +
  "base-uri 'none'; " +
  "form-action 'none'";

/**
 * 앱 준비(ready) 전에 불러야 한다 — 표준 스킴으로 등록해야 localStorage 가 동작한다.
 * ⚠ registerSchemesAsPrivileged 는 앱에서 한 번만 부를 수 있다. 다른 스킴이 생기면 이 목록에 합친다.
 */
function registerPipeViewerScheme(protocol) {
  protocol.registerSchemesAsPrivileged([
    { scheme: PIPE_VIEWER_SCHEME, privileges: { standard: true, secure: true } },
  ]);
}

/** 렌더러가 보낸 열기 요청을 검증한다. 잘못되면 { error }. */
function buildPipeViewerOpen(payload) {
  const { key, title, html } = payload || {};
  if (typeof html !== "string" || !html) return { error: "뷰어 내용이 비어 있습니다." };
  if (html.length > MAX_HTML_CHARS) return { error: "뷰어 파일이 너무 큽니다." };
  const head = html.slice(0, 64).trimStart().toLowerCase();
  if (!head.startsWith("<!doctype html") && !head.startsWith("<html")) {
    return { error: "뷰어 파일 형식이 올바르지 않습니다." };
  }
  const text = (value, max) => String(value || "").replace(/[\r\n]+/g, " ").trim().slice(0, max);
  return {
    key: text(key, 500) || "default",
    title: text(title, 200) || "이중관 PSA 3D 결과 뷰어",
    html,
  };
}

function pipeViewerUrl(id, hash = "res=1") {
  return `${PIPE_VIEWER_SCHEME}://${PIPE_VIEWER_HOST}/${id}/index.html${hash ? `#${hash}` : ""}`;
}

/** 이 창에 띄운 문서(같은 id)인지. 해시만 다른 것은 같은 문서로 본다. */
function isOwnViewerUrl(rawUrl, id) {
  try {
    const u = new URL(rawUrl);
    return u.protocol === `${PIPE_VIEWER_SCHEME}:` && u.host === PIPE_VIEWER_HOST && u.pathname === `/${id}/index.html`;
  } catch {
    return false;
  }
}

/** 요청 주소에서 문서 id 를 꺼낸다. 형식이 다르면 null. */
function viewerIdOfRequest(rawUrl) {
  try {
    const u = new URL(rawUrl);
    if (u.protocol !== `${PIPE_VIEWER_SCHEME}:` || u.host !== PIPE_VIEWER_HOST) return null;
    const m = /^\/([0-9a-f]{32})\/index\.html$/.exec(u.pathname);
    return m ? m[1] : null;
  } catch {
    return null;
  }
}

/** main 프로세스에 IPC 를 등록한다. getMainWindow 는 본체 창(요청을 받아 줄 유일한 창)을 돌려준다. */
function registerPipeViewerWindow({ BrowserWindow, ipcMain, session, screen, getMainWindow, iconPath }) {
  const docs = new Map();        // id -> html
  const windows = new Map();     // key -> { win, id }
  let sessionReady = false;

  function viewerSession() {
    const ses = session.fromPartition(PIPE_VIEWER_PARTITION);
    if (!sessionReady) {
      sessionReady = true;
      ses.protocol.handle(PIPE_VIEWER_SCHEME, (request) => {
        const id = viewerIdOfRequest(request.url);
        const html = id ? docs.get(id) : null;
        if (!html) return new Response("Not found", { status: 404, headers: { "content-type": "text/plain" } });
        return new Response(html, {
          status: 200,
          headers: {
            "content-type": "text/html; charset=utf-8",
            "content-security-policy": PIPE_VIEWER_CSP,
            "cache-control": "no-store",
          },
        });
      });
      ses.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
    }
    return ses;
  }

  ipcMain.handle("pipeViewer:open", async (event, payload) => {
    const mainWindow = getMainWindow();
    if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
      return { ok: false, error: "본체 창에서만 열 수 있습니다." };
    }
    const info = buildPipeViewerOpen(payload);
    if (info.error) return { ok: false, error: info.error };

    const id = crypto.randomBytes(16).toString("hex");
    docs.set(id, info.html);
    const ses = viewerSession();

    const existing = windows.get(info.key);
    if (existing && existing.win && !existing.win.isDestroyed()) {
      docs.delete(existing.id);
      existing.id = id;
      existing.title = info.title;
      existing.win.setTitle(info.title);
      try {
        await existing.win.loadURL(pipeViewerUrl(id));
      } catch (e) {
        return { ok: false, error: e?.message || String(e) };
      }
      if (existing.win.isMinimized()) existing.win.restore();
      // 처음 로드가 실패해 ready-to-show 가 오지 않은 창은 숨은 채 남아 있다 — 다시 쓸 때 보여 준다
      if (!existing.win.isVisible()) {
        existing.win.maximize();
        existing.win.show();
      }
      existing.win.focus();
      return { ok: true, reused: true };
    }

    const { width: screenW, height: screenH } = screen.getPrimaryDisplay().workAreaSize;
    const win = new BrowserWindow({
      width: Math.min(1600, screenW - 60),
      height: Math.min(1000, screenH - 60),
      minWidth: 800,
      minHeight: 600,
      title: info.title,
      // parent 미설정: Studio 창과 같은 이유(본체와 포커스, z-order 가 묶이지 않게)
      show: false,
      backgroundColor: "#0b1220",
      autoHideMenuBar: true,
      icon: iconPath,
      webPreferences: {
        session: ses,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    const entry = { win, id, title: info.title };
    windows.set(info.key, entry);

    win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    win.webContents.on("will-navigate", (e, url) => {
      if (!isOwnViewerUrl(url, entry.id)) e.preventDefault();
    });
    win.webContents.on("will-redirect", (e, url) => {
      if (!isOwnViewerUrl(url, entry.id)) e.preventDefault();
    });
    // 창 제목은 해석 작업 이름으로 고정(뷰어 HTML 의 <title> 은 CSV 이름뿐이라 여러 창을 구분하기 어렵다)
    win.on("page-title-updated", (e) => {
      e.preventDefault();
      win.setTitle(entry.title);
    });
    win.once("ready-to-show", () => {
      win.maximize();
      win.show();
      win.focus();
    });
    win.on("closed", () => {
      docs.delete(entry.id);
      if (windows.get(info.key) === entry) windows.delete(info.key);
    });

    try {
      await win.loadURL(pipeViewerUrl(id));
    } catch (e) {
      // 첫 로드가 실패하면 숨은 창이 남지 않게 닫는다(closed 처리가 map 과 HTML 을 정리)
      if (!win.isDestroyed()) win.destroy();
      return { ok: false, error: e?.message || String(e) };
    }
    return { ok: true, reused: false };
  });

  // 본체가 닫힐 때 결과 창도 닫는다 — 남으면 앱이 끝나지 않고, 다시 실행해도 본체가 안 열린다.
  function closeAllPipeViewerWindows() {
    for (const entry of [...windows.values()]) {
      if (entry.win && !entry.win.isDestroyed()) entry.win.close();
    }
    windows.clear();
    docs.clear();
  }

  // 로그아웃 때도 닫는다 — 공용 PC 에서 앞사람의 해석 결과 창이 남지 않게
  ipcMain.handle("pipeViewer:closeAll", (event) => {
    const mainWindow = getMainWindow();
    if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
      return { ok: false, error: "본체 창에서만 닫을 수 있습니다." };
    }
    closeAllPipeViewerWindows();
    return { ok: true };
  });

  return { closeAllPipeViewerWindows };
}

module.exports = {
  PIPE_VIEWER_SCHEME,
  PIPE_VIEWER_CSP,
  registerPipeViewerScheme,
  registerPipeViewerWindow,
  buildPipeViewerOpen,
  pipeViewerUrl,
  isOwnViewerUrl,
  viewerIdOfRequest,
};
