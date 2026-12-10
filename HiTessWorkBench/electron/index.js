const { app, BrowserWindow, screen, ipcMain, shell, session, dialog, net, safeStorage, protocol } = require("electron");
const path    = require("path");
const fs      = require("fs");
const http    = require("http");
const https   = require("https");
const os      = require("os");
const crypto  = require("crypto");
const { spawn } = require("child_process");
const { buildUpdateHelperVbs } = require("./update-helper");
const {
  ViewerSessionRegistry, isSourceStale, sessionKeyOf, MULTI_INSTANCE_VIEWERS,
} = require("./viewer-sessions");
const { responseHeadersWithWorkbenchCsp } = require("./response-security");
const logbookBridge = require("./logbook-bridge");
const { externalAppBinding, redirectIntoExternalApp } = require("./external-app-paths");
const clientTelemetry = require("./client-telemetry");
const { registerVideoWindow } = require("./video-window");
const { registerPipeViewerScheme, registerPipeViewerWindow } = require("./pipe-viewer-window");
const { requestWindowsLogin } = require("./windows-login");
const deviceLogin = require("./device-login");
const { installCertificatePinning, serverFetch, secureServerUrl, DEV_PINS } = require("./server-pins");
const { installSingleInstance } = require("./single-instance");
const studioSettings = require("./studio-settings");
const resultBundle = require("./result-bundle");
const { createStatusFetcher, refreshPlan } = require("./status-poll");

// 앱 이름 — Studio 등 자식 BrowserWindow 가 window.alert()/confirm() 호출 시
// 다이얼로그 제목으로 사용됨. 미설정 시 개발 모드 기본값 'electron-app' 이 노출되므로,
// 패키징 여부와 무관하게 일관된 브랜드명을 강제 설정한다.
// userData 폴더 경로(viewers 캐시 등)도 이 이름을 따라 결정됨.
app.setName("HiTESS WorkBench");
// 이중관 PSA 3D 결과 뷰어 창의 전용 스킴(hitess-pv://) — 앱 ready 전에 등록해야 한다.
registerPipeViewerScheme(protocol);

let mainWindow;

// 중복 실행 막기 — 잠금 기준이 userData 폴더라 setName 뒤에 건다(설명은 single-instance.js).
// createWindow 는 함수 선언이라 여기서 넘겨도 된다(두 번째 실행 신호는 ready 뒤에만 온다).
const hasSingleInstanceLock = installSingleInstance({
  app,
  getMainWindow: () => mainWindow,
  getAllWindows: () => BrowserWindow.getAllWindows(),
  createWindow: () => createWindow(),
});

// ── Studio(viewer) 세션 레지스트리 ────────────────────────────────────────
// 과거엔 창 1개(viewerWindow) + 전역 컨텍스트 1벌이었다. 그래서 다른 Studio 를 열면
// 먼저 띄운 창이 교체되고 컨텍스트도 덮어써져, Model Builder Studio 와 Module Unit
// Studio 를 오가며 작업할 수 없었다. 이제 viewerId 별로 독립 창 + 독립 컨텍스트를 갖는다.
//
// ⚠️ 핵심 규약: Studio 가 호출하는 IPC 핸들러는 반드시 '요청을 보낸 창'(event.sender)
//    으로 자기 세션을 찾는다. "현재 활성 Studio" 전역을 두고 전환할 때 스왑하는 방식은
//    쓰지 않는다 — 백그라운드 Studio 가 IPC 를 한 번이라도 호출하면 다른 Studio 의
//    컨텍스트(outputDir / parentAnalysisId)로 해석 요청이 나가고, 오류 없이 조용히
//    잘못된 모델이 해석되기 때문이다.
//
// session = {
//   viewerId, win,
//   initialFolder,       // viewer:getInitialFolder 가 반환할 절대경로
//   parentAnalysisId,    // runUnitStructural / exportUnitBdf / uploadEvaluationArtifact 용 Analysis.id
//   serverUrl,           // Studio 오픈 시점의 프론트 API_BASE_URL
//   outputDir,           // 서버측 산출 폴더(Mooring / SidePassage / ModelBuilder solve 의 기준 경로)
//   sidePassageBdfName,  // SidePassage 원본 BDF 파일명(폴더 내 원본 식별용)
// }
// 레지스트리 본체는 viewer-sessions.js (Electron 비의존 · 단위 테스트 대상).
const viewerSessions = new ViewerSessionRegistry();

// IPC 발신 창으로부터 세션 해소. 못 찾으면 null — 폴백으로 다른 세션을 쓰지 않는다(위 규약).
function sessionFromEvent(event) {
  return viewerSessions.fromWebContentsId(event?.sender?.id);
}

function windowOfSession(session) {
  return viewerSessions.windowOf(session);
}

// Studio 전용 IPC 가 세션을 해소하지 못했을 때의 공통 실패 응답.
function noSessionError() {
  return {
    ok: false,
    error: "이 Studio 창의 세션 정보를 찾을 수 없습니다. WorkBench 에서 Studio 를 다시 여세요.",
  };
}

// 살아 있는 Studio 창 목록(닫힌 세션은 정리).
function liveViewerSessions() {
  return viewerSessions.live();
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 980,
    minWidth: 1024,
    minHeight: 760,
    title: "HiTESS WorkBench",
    frame: true,
    backgroundColor: '#002554', // 초기 로딩 색상
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
      zoomFactor: 1.0,
    },
    show: false, // 준비될 때까지 숨김
    autoHideMenuBar: true,
    icon: path.join(__dirname, "icon.ico")
  });

  // 본체에서 파일을 다운로드(예: Excel 리포트)할 때 '다른 이름으로 저장' 대화상자 제목에
  // blob:/http URL 이 노출되지 않도록 처리(외부 앱 창과 동일한 보호를 본체 세션에도 적용).
  installCleanSaveDialogTitle(mainWindow.webContents.session);

  // [핵심 수정] 개발 모드 vs 배포 모드 구분
  // packager로 빌드된 앱은 app.isPackaged가 true가 됩니다.
  if (app.isPackaged) {
    // 배포 모드: 빌드된 index.html 파일 로드
    // dist_electron/.../resources/app/frontend/dist/index.html 경로를 찾습니다.
    mainWindow.loadFile(path.join(__dirname, "../frontend/dist/index.html"));
  } else {
    // 개발 모드: localhost 서버 로드
    mainWindow.loadURL("http://localhost:5173");
  }

  // Electron은 origin별 페이지 배율을 userData/Preferences에 저장한다.
  // 과거 자동 축소 값(예: localhost 70%)이 남아 있어도 본체는 항상 100%로 복원한다.
  mainWindow.webContents.on("did-finish-load", () => {
    mainWindow.webContents.setZoomFactor(1.0);
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow.show();
    mainWindow.focus();
    // 개발 모드에서만 개발자 도구 자동 오픈 (Network/Console 디버깅용)
    if (!app.isPackaged) {
      mainWindow.webContents.openDevTools({ mode: 'detach' });
    }
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
    // 본체(WorkBench) 종료 시, parent 미설정으로 독립 실행되는 외부 앱 창들도 함께 닫는다.
    //   (포커스는 분리하되 종료는 본체에 종속시킨다.)
    for (const externalWin of [...appWindows.values()]) {
      if (externalWin && !externalWin.isDestroyed()) externalWin.close();
    }
    appWindows.clear();
    // 영상 창도 닫는다 — 남으면 앱이 종료되지 않고 워터마크(앞사람 이름)가 화면에 남는다
    videoWindowControl.closeVideoWindow();
    // 이중관 PSA 3D 결과 뷰어 창도 닫는다(같은 이유)
    pipeViewerControl.closeAllPipeViewerWindows();
  });
}

// ── 사용 기록: PC 정보 + 크래시 보관함 ───────────────────────────────
// 화면이 죽으면 그 화면은 서버로 보고할 수 없다. main 이 파일에 쌓아 두고,
// 다음에 로그인한 화면이 'app:take-client-errors' 로 꺼내 서버(/api/activity/client-error)로 보낸다.
function pendingClientErrorsPath() {
  return path.join(app.getPath("userData"), "pending-client-errors.json");
}

ipcMain.handle("app:client-info", () => clientTelemetry.clientInfo());

ipcMain.handle("app:take-client-errors", () =>
  clientTelemetry.takePending(pendingClientErrorsPath()));

app.on("render-process-gone", (_event, webContents, details) => {
  let title = "";
  let url = "";
  try { title = webContents.getTitle(); url = webContents.getURL(); } catch { /* 이미 파괴됨 */ }
  const record = clientTelemetry.renderGoneRecord(details, title, url);
  if (record) clientTelemetry.appendPending(pendingClientErrorsPath(), record);
});

app.on("child-process-gone", (_event, details) => {
  const record = clientTelemetry.childGoneRecord(details);
  if (record) clientTelemetry.appendPending(pendingClientErrorsPath(), record);
});

ipcMain.on("open-external", (_, url) => {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      console.warn("[Security] open-external blocked non-http protocol:", parsed.protocol);
      return;
    }
    shell.openExternal(url);
  } catch {
    console.warn("[Security] open-external blocked invalid URL:", url);
  }
});

// ──────────────────────────────────────────────────────────────
// 외부/별도 웹앱을 WorkBench '내부'의 별도 창(BrowserWindow)으로 띄운다.
// shell.openExternal(시스템 브라우저) 과 달리, WorkBench 에 속한 프로그램처럼
// 보이도록 자식 창으로 연다. payload = { url, title? }
// URL 별로 창을 1개만 유지(재호출 시 기존 창 포커스) → 중복 창 방지.
// 보안: http/https 만 허용. 외부 웹앱이므로 WorkBench preload(IPC)는 주입하지 않는다(격리).
// ──────────────────────────────────────────────────────────────
const appWindows = new Map(); // url -> BrowserWindow
// 다리(bridge)가 붙은 외부 앱 창의 메타 — webContents.id -> { key, bridge, origin }.
// origin 은 그 창을 연 URL 의 origin 이다. 다리 IPC 는 이 origin 에서 온 요청만 받는다.
const appWindowMeta = new Map();
// 프록시로 연 외부 앱 창 — webContents.id -> { origin, base }. 프록시 밖으로 새는 요청
// (새로고침·CSS url(/…)·JS 로 만든 링크)을 그 앱 경로 아래로 돌리는 데 쓴다(external-app-paths.js).
const externalAppBindings = new Map();
const APP_WINDOW_BRIDGES = new Set([logbookBridge.LOGBOOK_BRIDGE]);

// 다운로드 저장 대화상자('다른 이름으로 저장') 제목에 다운로드 소스 URL(blob:/http...)이
// 노출되는 것을 막는다. 외부 앱이 파일을 다운로드하면 Electron 기본 저장창의 제목이 URL 로
// 잡히므로, will-download 를 가로채 깔끔한 제목 + 원본 파일명으로 교체한다.
// (item.savePath 미설정, 즉 사용자에게 저장창을 띄우는 경우에만 적용됨)
// 세션당 1회만 설치하여 중복 리스너를 방지한다.
const _saveDialogTitleHookedSessions = new WeakSet();
function installCleanSaveDialogTitle(ses) {
  if (!ses || _saveDialogTitleHookedSessions.has(ses)) return;
  _saveDialogTitleHookedSessions.add(ses);
  ses.on("will-download", (_event, item) => {
    try {
      item.setSaveDialogOptions({
        title: "파일 저장",
        defaultPath: item.getFilename(),
      });
    } catch { /* 무시 */ }
  });
}

async function clearExternalAppSessionData(ses, origin) {
  if (!ses) return;
  try {
    await ses.clearCache();
  } catch (e) {
    console.warn("[open-app-window] clearCache failed:", e?.message || e);
  }
  try {
    await ses.clearStorageData({
      origin,
      storages: ["serviceworkers", "cachestorage"],
    });
  } catch (e) {
    console.warn("[open-app-window] clearStorageData failed:", e?.message || e);
  }
}

ipcMain.handle("open-app-window", async (_e, payload = {}) => {
  const { url, title, windowKey, clearCache = false } = payload || {};
  // bridge: 'logbook' 일 때만 전용 preload 를 붙인다(그 외 외부 앱 창은 preload 없이 격리).
  const bridge = APP_WINDOW_BRIDGES.has(payload?.bridge) ? payload.bridge : null;
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return { ok: false, error: "잘못된 URL 입니다." };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { ok: false, error: "http/https 주소만 열 수 있습니다." };
  }
  const key = windowKey || url;
  const proxyBinding = externalAppBinding(url);

  // 이미 열린 창이 있으면 재사용(포커스)
  let existing = appWindows.get(key);
  // 다리 유무가 다른 창은 재사용하지 않는다(preload 는 창을 만들 때만 붙일 수 있다).
  if (existing && !existing.isDestroyed()
      && (appWindowMeta.get(existing.webContents.id)?.bridge || null) !== bridge) {
    existing.destroy();
    existing = null;
  }
  if (existing && !existing.isDestroyed()) {
    const meta = appWindowMeta.get(existing.webContents.id);
    if (meta) meta.origin = parsed.origin;
    if (proxyBinding) externalAppBindings.set(existing.webContents.id, proxyBinding);
    else externalAppBindings.delete(existing.webContents.id);
    if (clearCache) {
      await clearExternalAppSessionData(existing.webContents.session, parsed.origin);
    }
    try {
      await existing.loadURL(url, {
        extraHeaders: clearCache ? "Cache-Control: no-cache\r\nPragma: no-cache\r\n" : undefined,
      });
    } catch { /* 외부 서버 미기동 등은 기존 창의 Electron 오류 화면에 맡김 */ }
    if (existing.isMinimized()) existing.restore();
    existing.focus();
    return { ok: true, reused: true, cacheCleared: Boolean(clearCache) };
  }

  const { width: screenW, height: screenH } = screen.getPrimaryDisplay().workAreaSize;
  const win = new BrowserWindow({
    width: Math.min(1280, screenW - 80),
    height: Math.min(900, screenH - 80),
    minWidth: 800,
    minHeight: 600,
    title: title || "HiTESS WorkBench",
    // parent 미설정: 부모-자식 창은 Windows 에서 포커스/z-order 가 묶여, 외부 앱 창을
    //   선택하면 OS 가 WorkBench 본체까지 함께 앞으로 끌어올린다(멀티모니터에서 본체가
    //   튀어나옴). 독립 top-level 창으로 두어 포커스/선택을 본체와 분리한다.
    //   (Studio 창(viewer:open) 과 동일한 이유 — 해당 핸들러 주석 참고)
    backgroundColor: "#002554",
    autoHideMenuBar: true,
    icon: path.join(__dirname, "icon.ico"),
    show: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      ...(bridge === logbookBridge.LOGBOOK_BRIDGE
        ? { preload: path.join(__dirname, "logbook-preload.js"), sandbox: true }
        : {}),
    },
  });

  appWindows.set(key, win);
  const webContentsId = win.webContents.id;
  if (bridge) appWindowMeta.set(webContentsId, { key, bridge, origin: parsed.origin });
  if (proxyBinding) externalAppBindings.set(webContentsId, proxyBinding);
  // 외부 앱이 파일을 다운로드할 때 저장창 제목에 URL 이 노출되지 않도록 처리.
  installCleanSaveDialogTitle(win.webContents.session);
  win.once("ready-to-show", () => { win.show(); win.focus(); });
  win.on("closed", () => {
    if (appWindows.get(key) === win) appWindows.delete(key);
    appWindowMeta.delete(webContentsId);
    externalAppBindings.delete(webContentsId);
  });

  // 창 내부에서 새 창 요청(window.open/target=_blank) 시 → 시스템 브라우저로 위임(무한 자식창 방지)
  win.webContents.setWindowOpenHandler(({ url: u }) => {
    try {
      const p = new URL(u);
      if (p.protocol === "http:" || p.protocol === "https:") shell.openExternal(u);
    } catch { /* 무시 */ }
    return { action: "deny" };
  });

  try {
    if (clearCache) {
      await clearExternalAppSessionData(win.webContents.session, parsed.origin);
    }
    await win.loadURL(url, {
      extraHeaders: clearCache ? "Cache-Control: no-cache\r\nPragma: no-cache\r\n" : undefined,
    });
  } catch {
    // 외부 서버 미기동 등 로드 실패 시에도 창은 떠 있게 둔다(연결 실패 화면 표시).
    if (!win.isDestroyed() && !win.isVisible()) win.show();
  }
  return { ok: true, cacheCleared: Boolean(clearCache) };
});

// HiTESS 소개 영상 전용 창(녹화 방지·다운로드 차단·워터마크) — video-window.js
const videoWindowControl = registerVideoWindow({
  app, BrowserWindow, ipcMain, session, screen,
  getMainWindow: () => mainWindow,
  iconPath: path.join(__dirname, "icon.ico"),
});

// 이중관 PSA 3D 결과 뷰어(서버가 만든 PipeViewer3D HTML)를 별도 창으로. payload = { key, title, html }
const pipeViewerControl = registerPipeViewerWindow({
  BrowserWindow, ipcMain, session, screen,
  getMainWindow: () => mainWindow,
  iconPath: path.join(__dirname, "icon.ico"),
});

// 외부 앱 창 닫기 — WorkBench 로그아웃 때 Hi-TESS LogBook 창을 닫는 데 쓴다. payload = { windowKey }
ipcMain.handle("close-app-window", (event, payload = {}) => {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
    return { ok: false, error: "본체 창에서만 닫을 수 있습니다." };
  }
  const key = typeof payload?.windowKey === "string" ? payload.windowKey : "";
  const win = key ? appWindows.get(key) : null;
  if (!win || win.isDestroyed()) return { ok: true, closed: false };
  win.close();
  return { ok: true, closed: true };
});

// ── Hi-TESS LogBook 창 → 본체: 모델 보내기 ─────────────────────────────────────
// LogBook 창의 window.hitessBridge.sendModel(payload) → 여기서 발신 창·origin·payload 를 확인하고
// 본체 렌더러에 'logbook:model-picked' 를 보낸 뒤, 받을 페이지(GMU 권상·Truss)가 'logbook:model-picked-result' 로
// 돌려주는 결과를 15초까지 기다린다. requestId 당 결과는 정확히 한 번만 받는다.
const _pendingLogbookPicks = new Map(); // requestId -> { resolve, timer, arm }

ipcMain.handle("logbook:send-model", async (event, payload) => {
  const meta = appWindowMeta.get(event.sender.id);
  const senderWin = BrowserWindow.fromWebContents(event.sender);
  if (!meta || meta.bridge !== logbookBridge.LOGBOOK_BRIDGE
      || !senderWin || appWindows.get(meta.key) !== senderWin) {
    return { ok: false, message: "허용되지 않은 창입니다." };
  }
  const frame = event.senderFrame;
  if (!frame || frame.parent || !logbookBridge.isAllowedSenderOrigin(frame.url, meta.origin)) {
    return { ok: false, message: "허용되지 않은 주소에서 보낸 요청입니다." };
  }
  const checked = logbookBridge.validateSendModelPayload(payload);
  if (!checked.ok) return { ok: false, message: checked.message };
  // 받을 화면(GMU 권상 / Truss Structural Assessment)에 맞춘 '화면이 열려 있지 않음' 문구.
  const notOpenMessage = logbookBridge.notOpenMessage(checked.value.target);
  if (!mainWindow || mainWindow.isDestroyed()) {
    return { ok: false, message: notOpenMessage };
  }

  const requestId = crypto.randomUUID();
  const result = await new Promise((resolve) => {
    const entry = { resolve, timer: null };
    // 15초 안에 받을 페이지가 응답하지 않으면 화면이 없다고 본다. 페이지가 '받았다(pending)' 고
    // 먼저 알리면 큰 BDF 를 서버끼리 옮기는 시간만큼(최대 PENDING_TIMEOUT_MS) 더 기다린다.
    entry.arm = (ms, message) => {
      clearTimeout(entry.timer);
      entry.timer = setTimeout(() => {
        if (_pendingLogbookPicks.get(requestId) === entry) {
          _pendingLogbookPicks.delete(requestId);
          resolve({ ok: false, message });
        }
      }, ms);
    };
    _pendingLogbookPicks.set(requestId, entry);
    entry.arm(logbookBridge.RESULT_TIMEOUT_MS, notOpenMessage);
    try {
      mainWindow.webContents.send("logbook:model-picked", { requestId, ...checked.value });
    } catch {
      if (_pendingLogbookPicks.delete(requestId)) {
        clearTimeout(entry.timer);
        resolve({ ok: false, message: notOpenMessage });
      }
    }
  });

  if (result.ok && mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
  }
  return result;
});

// 본체 렌더러(GMU 권상·Truss 페이지)가 가져오기 결과를 돌려주는 채널.
ipcMain.on("logbook:model-picked-result", (event, msg) => {
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) return;
  const requestId = msg?.requestId;
  const entry = _pendingLogbookPicks.get(requestId);
  if (!entry) return;
  if (msg?.pending) {
    // 받을 탭이 정해져 가져오는 중 — 최종 결과를 더 기다린다(결과는 여전히 한 번만 돌려준다).
    entry.arm(logbookBridge.PENDING_TIMEOUT_MS, logbookBridge.PENDING_TIMEOUT_MESSAGE);
    return;
  }
  _pendingLogbookPicks.delete(requestId);
  clearTimeout(entry.timer);
  entry.resolve(logbookBridge.normalizeResult(msg));
});

// 개발자 런북에서 "탐색기 열기" 액션용. 파일이면 부모 폴더가 선택된 채 열림,
// 폴더면 해당 폴더가 열림. UNC/환경변수(%APPDATA% 등) 도 그대로 통과.
// 보안: 외부 URL 은 open-external 로 분리되어 있고, 여기서는 로컬 파일시스템만 허용.
ipcMain.handle("shell:openPath", async (_, rawPath) => {
  if (typeof rawPath !== "string" || !rawPath.trim()) {
    return { ok: false, error: "경로가 비어 있습니다." };
  }
  let resolved = rawPath.trim();
  // %ENV% 확장 (Windows)
  resolved = resolved.replace(/%([^%]+)%/g, (_, name) => process.env[name] || `%${name}%`);

  try {
    let stat = null;
    try { stat = fs.statSync(resolved); } catch {}

    // 파일이면 탐색기에서 해당 항목 선택, 폴더/UNC/존재 안 함은 openPath 시도
    if (stat && stat.isFile()) {
      shell.showItemInFolder(resolved);
      return { ok: true };
    }
    const errMsg = await shell.openPath(resolved);
    if (errMsg) return { ok: false, error: errMsg };
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message || String(e) };
  }
});

// 해석 결과 여러 파일을 고른 폴더 하나에 저장(Truss Structural Assessment '한 폴더에 모두 저장', 2026-12-03).
// payload = { items: [{ url, fileName }], headers: { Authorization }, dir? }
//   dir 이 없으면 폴더 선택 창을 띄운다. dir 은 이 실행 중에 사용자가 이 창에서 고른 폴더만 받는다
//   (실패한 것만 다시 받을 때 폴더를 또 묻지 않으려고 — 화면이 임의 경로를 넘기지 못하게).
// 같은 이름이 있으면 덮어쓰기 전에 한 번 묻는다. 진행은 'results:bundle-progress' 로 보낸다.
// 한 번에 하나만 — 두 곳(3단계 카드, 결과 파일 창)에서 동시에 같은 폴더로 받으면 같은 .part 에 겹쳐 쓴다.
const pickedBundleDirs = new Set();
let bundleSaving = false;
ipcMain.handle("results:saveBundle", async (event, payload) => {
  if (!mainWindow || event.sender !== mainWindow.webContents) {
    return { ok: false, error: "본창에서만 쓸 수 있습니다." };
  }
  if (bundleSaving) return { ok: false, error: "다른 저장이 아직 진행 중입니다. 끝난 뒤 다시 눌러 주세요." };
  bundleSaving = true;
  try {
    return await saveResultBundle(event, payload);
  } finally {
    bundleSaving = false;
  }
});

async function saveResultBundle(event, payload) {
  const checked = resultBundle.validateBundleItems(payload?.items);
  if (!checked.ok) return { ok: false, error: checked.error };
  const items = checked.items;

  let dir = typeof payload?.dir === "string" ? path.normalize(payload.dir) : null;
  if (dir && !pickedBundleDirs.has(dir)) return { ok: false, error: "저장 폴더를 다시 골라 주세요." };
  if (!dir) {
    const pick = await dialog.showOpenDialog(mainWindow, {
      title: "결과 파일을 저장할 폴더 선택",
      properties: ["openDirectory", "createDirectory"],
    });
    if (pick.canceled || pick.filePaths.length === 0) return { ok: false, canceled: true };
    dir = path.normalize(pick.filePaths[0]);
    pickedBundleDirs.add(dir);
  }
  if (!fs.existsSync(dir)) return { ok: false, error: `폴더가 없습니다: ${dir}` };

  const existing = resultBundle.existingNames(dir, items);
  if (existing.length > 0) {
    const answer = await dialog.showMessageBox(mainWindow, {
      type: "question",
      title: "같은 이름의 파일",
      message: `${items.length}개 중 ${existing.length}개가 이 폴더에 이미 있습니다. 덮어쓸까요?`,
      detail: existing.join("\n"),
      buttons: ["덮어쓰기", "취소"],
      defaultId: 1,
      cancelId: 1,
      noLink: true,
    });
    if (answer.response !== 0) return { ok: false, canceled: true, dir };
  }

  const sender = event.sender;
  const results = await resultBundle.saveBundle({
    dir,
    items,
    headers: resultBundle.pickAuthHeader(payload?.headers),
    // https 는 net.fetch(인증서 고정 검사), 옛 http 주소는 https 로 올려서 받는다
    fetchImpl: (url, init) => serverFetch(net, secureServerUrl(url), init),
    onProgress: (p) => { if (!sender.isDestroyed()) sender.send("results:bundle-progress", p); },
  });
  return { ok: results.every((r) => r.ok), dir, results };
}

ipcMain.handle("download-client", (event, url) => {
  return new Promise((resolve, reject) => {
    session.defaultSession.once("will-download", (_, item) => {
      item.on("updated", (_, state) => {
        if (state === "progressing" && mainWindow) {
          const received = item.getReceivedBytes();
          const total    = item.getTotalBytes();
          const progress = total > 0 ? Math.round((received / total) * 100) : -1;
          mainWindow.webContents.send("download-progress", { progress, received, total });
        }
      });
      item.once("done", (_, state) => {
        if (state === "completed") {
          const savePath = item.getSavePath();
          if (mainWindow) mainWindow.webContents.send("download-progress", { progress: 100, done: true, savePath });
          resolve({ success: true, savePath });
        } else {
          if (mainWindow) mainWindow.webContents.send("download-progress", { progress: -1, done: true, error: state });
          reject(new Error(`다운로드 실패: ${state}`));
        }
      });
    });
    mainWindow.webContents.downloadURL(url);
  });
});

// Download Center: ServerIP.txt 를 사용자 PC 의 C:\temp 에 바로 기록한다.
// 레거시/외부 프로그램이 시작 시 C:\temp\ServerIP.txt 를 읽어 서버 주소를 찾기 때문에,
// 사용자가 한 번의 클릭으로 최신 서버 주소를 적용할 수 있게 한다.
// 보안: 대상 폴더(C:\temp)와 파일명(ServerIP.txt)이 모두 고정이라 경로 탈출 여지가 없다.
ipcMain.handle("place-server-ip", async (_event, payload) => {
  try {
    const content = payload?.content;
    if (typeof content !== "string" || !content.trim()) {
      return { ok: false, error: "서버 주소 내용이 비어 있습니다." };
    }
    const tempDir = "C:\\temp";
    const targetPath = path.join(tempDir, "ServerIP.txt");
    fs.mkdirSync(tempDir, { recursive: true });
    fs.writeFileSync(targetPath, content, "utf-8");
    return { ok: true, path: targetPath };
  } catch (e) {
    return { ok: false, error: e?.message || String(e) };
  }
});

function getPreferencesPath() {
  return path.join(app.getPath("userData"), "preferences.json");
}

function readPreferences() {
  const preferencesPath = getPreferencesPath();
  try {
    if (!fs.existsSync(preferencesPath)) return {};
    const raw = fs.readFileSync(preferencesPath, "utf-8");
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch (e) {
    console.warn("[preferences] read failed:", e?.message || e);
    return {};
  }
}

function writePreferences(nextPreferences) {
  const preferencesPath = getPreferencesPath();
  const dir = path.dirname(preferencesPath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = `${preferencesPath}.tmp`;
  fs.writeFileSync(tmpPath, JSON.stringify(nextPreferences, null, 2), "utf-8");
  fs.renameSync(tmpPath, preferencesPath);
}

function normalizeFavorites(value) {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item) => typeof item === "string")
    .map((item) => item.trim())
    .filter(Boolean);
}

ipcMain.handle("preferences:get", () => {
  const preferences = readPreferences();
  return {
    ok: true,
    preferences,
    path: getPreferencesPath(),
  };
});

ipcMain.handle("preferences:set", (_event, payload) => {
  try {
    const current = readPreferences();
    const next = { ...current };

    if (payload && Object.prototype.hasOwnProperty.call(payload, "favorites")) {
      next.favorites = normalizeFavorites(payload.favorites);
      next.updatedAt = new Date().toISOString();
    }

    writePreferences(next);
    return {
      ok: true,
      preferences: next,
      path: getPreferencesPath(),
    };
  } catch (e) {
    return {
      ok: false,
      error: e?.message || String(e),
      path: getPreferencesPath(),
    };
  }
});

ipcMain.handle("start-self-update", (event, payload) => {
  return new Promise((resolve, reject) => {
    // 호환성: 구버전은 url 문자열 하나만 넘김. 신버전은 { url, headers } 객체.
    const url = typeof payload === "string" ? payload : payload?.url;
    const headers = (typeof payload === "object" && payload?.headers) || {};
    if (!url) { reject(new Error("update URL이 비어있습니다.")); return; }

    // 항상 temp 폴더에 저장 — 쓰기 권한 문제 없음
    let tmpPath = path.join(os.tmpdir(), "HiTESS-WorkBench-update.exe");

    // net.request(Chromium) — 145 HTTPS 자체 인증서는 인증서 고정 검사(server-pins.js)를 거쳐야 받아진다.
    // Node https.get 은 그 검사를 거치지 않아 자체 인증서를 거부한다(그러면 다음 버전 자동 업데이트가 막힌다).
    const request = net.request({ url, method: "GET", redirect: "follow", useSessionCookies: false });
    for (const [k, v] of Object.entries(headers || {})) {
      try { request.setHeader(k, String(v)); } catch {}
    }
    // 120초 동안 받는 것이 없으면 끊는다(예전 Node request.setTimeout 과 같은 뜻).
    let idleTimer = null;
    const touch = () => {
      clearTimeout(idleTimer);
      idleTimer = setTimeout(() => {
        try { request.abort(); } catch {}
        try { fs.unlinkSync(tmpPath); } catch {}
        reject(new Error("다운로드 타임아웃 (120초)"));
      }, 120000);
    };
    const firstHeader = (v) => (Array.isArray(v) ? v[0] : v) || "";
    touch();
    request.on("response", (response) => {
      if (response.statusCode !== 200) {
        clearTimeout(idleTimer);
        reject(new Error(`서버 오류: HTTP ${response.statusCode}`));
        return;
      }

      // 서버가 보내는 실제 파일명 사용 (예: HiTESS-WorkBench-v0.0.15.exe)
      const disposition = firstHeader(response.headers["content-disposition"]);
      const nameMatch = disposition.match(/filename="?([^";\r\n]+)"?/i);
      if (nameMatch) tmpPath = path.join(os.tmpdir(), nameMatch[1].trim());

      try { if (fs.existsSync(tmpPath)) fs.unlinkSync(tmpPath); } catch {}

      const total = parseInt(firstHeader(response.headers["content-length"]) || "0", 10);
      let received = 0;
      const fileStream = fs.createWriteStream(tmpPath);

      response.on("data", (chunk) => {
        touch();
        received += chunk.length;
        fileStream.write(chunk);
        const progress = total > 0 ? Math.round((received / total) * 100) : -1;
        if (mainWindow)
          mainWindow.webContents.send("download-progress", { progress, received, total, done: false });
      });

      response.on("end", () => {
        clearTimeout(idleTimer);
        fileStream.end();
        fileStream.on("finish", () => {
          // 파일이 실제로 존재하는지 확인
          if (!fs.existsSync(tmpPath)) {
            reject(new Error(`다운로드 파일을 찾을 수 없습니다: ${tmpPath}`));
            return;
          }

          if (mainWindow)
            mainWindow.webContents.send("download-progress", { progress: 100, done: true });

          if (!app.isPackaged) {
            resolve({ success: true, devMode: true });
            return;
          }

          const { spawn } = require("child_process");
          // portable EXE는 실행 시 temp에 압축 해제 후 동작하므로
          // process.execPath는 temp 경로를 가리킴.
          // electron-builder가 설정한 PORTABLE_EXECUTABLE_FILE이 실제 원본 EXE 경로.
          const currentExe = process.env.PORTABLE_EXECUTABLE_FILE || process.execPath;
          const vbsPath = path.join(os.tmpdir(), "hitess_update_helper.vbs");
          const vbs = buildUpdateHelperVbs();
          fs.writeFileSync(vbsPath, vbs, "utf8");

          const child = spawn("wscript.exe", [vbsPath, currentExe, tmpPath], {
            detached: true,
            stdio: "ignore",
            windowsHide: true,
          });
          child.unref();

          resolve({ success: true });
          setTimeout(() => app.quit(), 500);
        });
        fileStream.on("error", (err) => {
          try { fs.unlinkSync(tmpPath); } catch {}
          reject(err);
        });
      });

      response.on("error", (err) => {
        clearTimeout(idleTimer);
        fileStream.destroy();
        try { fs.unlinkSync(tmpPath); } catch {}
        reject(err instanceof Error ? err : new Error(String(err)));
      });
    });

    request.on("error", (err) => {
      clearTimeout(idleTimer);
      try { fs.unlinkSync(tmpPath); } catch {}
      reject(err);
    });
    request.end();
  });
});

// 지정 폴더의 CSV 파일 목록 반환
ipcMain.handle("list-dir-csvs", (_, dirPath) => {
  try {
    const resolvedPath = path.resolve(dirPath);
    const stat = fs.statSync(resolvedPath);
    if (!stat.isDirectory()) return [];
    return fs.readdirSync(resolvedPath)
      .filter(f => f.toLowerCase().endsWith('.csv'))
      .map(f => ({ name: f, filePath: path.join(resolvedPath, f) }));
  } catch {
    return [];
  }
});

// 지정 경로의 파일 내용을 ArrayBuffer로 반환 (CSV 파일만 허용)
ipcMain.handle("read-file-buffer", (_, filePath) => {
  try {
    const resolvedPath = path.resolve(filePath);
    if (!resolvedPath.toLowerCase().endsWith('.csv')) return null;
    const buf = fs.readFileSync(resolvedPath);
    return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  } catch {
    return null;
  }
});

// ============================================================
// Viewer 라이프사이클 (다운로드 → 압축 해제 → 풀스크린 보조 창 오픈)
// ============================================================

function getViewersRoot() {
  return path.join(app.getPath("userData"), "viewers");
}

function getViewerDir(viewerId) {
  // viewerId 는 a-z0-9-_ 만 허용 — 디렉터리 탈출 방지
  const safe = String(viewerId).replace(/[^a-z0-9_-]/gi, "");
  return path.join(getViewersRoot(), safe);
}

// 폴더(재귀)에서 .json 파일을 모두 읽어 [{name, content}] 형태로 반환
async function readJsonFolderRecursive(folderPath) {
  const files = [];
  const stack = [folderPath];
  while (stack.length > 0) {
    const dir = stack.pop();
    let entries;
    try {
      entries = await fs.promises.readdir(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    const readPromises = [];
    for (const entry of entries) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        stack.push(full);
      } else if (entry.name.toLowerCase().endsWith(".json")) {
        readPromises.push(
          fs.promises.readFile(full, "utf-8")
            .then(content => files.push({ name: entry.name, content }))
            .catch(() => { /* 개별 파일 오류는 스킵 */ })
        );
      }
    }
    await Promise.all(readPromises);
  }
  return { folderPath, files };
}

// Electron net 모듈 기반 다운로드 (Chromium 네트워크 스택 — 시스템 프록시 자동 적용,
// FastAPI/uvicorn keep-alive/응답 종료 비표준에도 관대함)
function downloadToFile(url, destPath, viewerId, totalRangeStart = 0, totalRangePct = 90, headers = {}) {
  return new Promise((resolve, reject) => {
    const stream = fs.createWriteStream(destPath);
    let settled = false;
    const settle = (fn, arg) => { if (!settled) { settled = true; fn(arg); } };

    const request = net.request({ url, method: "GET", redirect: "follow", useSessionCookies: false });
    for (const [k, v] of Object.entries(headers || {})) {
      try { request.setHeader(k, String(v)); } catch {}
    }

    request.on("response", (response) => {
      if (response.statusCode !== 200) {
        stream.destroy();
        try { fs.unlinkSync(destPath); } catch {}
        settle(reject, new Error(`HTTP ${response.statusCode}`));
        return;
      }
      const total = parseInt(response.headers["content-length"] || "0", 10);
      let received = 0;

      response.on("data", (chunk) => {
        received += chunk.length;
        stream.write(chunk);
        if (mainWindow && total > 0) {
          const dlPct = (received / total) * totalRangePct;
          mainWindow.webContents.send("viewer:install-progress", {
            viewerId,
            phase: "downloading",
            progress: Math.round(totalRangeStart + dlPct),
            received,
            total,
          });
        }
      });
      response.on("end", () => {
        stream.end();
        stream.on("finish", () => settle(resolve));
        stream.on("error", (e) => settle(reject, e));
      });
      response.on("error", (e) => {
        stream.destroy();
        settle(reject, e instanceof Error ? e : new Error(String(e)));
      });
      response.on("aborted", () => {
        stream.destroy();
        settle(reject, new Error("response aborted"));
      });
    });
    request.on("error", (e) => {
      stream.destroy();
      settle(reject, e instanceof Error ? e : new Error(String(e)));
    });
    request.on("abort", () => {
      stream.destroy();
      settle(reject, new Error("request aborted"));
    });
    request.end();

    // 120초 타임아웃
    setTimeout(() => {
      if (!settled) {
        try { request.abort(); } catch {}
      }
    }, 120000);
  });
}

function sha256OfFile(filePath) {
  return new Promise((resolve, reject) => {
    const h = crypto.createHash("sha256");
    const s = fs.createReadStream(filePath);
    s.on("data", (chunk) => h.update(chunk));
    s.on("end", () => resolve(h.digest("hex")));
    s.on("error", reject);
  });
}

// Windows 내장 PowerShell Expand-Archive 로 zip 풀기 (외부 의존성 0).
// Windows 의 tar.exe(bsdtar) 는 'C:' 를 원격 호스트로 오인하는 이슈가 있어 PowerShell 사용.
function extractZipWithTar(zipPath, destDir) {
  return new Promise((resolve, reject) => {
    // PowerShell single-quoted 문자열 escape: ' → ''
    const esc = (s) => String(s).replace(/'/g, "''");
    const cmd = `Expand-Archive -LiteralPath '${esc(zipPath)}' -DestinationPath '${esc(destDir)}' -Force`;
    const proc = spawn(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", cmd],
      { windowsHide: true }
    );
    let stderr = "";
    proc.stderr.on("data", (d) => { stderr += d.toString(); });
    proc.on("close", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`Expand-Archive 종료 코드 ${code}: ${stderr.trim()}`));
    });
    proc.on("error", reject);
  });
}

// 1) 설치 여부 + manifest 반환
ipcMain.handle("viewer:check-installed", (_e, viewerId) => {
  try {
    const dir = getViewerDir(viewerId);
    const manifestPath = path.join(dir, "manifest.json");
    const indexPath    = path.join(dir, "index.html");
    if (!fs.existsSync(manifestPath) || !fs.existsSync(indexPath)) {
      return { installed: false, dir };
    }
    const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
    return { installed: true, manifest, dir };
  } catch (e) {
    return { installed: false, error: e.message };
  }
});

// 2) 다운로드 + 해시 검증 + 압축 해제
ipcMain.handle("viewer:install", async (_e, payload) => {
  const { viewerId, downloadUrl, uncPath, expectedSha256 } = payload || {};
  if (!viewerId || (!downloadUrl && !uncPath)) {
    return { ok: false, error: "viewerId/downloadUrl/uncPath 누락" };
  }
  const tmpZip = path.join(app.getPath("temp"), `${viewerId}-${Date.now()}.zip`);
  const targetDir = getViewerDir(viewerId);

  try {
    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId, phase: "starting", progress: 0,
      });
    }

    // 우선순위: UNC 직접 복사 (회사 DRM/프록시가 HTTP 응답을 변조하는 환경 우회)
    //          → 실패 시 HTTP fallback
    let usedSource = null;
    let lastErr = null;

    if (uncPath) {
      try {
        if (mainWindow) {
          mainWindow.webContents.send("viewer:install-progress", {
            viewerId, phase: "downloading", progress: 10,
          });
        }
        // fs.copyFile 은 Windows UNC 경로를 그대로 받아들임.
        // 큰 파일도 OS 의 CopyFile2 syscall 로 효율적으로 복사.
        await fs.promises.copyFile(uncPath, tmpZip);
        usedSource = "unc";
        if (mainWindow) {
          mainWindow.webContents.send("viewer:install-progress", {
            viewerId, phase: "downloading", progress: 90,
          });
        }
      } catch (e) {
        lastErr = e;
        console.warn(`[viewer:install] UNC copy 실패, HTTP 로 폴백: ${e.message}`);
      }
    }

    if (usedSource === null && downloadUrl) {
      try {
        await downloadToFile(downloadUrl, tmpZip, viewerId, 0, 90);
        usedSource = "http";
      } catch (e) {
        lastErr = e;
      }
    }

    if (usedSource === null) {
      throw new Error(`다운로드 실패 (UNC/HTTP 모두): ${lastErr?.message || "원인 불명"}`);
    }

    // 해시 검증
    if (expectedSha256) {
      const actual = await sha256OfFile(tmpZip);
      if (actual.toLowerCase() !== String(expectedSha256).toLowerCase()) {
        try { fs.unlinkSync(tmpZip); } catch {}
        throw new Error(
          `SHA256 불일치 — expected ${expectedSha256}, got ${actual} (source: ${usedSource}). ` +
          `회사 DRM/프록시가 ${usedSource === "unc" ? "UNC 복사" : "HTTP 다운로드"} 도중 zip 을 변조한 것으로 추정됩니다.`
        );
      }
    }
    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId, phase: "extracting", progress: 95,
      });
    }

    // 기존 폴더 정리 후 재생성
    if (fs.existsSync(targetDir)) {
      fs.rmSync(targetDir, { recursive: true, force: true });
    }
    fs.mkdirSync(targetDir, { recursive: true });

    // 압축 해제
    await extractZipWithTar(tmpZip, targetDir);

    // 임시 zip 정리
    try { fs.unlinkSync(tmpZip); } catch {}

    // manifest.json / index.html 검증
    const manifestPath = path.join(targetDir, "manifest.json");
    const indexPath    = path.join(targetDir, "index.html");
    if (!fs.existsSync(manifestPath) || !fs.existsSync(indexPath)) {
      throw new Error("압축 해제 후 manifest.json 또는 index.html 발견 안 됨");
    }
    const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));

    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId, phase: "completed", progress: 100,
      });
    }
    return { ok: true, dir: targetDir, manifest };
  } catch (e) {
    try { if (fs.existsSync(tmpZip)) fs.unlinkSync(tmpZip); } catch {}
    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId, phase: "failed", progress: -1, error: e.message,
      });
    }
    return { ok: false, error: e.message };
  }
});

// 2.5) 결과 폴더 경로가 사용자 PC 에서 직접 fs.readdir 가능한지 검사
//      (dev: 같은 PC 면 true, production: 백엔드가 다른 머신이면 false)
ipcMain.handle("viewer:checkPathAccess", async (_e, payload) => {
  const { path: p } = payload || {};
  if (!p || typeof p !== "string") return { accessible: false };
  try {
    const stat = fs.statSync(p);
    return { accessible: stat.isDirectory() };
  } catch {
    return { accessible: false };
  }
});

// 2.6) 백엔드 result-zip 을 다운로드하여 사용자 PC 로컬 temp 에 압축 해제.
//      Studio 의 initialFolder 로 사용할 로컬 경로를 반환.
ipcMain.handle("viewer:fetchResultDir", async (_e, payload) => {
  const { downloadUrl, jobId, headers } = payload || {};
  if (!downloadUrl || !jobId) {
    return { ok: false, error: "downloadUrl/jobId 누락" };
  }

  const tmpZip   = path.join(app.getPath("temp"), `result-${jobId}-${Date.now()}.zip`);
  const targetDir = path.join(app.getPath("userData"), "results", String(jobId));

  try {
    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId: "result", phase: "starting", progress: 0,
      });
    }

    await downloadToFile(downloadUrl, tmpZip, "result", 0, 90, headers || {});

    if (fs.existsSync(targetDir)) {
      fs.rmSync(targetDir, { recursive: true, force: true });
    }
    fs.mkdirSync(targetDir, { recursive: true });

    await extractZipWithTar(tmpZip, targetDir);
    try { fs.unlinkSync(tmpZip); } catch {}

    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId: "result", phase: "completed", progress: 100,
      });
    }
    return { ok: true, dir: targetDir };
  } catch (e) {
    try { if (fs.existsSync(tmpZip)) fs.unlinkSync(tmpZip); } catch {}
    if (mainWindow) {
      mainWindow.webContents.send("viewer:install-progress", {
        viewerId: "result", phase: "failed", progress: -1, error: e.message,
      });
    }
    return { ok: false, error: e.message };
  }
});

// 2.7) 사용자 PC 로컬 파일을 읽어 Uint8Array 로 반환 (apply-edit 업로드용).
//      보안: app.getPath("userData")/"temp" 하위 파일만 허용.
ipcMain.handle("viewer:readLocalFile", async (_e, payload) => {
  const { filePath } = payload || {};
  if (!filePath || typeof filePath !== "string") {
    return { ok: false, error: "filePath 누락" };
  }
  const userData = path.normalize(app.getPath("userData"));
  const tempDir  = path.normalize(app.getPath("temp"));
  const norm     = path.normalize(filePath);
  if (!norm.startsWith(userData) && !norm.startsWith(tempDir)) {
    return { ok: false, error: "허용되지 않은 경로" };
  }
  try {
    const buf = await fs.promises.readFile(norm);
    return { ok: true, data: new Uint8Array(buf), size: buf.byteLength };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// 3) 풀스크린 보조 BrowserWindow 로 viewer 오픈
ipcMain.handle("viewer:open", (_e, payload) => openViewerSession(payload));

// viewer:open 본체. extra = 세션에 더 실을 값(예: 권상 실적 보기의 reference) — 렌더러 payload 로는 못 넣는다.
async function openViewerSession(payload, extra = {}) {
  const {
    viewerId, initialFolder, parentAnalysisId, serverUrl, outputDir, sidePassageBdfName, sourceKey,
    windowTitle: requestedTitle,
  } = payload || {};
  if (!viewerId) return { ok: false, error: "viewerId 누락" };

  const dir = getViewerDir(viewerId);
  const indexPath = path.join(dir, "index.html");
  if (!fs.existsSync(indexPath)) {
    return { ok: false, error: `viewer 미설치: ${viewerId}` };
  }

  // 이 Studio 의 컨텍스트. 다른 Studio 의 세션과 완전히 분리된다.
  const parsedParentId = Number(parentAnalysisId);
  // 창을 구분하는 키. model-studio 는 모델(sourceKey)마다 창을 따로 두고, 나머지는 viewerId 당 1개.
  const sessionKey = sessionKeyOf(viewerId, sourceKey);
  const session = {
    viewerId,
    sessionKey,
    win: null,
    // viewer:getInitialFolder 가 사용
    initialFolder: initialFolder ? path.resolve(initialFolder) : null,
    // viewer:runUnitStructural 가 사용 — null 이면 그 IPC 가 거부 응답
    parentAnalysisId: Number.isFinite(parsedParentId) && parsedParentId > 0 ? parsedParentId : null,
    serverUrl: typeof serverUrl === "string" && serverUrl.trim()
      ? serverUrl.trim().replace(/\/$/, "")
      : null,
    // MooringFittingStudio 구조해석용 서버측 out 폴더(원본 BDF 위치). 없으면 null → 해당 IPC 거부.
    // SidePassageStudio Check Plate export 도 같은 서버 폴더(원본 BDF 보유)를 기준으로 동작한다.
    outputDir: typeof outputDir === "string" && outputDir.trim() ? outputDir.trim() : null,
    // SidePassage 원본 BDF 파일명(폴더 내 원본 식별용). 없으면 백엔드가 파생본 제외 후 추정.
    sidePassageBdfName: typeof sidePassageBdfName === "string" && sidePassageBdfName.trim()
      ? sidePassageBdfName.trim()
      : null,
    // 이 창이 보고 있는 '원본 모델' 식별자(서버측 산출 폴더 또는 BDF 경로).
    // viewer:notifySourceUpdated 가 이 값과 비교해 모델이 갈아엎혔는지 판정한다.
    sourceKey: typeof sourceKey === "string" && sourceKey.trim() ? sourceKey.trim() : null,
    // 권상 실적 보기 창이면 { fileId, name, title, hullNos, files, result } — viewer:getReferenceContext 가 돌려준다.
    // 이 창은 parentAnalysisId 가 없어 해석·업로드 IPC 가 모두 거부된다(읽기 전용).
    reference: extra.reference || null,
  };

  // 어느 모델을 보고 있는지 창 제목으로 식별 가능하게 한다 — Studio 를 여러 개 띄웠을 때
  // "지금 이 창이 어떤 모델인가" 를 사용자가 판단할 유일한 단서다.
  // 호출측이 제목을 주면(Model Builder: '작업 N · 구조 CSV 이름 — …') 그대로 쓴다 — 작업표시줄에서
  // 앞부분만 보이므로 사용자가 넣은 CSV 이름이 먼저 와야 창을 구분할 수 있다. 없으면 산출 폴더명.
  const modelLabel = session.initialFolder ? path.basename(session.initialFolder) : null;
  const customTitle = typeof requestedTitle === "string" ? requestedTitle.trim().slice(0, 200) : "";
  const windowTitle = customTitle
    || (modelLabel ? `HiTess Studio — ${viewerId} — ${modelLabel}` : `HiTess Studio — ${viewerId}`);
  session.windowTitle = windowTitle;

  // 같은 Studio(모델별 창이면 같은 모델)가 이미 떠 있으면 그 창을 재사용(컨텍스트만 갱신 후 reload).
  const existingWin = windowOfSession(viewerSessions.get(sessionKey));
  if (existingWin) {
    session.win = existingWin;
    viewerSessions.register(session, existingWin.webContents.id);
    existingWin.setTitle(windowTitle);
    if (existingWin.isMinimized()) existingWin.restore();
    if (!existingWin.isFullScreen()) existingWin.maximize();
    existingWin.focus();
    // initialFolder 등 갱신을 위해 reload (같은 Studio 이므로 URL 은 동일)
    existingWin.webContents.reload();
    return { ok: true, reused: true };
  }

  const win = new BrowserWindow({
    // parent 미설정: Windows에서 child window가 parent를 비활성화하는 OS 동작 방지.
    // 독립 창으로 두어 WorkBench와 상호 작용 가능.
    show: false,                     // ready-to-show 까지 숨김 (깜빡임 방지)
    frame: true,                     // OS 표준 타이틀바 (최소화/최대화/닫기 버튼 살림)
    backgroundColor: "#0d0d1a",
    autoHideMenuBar: true,
    title: windowTitle,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      // Studio 자체가 FHD 논리 작업면을 기준으로 해상도를 보정한다. Electron 확대가
      // 추가로 겹치면 정보 패널 좌표와 3D 캔버스 밀도가 달라지므로 항상 100%로 시작한다.
      zoomFactor: 1.0,
    },
  });

  session.win = win;
  // webContents.id 는 loadFile/reload 를 거쳐도 유지되므로 여기서 한 번만 등록하면 된다.
  viewerSessions.register(session, win.webContents.id);

  win.loadFile(indexPath);

  win.webContents.on("did-finish-load", () => {
    win.webContents.setZoomFactor(1.0);
  });

  // 창 제목이 렌더러의 <title> 로 덮이지 않게 고정 — 어느 모델인지 항상 보이게 한다.
  // 제목은 세션에서 읽는다(같은 창을 다른 모델로 재사용해 reload 했을 때 옛 제목으로
  // 되돌아가지 않도록).
  win.on("page-title-updated", (e) => {
    e.preventDefault();
    win.setTitle(viewerSessions.get(sessionKey)?.windowTitle || windowTitle);
  });

  win.once("ready-to-show", () => {
    // 최대화해서 연다(사용자 요청 2026-10-01). 아래 우측 절반·계단식 배치는 '이전 크기로'
    // 복원했을 때의 크기로 남겨 둔다 — WorkBench 와 나란히 보고 싶으면 최대화를 풀면 된다.
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = display.workArea;
    const halfW = Math.floor(wa.width / 2);
    const minUsableW = Math.min(960, wa.width);
    const width = Math.max(halfW, minUsableW);
    const baseX = Math.min(wa.x + wa.width - width, wa.x + halfW);

    // 이 창을 제외한 살아 있는 Studio 수만큼 계단식 오프셋(화면 밖으로 나가지 않게 상한).
    const others = liveViewerSessions().filter((s) => s.win !== win).length;
    const step = 36;
    const maxShift = Math.max(0, Math.min(halfW - 120, wa.height - 200));
    const shift = Math.min(others * step, maxShift);
    const height = Math.max(400, wa.height - shift);

    const x = Math.max(wa.x, baseX - shift);
    win.setBounds({ x, y: wa.y + shift, width, height });
    win.maximize();
    win.show();
    win.focus();
  });

  // 키보드 단축키:
  //   F11        → 풀스크린 토글
  //   Esc        → 풀스크린 해제 (창모드일 땐 무시)
  //   Ctrl+W     → 창 닫기
  //   Ctrl+Shift+I (개발 모드) → DevTools 토글
  win.webContents.on("before-input-event", (event, input) => {
    if (input.type !== "keyDown") return;
    const key = input.key;

    if (key === "F11") {
      win.setFullScreen(!win.isFullScreen());
      event.preventDefault();
    } else if (key === "Escape" && win.isFullScreen()) {
      win.setFullScreen(false);
      event.preventDefault();
    } else if (input.control && (key === "w" || key === "W")) {
      win.close();
      event.preventDefault();
    }
  });

  // 창이 닫히면 세션·역맵을 반드시 함께 정리한다. 남겨두면 webContents.id 가 재사용될 때
  // 죽은 Studio 의 컨텍스트로 IPC 가 해소될 수 있다.
  const closedWebContentsId = win.webContents.id;
  win.on("closed", () => viewerSessions.remove(sessionKey, closedWebContentsId, win));

  // 개발 모드에서는 viewer 창 디버깅 도구 자동 오픈
  if (!app.isPackaged) {
    win.webContents.once("did-finish-load", () => {
      try { win.webContents.openDevTools({ mode: "detach" }); } catch {}
    });
  }
  return { ok: true };
}

// ── Studio 원본 모델 갱신 알림 ────────────────────────────────────────────
// WorkBench 가 모델을 다시 만들면, 그 모델을 입력으로 이미 열려 있는 Studio 는 옛 모델을
// 든 채 남는다. Studio 를 여러 개 띄울 수 있게 되면서 실제로 발생 가능해진 유일한 실질
// 위험이라, 해당 Studio 창 위에 호스트가 직접 경고 배너를 그린다.
//
// 왜 Studio 앱 내부 컴포넌트가 아니라 호스트가 그리는가:
//   1) 이미 설치된 구 버전 Studio zip 에도 즉시 적용된다. Studio 쪽 리스너 방식은
//      재배포 + 사용자 업데이트 이후에만 동작해, 정작 위험한 구버전 사용자를 못 지킨다.
//   2) "WorkBench 가 모델을 다시 만들었다" 는 사실은 호스트만 아는 정보다.
function injectSourceUpdatedNotice(win, message) {
  const code = `(() => {
    const MSG = ${JSON.stringify(message)};
    const ID = '__hitess_source_updated_notice__';
    const render = () => {
      if (!document.body) return false;
      let el = document.getElementById(ID);
      if (!el) {
        el = document.createElement('div');
        el.id = ID;
        el.style.cssText = [
          'position:fixed', 'top:0', 'left:0', 'right:0', 'z-index:2147483647',
          'display:flex', 'align-items:center', 'gap:12px',
          'padding:10px 14px', 'box-sizing:border-box',
          'background:#b45309', 'color:#fff',
          'font:600 13px/1.45 system-ui,Segoe UI,sans-serif',
          'box-shadow:0 2px 10px rgba(0,0,0,.35)',
        ].join(';');
        document.body.appendChild(el);
      }
      el.textContent = '';
      const icon = document.createElement('span');
      icon.textContent = '\\u26A0';
      icon.style.cssText = 'flex:none;font-size:15px';
      const text = document.createElement('span');
      text.style.cssText = 'flex:1';
      text.textContent = MSG;
      const btn = document.createElement('button');
      btn.textContent = '닫기';
      btn.style.cssText = 'flex:none;padding:4px 10px;border:1px solid rgba(255,255,255,.65);'
        + 'border-radius:6px;background:transparent;color:#fff;font:inherit;cursor:pointer';
      btn.addEventListener('click', () => el.remove());
      el.appendChild(icon);
      el.appendChild(text);
      el.appendChild(btn);
      return true;
    };
    if (!render()) document.addEventListener('DOMContentLoaded', render, { once: true });
    return true;
  })()`;
  return win.webContents.executeJavaScript(code, true).catch(() => false);
}

// WorkBench 본체가 "이 App 의 원본 모델을 새로 만들었다" 고 알린다.
// 해당 Studio 가 열려 있고 그 창이 다른 모델(sourceKey 불일치)을 보고 있을 때만 배너를 띄운다.
// 모델별 창을 쓰는 Studio(model-studio)는 previousSourceKey(그 작업이 직전에 보던 모델)로 창을 찾는다 —
// 다른 작업 탭의 Studio 는 애초에 다른 모델이라 sourceKey 비교로는 거를 수 없기 때문이다.
ipcMain.handle("viewer:notifySourceUpdated", async (_e, payload) => {
  const { viewerId, sourceKey, previousSourceKey, message } = payload || {};
  if (!viewerId) return { ok: false, error: "viewerId 누락" };

  const isPerModel = MULTI_INSTANCE_VIEWERS.has(viewerId);
  if (isPerModel && !previousSourceKey) {
    // 모델별 창인데 직전 모델을 모른다 — 어느 창인지 특정할 수 없으니 경보하지 않는다.
    return { ok: true, notified: false, reason: "unknown-source" };
  }
  const session = viewerSessions.get(isPerModel ? sessionKeyOf(viewerId, previousSourceKey) : viewerId);
  const win = windowOfSession(session);
  if (!win) return { ok: true, notified: false, reason: "not-open" };
  // 판정은 viewer-sessions.isSourceStale (단위 테스트 대상) 에 위임한다.
  // 식별자를 모르면 경보하지 않는다 — 거짓 경보가 반복되면 사용자가 배너를 무시하게 된다.
  if (!isSourceStale(session, sourceKey)) {
    return {
      ok: true,
      notified: false,
      reason: session.sourceKey && sourceKey ? "same-model" : "unknown-source",
    };
  }

  session.sourceUpdated = true;
  await injectSourceUpdatedNotice(
    win,
    message
      || "WorkBench 에서 원본 모델이 다시 만들어졌습니다. 이 창은 이전 모델을 보고 있습니다 — WorkBench 에서 Studio 를 다시 여세요.",
  );
  return { ok: true, notified: true };
});

// viewerId 지정 시 그 Studio 만 닫는다. 미지정이면 호출한 창이 Studio 면 자기 자신을,
// WorkBench 본체가 호출했으면(레거시 계약) 열려 있는 Studio 를 모두 닫는다.
// 모델별 창을 쓰는 Studio 는 sourceKey 를 함께 주면 그 모델의 창만, 안 주면 그 Studio 의 창을 모두 닫는다.
ipcMain.handle("viewer:close", (event, payload) => {
  const viewerId = typeof payload === "string" ? payload : payload?.viewerId;
  const sourceKey = typeof payload === "object" ? payload?.sourceKey : null;

  if (viewerId) {
    const targets = sourceKey
      ? [viewerSessions.get(sessionKeyOf(viewerId, sourceKey))].filter(Boolean)
      : viewerSessions.liveOfViewer(viewerId);
    const closed = [];
    for (const session of targets) {
      const win = windowOfSession(session);
      if (!win) continue;
      win.close();
      closed.push(viewerId);
    }
    return { ok: true, closed };
  }

  const own = sessionFromEvent(event);
  if (own) {
    const win = windowOfSession(own);
    if (win) win.close();
    return { ok: true, closed: [own.viewerId] };
  }

  const closed = [];
  for (const session of liveViewerSessions()) {
    closed.push(session.viewerId);
    session.win.close();
  }
  return { ok: true, closed };
});

// ── viewer 측 host adapter (window.workbenchAPI) ─────────────

ipcMain.handle("viewer:pickFolder", async (event) => {
  const target = windowOfSession(sessionFromEvent(event)) || mainWindow;
  const r = await dialog.showOpenDialog(target, { properties: ["openDirectory"] });
  if (r.canceled || r.filePaths.length === 0) return null;
  return await readJsonFolderRecursive(r.filePaths[0]);
});

ipcMain.handle("viewer:getInitialFolder", async (event) => {
  // 호출한 Studio 자신의 initialFolder 만 돌려준다(다른 Studio 의 폴더가 섞이지 않게).
  const session = sessionFromEvent(event);
  const folder = session?.initialFolder;
  if (!folder) return null;
  if (!fs.existsSync(folder)) return null;
  return await readJsonFolderRecursive(folder);
});

// Studio 사용자 설정 파일(2026-11-18, MU 평가 모드 유지) — <userData>/viewer-settings/<viewerId>.json.
// viewerId 는 호출한 Studio 창의 세션에서 정한다(창이 다른 Studio 의 설정을 읽거나 쓰지 못하게).
ipcMain.handle("viewer:getStudioSettings", (event) => {
  const session = sessionFromEvent(event);
  if (!session?.viewerId) return { ok: false, error: "Studio 창이 아닙니다." };
  const file = studioSettings.settingsPath(app.getPath("userData"), session.viewerId);
  return { ok: true, settings: studioSettings.readSettings(file) };
});

ipcMain.handle("viewer:setStudioSettings", (event, patch) => {
  const session = sessionFromEvent(event);
  if (!session?.viewerId) return { ok: false, error: "Studio 창이 아닙니다." };
  try {
    const file = studioSettings.settingsPath(app.getPath("userData"), session.viewerId);
    return studioSettings.writeSettings(file, patch);
  } catch (e) {
    return { ok: false, error: e?.message ?? String(e) };
  }
});

// ── Studio "최종 모델 출력" → workbench 자동 처리 ────────────────────
// Studio 가 _edit.json 을 folderPath 에 쓴 직후 호출.
// main 이 mainWindow 렌더러로 작업을 디스패치 (POST /apply-edit + 폴링 + Edit 탭 활성화),
// 결과를 받아 Studio 에 { ok, error } 로 반환. 성공 시 viewer 창 자동 종료.
const _pendingFinalizeReqs = new Map();   // requestId → resolve

// Keep this in sync with frontend/src/config.js DEFAULT_API_BASE_URL.
// The viewer IPC bridge runs in Electron main process and cannot import the
// frontend module, so it needs the same fallback here for users who have not
// saved a custom server_url in localStorage.
const DEFAULT_BACKEND_BASE_URL = secureServerUrl("http://10.14.42.145:9091"); // = https://10.14.42.145:9091 (같은 포트 HTTPS)

// session 을 넘기면 그 Studio 가 오픈될 때 전달받은 serverUrl 을 fallback 으로 쓴다.
// (Studio 마다 다른 백엔드를 볼 수 있으므로 전역 하나로 두지 않는다.)
async function getWorkbenchRuntimeConfig(session = null) {
  const sessionServerUrl = session?.serverUrl || null;
  const defaultServerUrl = secureServerUrl(sessionServerUrl || DEFAULT_BACKEND_BASE_URL);
  const fallback = { serverUrl: defaultServerUrl, token: "", employeeId: "" };
  if (!mainWindow || mainWindow.isDestroyed()) return fallback;

  try {
    const raw = await mainWindow.webContents.executeJavaScript(`
      (() => {
        let employeeId = '';
        try {
          const u = JSON.parse(localStorage.getItem('user') || '{}');
          employeeId = u.employee_id || u.employeeId || '';
        } catch {}
        return JSON.stringify({
          serverUrl: localStorage.getItem('server_url') || '',
          token: localStorage.getItem('session_token') || '',
          employeeId
        });
      })()
    `, true);
    const cfg = JSON.parse(raw || "{}");
    return {
      // 화면이 저장한 server_url 은 그대로 쓴다(시작 때 화면이 이미 HTTPS 로 바꿨고, 사용자가 직접 넣은 평문 주소는 비상 되돌리기라 존중).
      serverUrl: cfg.serverUrl
        ? String(cfg.serverUrl).replace(/\/$/, "")
        : secureServerUrl(String(sessionServerUrl || DEFAULT_BACKEND_BASE_URL)),
      token: String(cfg.token || ""),
      employeeId: String(cfg.employeeId || ""),
    };
  } catch (e) {
    console.warn("[viewer] runtime config read failed:", e?.message || e);
    return fallback;
  }
}

// 회사 PC 계정 자동 로그인 — 화면(LoginScreen)이 부른다. 비밀번호·사번을 넘기지 않는다.
// payload = { serverUrl, employeeId } — employeeId 가 Windows 계정과 다르면 서버가 403 windows_account_mismatch.
ipcMain.handle("auth:windowsLogin", async (event, payload) => {
  // 본창 로그인 화면만 부를 수 있다 — 같은 preload 를 쓰는 Studio 창이 세션 토큰을 받아 가지 못하게.
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
    return { ok: false, status: 0, detail: "forbidden" };
  }
  const serverUrl = payload?.serverUrl;
  const result = await requestWindowsLogin({
    net, session, serverUrl, employeeId: payload?.employeeId || "", log: (m) => console.log(m),
  });
  // 토큰은 남기지 않는다 — 상태·사유·사번만.
  console.log(`[windows-login] ${serverUrl} → ${result.status} ${result.ok ? result.data.employee_id : result.detail}`);
  return result;
});

// 등록한 PC 로그인(계열사 PC, 2026-11-10) — electron/device-login.js. 열쇠만 다루고 서버 요청은 화면이 한다.
// 본창 로그인 화면만 부를 수 있다(같은 preload 를 쓰는 Studio 창이 이 PC 열쇠로 서명하지 못하게).
let deviceKeys = null;
function getDeviceKeys() {
  if (!deviceKeys) {
    deviceKeys = deviceLogin.createDeviceKeys({
      filePath: path.join(app.getPath("userData"), deviceLogin.STORE_FILE), safeStorage,
    });
  }
  return deviceKeys;
}
function fromMainWindow(event) {
  return !!mainWindow && !mainWindow.isDestroyed() && event.sender === mainWindow.webContents;
}
ipcMain.handle("device:info", (event) => {
  if (!fromMainWindow(event)) return { supported: false };
  const info = clientTelemetry.clientInfo();
  return {
    supported: process.platform === "win32" && getDeviceKeys().available(),
    localAccount: deviceLogin.isLocalAccount(),
    hostname: info.hostname,
    osUser: info.os_user,
  };
});
ipcMain.handle("device:op", (event, payload) => {
  if (!fromMainWindow(event)) return { error: "forbidden" };
  const { op, serverUrl, employeeId } = payload || {};
  try {
    const keys = getDeviceKeys();
    if (op === "peek") return keys.peek(serverUrl, employeeId) || {};
    if (op === "ensure") return keys.ensureKey(serverUrl, employeeId);
    if (op === "setId") return { ok: keys.setDeviceId(serverUrl, employeeId, payload.deviceId) };
    if (op === "forget") return { ok: keys.forget(serverUrl, employeeId) };
    if (op === "sign") return keys.sign(serverUrl, employeeId, payload.message);
    return { error: "unknown_op" };
  } catch (e) {
    console.warn("[device-login]", op, e?.message || e);
    return { error: "failed" };
  }
});

async function refreshWorkbenchSession(serverUrl, employeeId, failedToken = "") {
  if (!mainWindow || mainWindow.isDestroyed() || !employeeId) return "";

  // 로그아웃했거나 다른 사람이 로그인했으면 되살리지 않고, 같은 사람이 이미 다시 로그인했으면 그 토큰을 쓴다(status-poll.js refreshPlan).
  const seen = await getWorkbenchRuntimeConfig();
  const plan = refreshPlan(seen, employeeId, failedToken);
  if (plan.action === "stop") return "";
  if (plan.action === "reuse") return plan.token;

  // AD 서버는 사번만 재로그인을 거부한다(401 password_required) — 회사 PC 계정으로 먼저 다시 받는다.
  // 같은 사번일 때만 쓴다: 다른 Windows 계정이면 WorkBench 에 로그인한 사람을 바꾸지 않는다.
  let body = null;
  const sso = await requestWindowsLogin({ net, session, serverUrl, employeeId });
  if (sso.ok && String(sso.data.employee_id || "").toUpperCase() === String(employeeId).toUpperCase()) {
    body = sso.data;
  } else {
    const res = await serverFetch(net, `${serverUrl}/api/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ employee_id: employeeId }),
    });
    if (!res.ok) return "";
    body = await res.json();
  }
  const nextToken = String(body?.token || "");
  if (!nextToken) return "";

  const user = { ...body };
  delete user.token;
  if (!mainWindow || mainWindow.isDestroyed()) return "";
  // 로그인 응답을 기다리는 사이 로그아웃하거나 다른 사람이 로그인했으면 저장하지 않는다(그 세션을 덮어쓰지 않게).
  const saved = await mainWindow.webContents.executeJavaScript(`
      JSON.stringify({
        ok: (() => {
          if ((localStorage.getItem('session_token') || '') !== ${JSON.stringify(seen.token || "")}) return false;
          localStorage.setItem('session_token', ${JSON.stringify(nextToken)});
          localStorage.setItem('user', ${JSON.stringify(JSON.stringify(user))});
          localStorage.setItem('user_login_at', String(Date.now()));
          localStorage.setItem('user_last_active', String(Date.now()));
          return true;
        })()
      })
    `, true);
  if (!JSON.parse(saved || "{}").ok) return "";

  return nextToken;
}

async function fetchWithSessionRefresh(url, optionsOrFactory = {}, runtimeConfig = null) {
  const cfg = runtimeConfig || await getWorkbenchRuntimeConfig();
  const makeOptions = (token) => {
    const options = typeof optionsOrFactory === "function"
      ? optionsOrFactory(token)
      : optionsOrFactory;
    const headers = { ...(options.headers || {}) };
    if (token && !headers.Authorization) headers.Authorization = `Bearer ${token}`;
    return { ...options, headers };
  };

  let res = await serverFetch(net, url, makeOptions(cfg.token));
  if (res.status !== 401) return { res, token: cfg.token };

  const nextToken = await refreshWorkbenchSession(cfg.serverUrl, cfg.employeeId, cfg.token);
  if (!nextToken) return { res, token: cfg.token };

  res = await serverFetch(net, url, makeOptions(nextToken));
  return { res, token: nextToken };
}

async function readBackendError(res) {
  try {
    const body = await res.json();
    return body?.detail || body?.message || JSON.stringify(body);
  } catch {
    try { return await res.text(); } catch { return ""; }
  }
}

ipcMain.handle("viewer:finalizeEditedModel", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const folderPath   = payload?.folderPath;
    const editFileName = payload?.request?.editFileName;
    if (!folderPath) {
      return { ok: false, error: "folderPath 누락" };
    }
    // 경로 탈출 차단 + 파일 실존 확인
    const baseAbs = path.resolve(folderPath);
    if (editFileName) {
      const editAbs = path.resolve(baseAbs, editFileName);
      if (!editAbs.startsWith(baseAbs)) {
        return { ok: false, error: "경로 탈출 시도 차단" };
      }
      if (!fs.existsSync(editAbs)) {
        return { ok: false, error: `_edit.json 파일이 없습니다: ${editFileName}` };
      }
    }
    if (!mainWindow || mainWindow.isDestroyed()) {
      return { ok: false, error: "워크벤치 메인 창이 활성화되지 않았습니다." };
    }

    const requestId = crypto.randomUUID();
    const result = await new Promise((resolve) => {
      _pendingFinalizeReqs.set(requestId, resolve);
      // 10분 안전 타임아웃 (apply-edit-intent 자체는 백엔드에서 10분)
      setTimeout(() => {
        if (_pendingFinalizeReqs.has(requestId)) {
          _pendingFinalizeReqs.delete(requestId);
          resolve({ ok: false, error: "워크벤치 응답 시간 초과" });
        }
      }, 10 * 60 * 1000);

      const channel = session.viewerId === 'mooring-fitting-studio'
        ? 'mooring:finalize-edit-request'
        : 'modelflow:finalize-edit-request';

      mainWindow.webContents.send(channel, {
        requestId,
        folderPath: baseAbs,
        editFileName,
        // 어느 작업의 Studio 인지. Model Builder 페이지는 작업 탭이 여러 개라 이 값으로
        // 자기 작업인지 판별한다 — 없으면 다른 탭의 모델에 편집이 적용될 수 있다.
        outputDir: session.outputDir || null,
        sourceKey: session.sourceKey || null,
      });
    });

    // 성공 시 요청한 Studio 창만 종료 (Studio 의 await 가 결과를 받은 직후 닫히도록 마이크로태스크로)
    if (result?.ok) {
      setImmediate(() => {
        const win = windowOfSession(session);
        if (win) win.close();
      });
    }
    return result;
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// mainWindow 렌더러가 finalize-edit 처리 결과를 보고하는 채널
ipcMain.on("modelflow:finalize-edit-response", (_e, msg) => {
  const { requestId, ok, error } = msg || {};
  const resolve = _pendingFinalizeReqs.get(requestId);
  if (resolve) {
    _pendingFinalizeReqs.delete(requestId);
    resolve({ ok: !!ok, ...(error ? { error } : {}) });
  }
});

// MooringFittingStudio finalize-edit 결과 채널 — modelflow 와 동일 _pendingFinalizeReqs 공유
ipcMain.on("mooring:finalize-edit-response", (_e, msg) => {
  const { requestId, ok, error } = msg || {};
  const resolve = _pendingFinalizeReqs.get(requestId);
  if (resolve) {
    _pendingFinalizeReqs.delete(requestId);
    resolve({ ok: !!ok, error: error || null });
  }
});

ipcMain.handle("viewer:writeFile", async (_e, folderPath, fileName, content) => {
  try {
    if (!folderPath || !fileName) return { ok: false, error: "인자 누락" };
    const baseAbs = path.resolve(folderPath);
    const safeAbs = path.resolve(baseAbs, fileName);
    if (!safeAbs.startsWith(baseAbs)) {
      return { ok: false, error: "경로 탈출 시도 차단" };
    }
    fs.writeFileSync(safeAbs, content, "utf-8");
    return { ok: true, location: "folder", filePath: safeAbs };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

ipcMain.handle("viewer:notifyModelSaved", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const filePath = payload?.filePath;
    if (!filePath) return { ok: false, error: "filePath 누락" };
    if (mainWindow && !mainWindow.isDestroyed()) {
      // viewerId 는 WorkBench 각 페이지가 '내 Studio 의 저장인가' 를 가리는 필터다.
      // 반드시 저장을 알린 Studio 자신의 id 여야 한다.
      mainWindow.webContents.send("viewer:model-saved", {
        viewerId: session.viewerId,
        filePath,
        fileName: path.basename(filePath),
        kind: payload?.kind || "model-bdf",
        stats: payload?.stats || null,
      });
    }
    setImmediate(() => {
      const win = windowOfSession(session);
      if (win) win.close();
    });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e.message };
  }
});

// ── Studio 평가 입력 산출물 업로드 ───────────────────────────────────
// Studio (다른 PC) 가 자기 로컬 폴더에 _edit_posture.json / _edited.json 을 저장한 직후
// 서버 PC 의 userConnection/{ts}_{empid}_GroupModuleUnit/ 로 같은 파일을 올린다.
// 그 후 viewer:runStabilityAnalysis 는 반환된 remotePath 로 호출되어 같은 PC 디스크에서
// 자세안정성 평가가 실행된다. 이로써 Studio/서버 PC 분리 운영을 지원한다.
ipcMain.handle("viewer:uploadEvaluationArtifact", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const fileName = payload?.fileName;
    const content  = payload?.content;
    const artifactKind = payload?.artifactKind || "posture";
    if (!fileName || typeof content !== "string") {
      return { ok: false, error: "fileName / content 누락" };
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    // employee_id 는 백엔드의 require_auth 가 검증한 current_user 와 일치해야 한다.
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    if (!session.parentAnalysisId) {
      return { ok: false, error: "parentAnalysisId 가 없습니다. WorkBench 에서 BDF 검증을 완료한 뒤 Studio 를 여세요." };
    }

    const makeForm = () => {
      const form = new FormData();
      form.append("file", new Blob([content], { type: "application/json" }), fileName);
      form.append("employee_id", employeeId);
      form.append("parent_analysis_id", String(session.parentAnalysisId));
      form.append("artifact_kind", artifactKind);
      return form;
    };

    const { res } = await fetchWithSessionRefresh(`${serverUrl}/api/analysis/module-stability/upload`, () => ({
      method: "POST",
      body: makeForm(),
    }), runtimeConfig);
    if (!res.ok) {
      const detail = await readBackendError(res);
      return { ok: false, error: `업로드 실패: ${res.status}${detail ? ` - ${detail}` : ""}` };
    }
    const body = await res.json();
    return {
      ok: true,
      remotePath: body.remotePath || null,
      folderPath: body.folderPath || null,
      fileName: body.fileName || fileName,
    };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

ipcMain.handle("viewer:runStabilityAnalysis", async (event, posturePath) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!posturePath) return { ok: false, error: "posturePath 누락" };
    if (!path.isAbsolute(posturePath)) {
      return { ok: false, error: `_posture.json 절대경로가 아닙니다: ${posturePath}` };
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;

    const { res: reqRes, token } = await fetchWithSessionRefresh(`${serverUrl}/api/analysis/module-stability/request`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ posturePath, source: "ModuleUnitStudio" }),
    }, runtimeConfig);
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      return { ok: false, error: `백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}` };
    }

    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    if (!jobId) return { ok: false, error: "백엔드 응답에 jobId가 없습니다." };

    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 120; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        return {
          ok: true,
          report: resultInfo.stabilityReport,
          stabilityPath: resultInfo.stabilityPath,
          job,
        };
      }
      if (job.status === "Failed") {
        return {
          ok: false,
          error: job.message || "CLI 실행 실패",
          stderr: job.engine_log || "",
          job,
        };
      }
    }

    return { ok: false, error: "시간 초과 (2분)" };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

ipcMain.handle("viewer:optimizeHoistPositions", async (event, posturePath) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!posturePath) return { ok: false, error: "posturePath 누락" };
    if (!path.isAbsolute(posturePath)) {
      return { ok: false, error: `_posture.json 절대경로가 아닙니다: ${posturePath}` };
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;

    const { res: reqRes, token } = await fetchWithSessionRefresh(`${serverUrl}/api/analysis/module-stability/optimize`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ posturePath, source: "ModuleUnitStudio" }),
    }, runtimeConfig);
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      return { ok: false, error: `백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}` };
    }

    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    if (!jobId) return { ok: false, error: "백엔드 응답에 jobId가 없습니다." };

    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 180; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        return {
          ok: true,
          report: resultInfo.optimizationReport,
          optimizationPath: resultInfo.optimizationPath,
          job,
        };
      }
      if (job.status === "Failed") {
        return {
          ok: false,
          error: job.message || "권상 위치 최적화 실패",
          stderr: job.engine_log || "",
          job,
        };
      }
    }

    return { ok: false, error: "시간 초과 (3분)" };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ── Unit 구조 해석 (자세 안정성 PASS 후 wire 포함 BDF + Nastran SOL 101 + F06 매핑) ──
// Studio 측에서 IPC 한 번으로 호출 → main 이 백엔드 unit-structural endpoint 에 양식
// 데이터를 보내 job 시작 → 1.5초 간격으로 30분 폴링 → 완료 시 nastranResult JSON 의
// 내용까지 함께 돌려준다. 진행 상황은 viewer:unit-structural-progress 로 stream.
function notifyUnitStructuralCompleted(session, payload) {
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("viewer:unit-structural-completed", {
        viewerId: session?.viewerId,
        parentAnalysisId: session?.parentAnalysisId ?? null,
        ...payload,
      });
    }
  } catch (e) {
    console.warn("[ModuleUnitStudio] WorkBench 완료 이벤트 전달 실패:", e?.message || e);
  }
}

ipcMain.handle("viewer:runUnitStructural", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const fail = (error, extra = {}) => {
      notifyUnitStructuralCompleted(session, { ok: false, status: "ERROR", error });
      return { ok: false, error, ...extra };
    };
    const stabilityPath = payload?.stabilityPath;
    const safetyFactor  = Number(payload?.safetyFactor ?? 1.2);
    const allowableMpa  = Number(payload?.allowableMpa ?? 220);

    if (!stabilityPath) return fail("stabilityPath 누락");
    if (!path.isAbsolute(stabilityPath)) {
      return fail(`stabilityPath 절대경로가 아닙니다: ${stabilityPath}`);
    }
    if (!session.parentAnalysisId) {
      return fail("parentAnalysisId 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 BDF 검증을 먼저 마치고 Studio 를 여세요.");
    }
    if (!Number.isFinite(safetyFactor) || safetyFactor <= 0) {
      return fail(`safetyFactor 가 양수여야 합니다: ${safetyFactor}`);
    }
    if (!Number.isFinite(allowableMpa) || allowableMpa <= 0) {
      return fail(`allowableMpa 가 양수여야 합니다: ${allowableMpa}`);
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return fail("사용자 정보가 없습니다 (로그인 필요).");
    }

    const form = new URLSearchParams();
    form.set("stability_path", stabilityPath);
    form.set("parent_analysis_id", String(session.parentAnalysisId));
    form.set("safety_factor", String(safetyFactor));
    form.set("allowable_mpa", String(allowableMpa));
    form.set("employee_id", employeeId);
    form.set("source", "Studio");

    const { res: reqRes, token } = await fetchWithSessionRefresh(`${serverUrl}/api/analysis/unit-structural/request`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: form.toString(),
    }, runtimeConfig);
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      return fail(`백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}`);
    }
    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    if (!jobId) return fail("백엔드 응답에 jobId 가 없습니다.");

    // 진행률은 이 해석을 요청한 Studio 창에만 보낸다(다른 Studio 로 새지 않게).
    const sendProgress = (data) => {
      try {
        const win = windowOfSession(session);
        if (win) win.webContents.send("viewer:unit-structural-progress", { jobId, ...data });
      } catch {}
    };
    sendProgress({ status: "Pending", progress: 0, message: "큐 대기..." });

    // SOL 101 + 모델 크기 고려해 30분 (1.5s × 1200) 폴링
    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 1200; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      sendProgress({
        status: job.status,
        progress: job.progress,
        message: job.message,
      });

      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        const resultPath = resultInfo.nastranResultJson || null;
        let resultContent = null;
        // 서버 PC 가 클라이언트와 분리된 환경에서는 resultPath 가 서버 로컬 경로라
        // fs.existsSync 가 항상 false 가 된다. 백엔드 /api/download 로 HTTP 다운로드하여
        // 결과 JSON 을 가져와야 Studio 하단 결과 dock(useUnitStructuralStore.result) 이 표시된다.
        if (resultPath) {
          try {
            const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(resultPath)}`;
            const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" });
            if (!dlRes.ok) {
              const detail = await readBackendError(dlRes);
              return fail(`결과 JSON 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}`, { job });
            }
            resultContent = JSON.parse(await dlRes.text());
          } catch (e) {
            return fail(`결과 JSON 다운로드/파싱 실패: ${e.message}`, { job });
          }
        }
        const summary = resultContent?.summary ?? resultInfo.summary ?? {};
        const warnings = Array.isArray(resultContent?.warnings)
          ? resultContent.warnings
          : (Array.isArray(resultInfo.warnings) ? resultInfo.warnings : []);
        const failed = Number(summary.memberExceedCount || 0) > 0
          || Number(summary.wireCompressionCount || 0) > 0
          || Number(summary.wireMissingResultCount || 0) > 0;
        // 자세안정성 미충족(Advisory 모드)으로 진행했으면 최소 WARN — 프론트 utils/gmuLiftingVerdict.js 와 같은 규칙(사본).
        const stabilityGate = resultInfo.stabilityGate ?? null;
        const status = failed ? "FAIL" : (warnings.length > 0 || stabilityGate?.unmet === true) ? "WARN" : "PASS";
        notifyUnitStructuralCompleted(session, {
          ok: true,
          status,
          stabilityGate,
          analysisId: job.project?.id ?? null,
          summary,
          warnings,
          resultPath,
          result: resultContent,
          items: [
            { label: "최대 부재 응력", value: `${Number(summary.memberMaxStressMPa || 0).toFixed(2)} MPa`, allowable: `${allowableMpa.toFixed(2)} MPa`, ok: Number(summary.memberExceedCount || 0) === 0 },
            { label: "응력 초과 부재", value: `${Number(summary.memberExceedCount || 0)} / ${Number(summary.memberElementCount || 0)}`, allowable: "0", ok: Number(summary.memberExceedCount || 0) === 0 },
            { label: "Wire 압축", value: `${Number(summary.wireCompressionCount || 0)} / ${Number(summary.wireCount || 0)}`, allowable: "0", ok: Number(summary.wireCompressionCount || 0) === 0 },
            { label: "Wire 결과 누락", value: String(Number(summary.wireMissingResultCount || 0)), allowable: "0", ok: Number(summary.wireMissingResultCount || 0) === 0 },
          ],
        });
        return {
          ok: true,
          analysisId: job.project?.id ?? null,
          summary,
          warnings,
          resultPath,
          result: resultContent,
          job,
        };
      }
      if (job.status === "Failed") {
        return fail(job.message || "Unit 구조 해석 실패", { stderr: job.engine_log || "", job });
      }
    }

    return fail("시간 초과 (30분)");
  } catch (e) {
    try { notifyUnitStructuralCompleted(sessionFromEvent(event), { ok: false, status: "ERROR", error: e?.message || "예외 발생" }); } catch {}
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ModuleUnitStudio "보고서 생성" → 백엔드가 저장된 결과 JSON 만으로 표준 검토 보고서를
// 만들어(그림도 백엔드가 렌더) 사용자 PC에 저장한다. Studio 캡처는 보내지 않는다.
// payload.format 은 "pdf"(기본) | "xlsx" — PDF 는 백엔드가 서버 Excel 로 인쇄해 변환한다.
ipcMain.handle("viewer:generateUnitLiftingReport", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const analysisId = Number(payload?.analysisId);
    if (!Number.isInteger(analysisId) || analysisId <= 0) {
      return { ok: false, error: "성공한 Unit 구조 해석 analysisId가 없습니다." };
    }
    // 기본값은 xlsx — 백엔드와 같게 둬서 format 을 보내지 않는 구 버전 Studio 가 종전대로 동작한다.
    // 새 Studio 는 항상 명시해 보내고 그쪽 기본 선택이 PDF 다.
    const reportFormat = payload?.format === "pdf" ? "pdf" : "xlsx";
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    const { res } = await fetchWithSessionRefresh(
      `${runtimeConfig.serverUrl}/api/analysis/unit-structural/report`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          analysisId,
          kind: payload.kind === "detail" ? "detail" : "result",
          format: reportFormat,
          options: payload.options || {},
        }),
      },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      return { ok: false, error: `보고서 생성 실패: ${res.status}${detail ? ` - ${detail}` : ""}` };
    }

    const reportBuffer = Buffer.from(await res.arrayBuffer());
    const encodedName = res.headers.get("x-report-filename") || "";
    // 기본 이름도 영문 — 한글 파일명이 저장 창에서 깨진 사례가 있어 서버 파일명과 같은 규칙(2026-11-26)
    let fileName = payload.kind === "detail"
      ? `Unit_Lifting_Structural_Review_Report.${reportFormat}`
      : `Unit_Lifting_Structural_Analysis_Report.${reportFormat}`;
    try { if (encodedName) fileName = decodeURIComponent(encodedName); } catch {}
    let warnings = [];
    try {
      const raw = res.headers.get("x-report-warnings");
      if (raw) warnings = JSON.parse(decodeURIComponent(raw));
    } catch {}

    const target = windowOfSession(session) || mainWindow;
    const saveRes = await dialog.showSaveDialog(target, {
      title: payload.kind === "detail" ? "상세 레포트 저장" : "결과 레포트 저장",
      defaultPath: fileName,
      filters: [reportFormat === "pdf"
        ? { name: "PDF 문서", extensions: ["pdf"] }
        : { name: "Excel 통합 문서", extensions: ["xlsx"] }],
    });
    if (saveRes.canceled || !saveRes.filePath) {
      return { ok: false, canceled: true, error: "저장이 취소되었습니다." };
    }
    fs.writeFileSync(saveRes.filePath, reportBuffer);
    return { ok: true, savedPath: saveRes.filePath, warnings };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ── Plate Studio: BDF 본문 업로드 → Nastran SOL 101 → 결과 JSON ──
// Studio 내 'Analysis' 탭 의 "구조해석 수행" 버튼 한 번으로 백엔드 job 시작 + 폴링 + 결과 JSON 다운로드까지 main 이 처리.
// 진행 상황은 viewer:plate-structural-progress 로 stream.
//
// payload = { bdfContent: string, fileName?: string }
// 반환    = { ok, summary, resultPath, result, job, analysisId } | { ok:false, error, ... }
ipcMain.handle("viewer:runPlateStructural", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const bdfContent = payload?.bdfContent;
    const fileName   = payload?.fileName || "plate_model.bdf";
    if (typeof bdfContent !== "string" || !bdfContent.trim()) {
      return { ok: false, error: "bdfContent 누락" };
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    const makeForm = () => {
      const form = new FormData();
      form.append("bdf_file", new Blob([bdfContent], { type: "text/plain" }), fileName);
      form.append("employee_id", employeeId);
      form.append("source", "PlateStudio");
      return form;
    };

    const { res: reqRes, token } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/plate-structure/request`,
      () => ({ method: "POST", body: makeForm() }),
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const route = "/api/analysis/plate-structure/request";
      const hint = reqRes.status === 404
        ? ` - Plate 구조해석 API가 해당 서버에 없습니다. 서버 주소(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint} (${serverUrl}${route})` };
    }
    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    if (!jobId) return { ok: false, error: "백엔드 응답에 jobId 가 없습니다." };

    const sendProgress = (data) => {
      try {
        const win = windowOfSession(session);
        if (win) win.webContents.send("viewer:plate-structural-progress", { jobId, ...data });
      } catch {}
    };
    sendProgress({ status: "Pending", progress: 0, message: "큐 대기..." });

    // SOL 101 + 모델 크기 고려해 30분 (1.5s × 1200) 폴링
    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 1200; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      sendProgress({ status: job.status, progress: job.progress, message: job.message });

      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        const resultPath = resultInfo.plateResultJson || null;
        let resultContent = null;
        // 서버↔클라이언트 분리 환경에서는 서버 로컬 경로를 fs.existsSync 로 못 읽으므로 HTTP 다운로드.
        if (resultPath) {
          try {
            const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(resultPath)}`;
            const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" });
            if (!dlRes.ok) {
              const detail = await readBackendError(dlRes);
              return {
                ok: false,
                error: `결과 JSON 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}`,
                job,
              };
            }
            resultContent = JSON.parse(await dlRes.text());
          } catch (e) {
            return { ok: false, error: `결과 JSON 다운로드/파싱 실패: ${e.message}`, job };
          }
        }
        return {
          ok: true,
          analysisId: job.project?.id ?? null,
          summary:    resultInfo.summary ?? null,
          resultPath,
          result:     resultContent,
          job,
        };
      }
      if (job.status === "Failed") {
        return {
          ok: false,
          error: job.message || "Plate 구조 해석 실패",
          stderr: job.engine_log || "",
          job,
        };
      }
    }

    return { ok: false, error: "시간 초과 (30분)" };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ── MooringFittingStudio: 편집 반영 BDF → Nastran SOL 101 → 조합응력 결과 JSON ──
// Studio 'Solve' 버튼 한 번으로 백엔드 mooring-fitting/solve job 시작 + 폴링 + 결과 JSON 다운로드까지 main 처리.
// 진행 상황은 viewer:mooring-structural-progress 로 stream.
//
// payload = { intents: Array, yieldStrength?: number, gammaM?: number }
//   yieldStrength = 항복강도 σy[MPa] (기본 315), gammaM = 재료계수 γM (기본 1.0). Usage=σeff/(σy/γM).
// 반환    = { ok, summary, resultPath, result, job, editSummary } | { ok:false, error, ... }
ipcMain.handle("viewer:runMooringStructural", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const intents = Array.isArray(payload?.intents) ? payload.intents : [];
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }

    // 평가 파라미터 — 양수만 통과, 아니면 백엔드 기본값에 위임(undefined 전송).
    const toPos = (v) => (typeof v === "number" && isFinite(v) && v > 0 ? v : undefined);
    const yieldStrength = toPos(payload?.yieldStrength);
    const gammaM = toPos(payload?.gammaM);

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    const { res: reqRes, token } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/mooring-fitting/solve`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ output_dir: session.outputDir, intents, yieldStrength, gammaM }),
      },
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const hint = reqRes.status === 404
        ? ` - Mooring 구조해석 API가 해당 서버에 없습니다. 서버 주소(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    const editSummary = reqBody.editSummary ?? null;
    if (!jobId) return { ok: false, error: "백엔드 응답에 jobId 가 없습니다." };

    const sendProgress = (data) => {
      try {
        const win = windowOfSession(session);
        if (win) win.webContents.send("viewer:mooring-structural-progress", { jobId, ...data });
      } catch {}
    };
    sendProgress({ status: "Pending", progress: 0, message: "큐 대기..." });

    // SOL 101 + 다중 SUBCASE 고려해 30분 (1.5s × 1200) 폴링
    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 1200; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      sendProgress({ status: job.status, progress: job.progress, message: job.message });

      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        const resultPath = resultInfo.nastranResultJson || null;
        let resultContent = null;
        if (resultPath) {
          try {
            const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(resultPath)}`;
            const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" });
            if (!dlRes.ok) {
              const detail = await readBackendError(dlRes);
              return { ok: false, error: `결과 JSON 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}`, job };
            }
            resultContent = JSON.parse(await dlRes.text());
          } catch (e) {
            return { ok: false, error: `결과 JSON 다운로드/파싱 실패: ${e.message}`, job };
          }
        }
        return {
          ok: true,
          summary:    resultInfo.summary ?? null,
          resultPath,
          result:     resultContent,
          editSummary,
          job,
        };
      }
      if (job.status === "Failed") {
        return {
          ok: false,
          error: job.message || "Mooring 구조 해석 실패",
          stderr: job.engine_log || "",
          job,
        };
      }
    }

    return { ok: false, error: "시간 초과 (30분)" };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ── ModelBuilder Studio: BC/Force/LoadCase 양식 → 백엔드 modelbuilder/solve(SPC1+FORCE+SUBCASE) → 결과 JSON ──
// Studio 'Analysis' 탭의 "해석 실행" 버튼 한 번으로 백엔드 modelbuilder/solve job 시작 + 폴링 + 결과 JSON 다운로드까지
// main 이 처리. 진행 상황은 viewer:modelbuilder-structural-progress 로 stream. (SPC+FORCE+GRAV+SUBCASE)
//
// opts(Studio) = { bcs:[{nodes,dof}], loads:[{nodes,fx,fy,fz}], gravities:[{g,nx,ny,nz}],
//                  loadCases:[{name,bc_ids,load_ids,gravity_ids}] }
//   employee_id / work_dir / bdf_path 는 Studio 가 모르므로 viewer:open 시점에 등록된 컨텍스트
//   (session.outputDir = 서버측 ModelFlow 빌드 산출 폴더, 로그인 사용자)에서 main 이 해소한다.
// 반환 = { ok, analysisId, resultPath, result, summary, job } | { ok:false, error, stderr, job }
ipcMain.handle("viewer:runModelBuilderSolve", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const bcs       = Array.isArray(payload?.bcs)       ? payload.bcs       : [];
    const loads     = Array.isArray(payload?.loads)     ? payload.loads     : [];
    const gravities = Array.isArray(payload?.gravities) ? payload.gravities : [];
    const loadCases = Array.isArray(payload?.loadCases) ? payload.loadCases : [];
    // Studio 모델 편집(그룹/요소 삭제, RBE 삭제/추가) — 실제 Nastran ID 로 해소된 삭제/추가 목록.
    // 있으면 그대로 백엔드로 전달해 "편집된 모델 상태" 의 BDF 로 해석되게 한다.
    const edits = (payload && typeof payload.edits === "object" && payload.edits) ? payload.edits : null;

    // viewer:open 에서 등록된 서버측 output_dir(ModelFlow 빌드 산출 폴더, userConnection 하위).
    // MooringStudio 와 동일하게 Studio 는 로컬 추출본만 알기에, solve 는 이 서버 경로 기준으로 수행된다.
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 ModelFlow 빌드를 완료하고 Studio 를 다시 여세요." };
    }

    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    // work_dir = 서버측 ModelFlow 빌드 산출 폴더(userConnection 하위). 백엔드가 userConnection 프리픽스 검증.
    const workDir = session.outputDir;
    // bdf_path = work_dir 안의 "최종 모델 BDF"(phase 파일 NN_*.bdf 가 아닌 <designName>.bdf).
    //   Studio/클라이언트는 서버 폴더를 enumerate 할 수 없으므로 명시 경로가 있으면 사용하고,
    //   없으면 빈 문자열을 보내 백엔드가 work_dir 에서 비-phase(.bdf, ^\d{2}_ 미매치) 파일을 고르게 위임한다.
    // TODO(Stage1): payload.bdfPath 미제공 시 백엔드 modelbuilder/solve 가 work_dir 의 non-phase .bdf 를
    //   단일 최종 산출물로 가정해 해소한다(ModelFlow build 산출물이 <designName>.bdf 하나라는 전제).
    const bdfPath = (typeof payload?.bdfPath === "string" && payload.bdfPath.trim())
      ? payload.bdfPath.trim()
      : "";

    const { res: reqRes, token } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/modelbuilder/solve`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          employee_id: employeeId,
          work_dir: workDir,
          bdf_path: bdfPath,
          bcs,
          loads,
          gravities,
          load_cases: loadCases,
          edits,
          source: "ModelBuilder-Solve",
        }),
      },
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const hint = reqRes.status === 404
        ? ` - ModelBuilder 구조해석 API가 해당 서버에 없습니다. 서버 주소(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `백엔드 요청 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const reqBody = await reqRes.json();
    const jobId = reqBody.jobId || reqBody.job_id;
    if (!jobId) return { ok: false, error: "백엔드 응답에 jobId 가 없습니다." };

    const sendProgress = (data) => {
      try {
        const win = windowOfSession(session);
        if (win) win.webContents.send("viewer:modelbuilder-structural-progress", { jobId, ...data });
      } catch {}
    };
    sendProgress({ status: "Pending", progress: 0, message: "큐 대기..." });

    // SOL 101 + 다중 SUBCASE 고려해 30분 (1.5s × 1200) 폴링
    const fetchStatus = createStatusFetcher(fetchWithSessionRefresh, `${serverUrl}/api/analysis/status/${jobId}`, runtimeConfig, token);
    for (let i = 0; i < 1200; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const statusRes = await fetchStatus();
      if (!statusRes.ok) continue;

      const job = await statusRes.json();
      sendProgress({ status: job.status, progress: job.progress, message: job.message });

      if (job.status === "Success") {
        const resultInfo = job.project?.result_info || {};
        const resultPath = resultInfo.nastranResultJson || null;
        let resultContent = null;
        // 서버↔클라이언트 분리 환경에서는 서버 로컬 경로를 fs.existsSync 로 못 읽으므로 HTTP 다운로드.
        if (resultPath) {
          try {
            const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(resultPath)}`;
            const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" });
            if (!dlRes.ok) {
              const detail = await readBackendError(dlRes);
              return { ok: false, error: `결과 JSON 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}`, job };
            }
            resultContent = JSON.parse(await dlRes.text());
          } catch (e) {
            return { ok: false, error: `결과 JSON 다운로드/파싱 실패: ${e.message}`, job };
          }
        }
        return {
          ok: true,
          analysisId: job.project?.id ?? null,
          summary:    resultInfo.summary ?? null,
          resultPath,
          result:     resultContent,
          job,
        };
      }
      if (job.status === "Failed") {
        return {
          ok: false,
          error: job.message || "ModelBuilder 구조 해석 실패",
          stderr: job.engine_log || "",
          job,
        };
      }
    }

    return { ok: false, error: "시간 초과 (30분)" };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// MooringFittingStudio "보고서 그림 캡쳐" → 백엔드 report-figures(서버 out/figures_studio 에 저장).
// 보고서(report verb)는 --figures 로 이 폴더를 받으면 엔진이 그린 그림 대신 Studio 캡쳐를 쓴다.
// payload = { figures: [{ name, data(base64 또는 dataURL) }] }, 반환 = { ok, saved } | { ok:false, error }
ipcMain.handle("viewer:saveMooringReportFigures", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const figures = Array.isArray(payload?.figures) ? payload.figures : [];
    if (figures.length === 0) return { ok: false, error: "보낼 캡쳐가 없습니다." };
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    const { res } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/mooring-fitting/report-figures`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ output_dir: session.outputDir, figures }),
      },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      const hint = res.status === 404
        ? ` - report-figures API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `캡쳐 저장 실패: ${res.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const body = await res.json();
    return { ok: true, saved: body?.saved ?? figures.length };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// MooringFittingStudio 보고서 1단계 — 캡쳐 계획(report-plan). 어느 LC 의 어느 부재를 강조해
// 찍을지 엔진이 정해 out/REPORT_PLAN.json 으로 남기고, 그 내용을 Studio 에 돌려준다.
// Studio 는 이 계획대로 3D 를 찍은 뒤 보고서를 만든다(한 버튼 안에서 연속 실행).
// payload = { top?, yieldStrength?, gammaM? }, 반환 = { ok, plan } | { ok:false, error }
ipcMain.handle("viewer:buildMooringReportPlan", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    const body = { output_dir: session.outputDir };
    if (payload?.top != null) body.top = payload.top;
    if (payload?.yieldStrength != null) body.yield_strength = payload.yieldStrength;
    if (payload?.gammaM != null) body.gamma_m = payload.gammaM;

    const { res } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/mooring-fitting/report-plan`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      const hint = res.status === 404
        ? ` - report-plan API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `캡쳐 계획 생성 실패: ${res.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const out = await res.json();
    return { ok: true, plan: out?.plan ?? null };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// MooringFittingStudio "보고서 생성" → 백엔드 report(강도검토 xlsx 생성) → report-download → 사용자 PC 저장.
// Studio 는 구조해석이 끝난 뒤에만 이 버튼을 노출한다. 백엔드도 out/mooring_solve_CalcVerify.csv 가
// 없으면 409 로 거절하므로(거짓 Pass 방지) 두 겹으로 막힌다.
// payload = { useStudioFigures?, top?, yieldStrength?, gammaM?, hullNo?, dwgNo?, reportDate?, title?, fitting? }
// 반환 = { ok, savedPath, pages, warnings, usedStudioFigures } | { ok:false, canceled?, error }
ipcMain.handle("viewer:generateMooringReport", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    // 1) 보고서 생성 — 동기(실측 ~5초). 경고는 저장 전에 사용자에게 돌려준다.
    const body = {
      output_dir: session.outputDir,
      use_studio_figures: payload?.useStudioFigures !== false,
    };
    if (payload?.top != null) body.top = payload.top;
    if (payload?.yieldStrength != null) body.yield_strength = payload.yieldStrength;
    if (payload?.gammaM != null) body.gamma_m = payload.gammaM;
    if (payload?.hullNo) body.hull_no = payload.hullNo;
    if (payload?.dwgNo) body.dwg_no = payload.dwgNo;
    if (payload?.reportDate) body.report_date = payload.reportDate;
    if (payload?.title) body.title = payload.title;
    if (payload?.fitting) body.fitting = payload.fitting;

    const { res: genRes } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/mooring-fitting/report`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      runtimeConfig,
    );
    if (!genRes.ok) {
      const detail = await readBackendError(genRes);
      const hint = genRes.status === 404
        ? ` - 보고서 API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `보고서 생성 실패: ${genRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const meta = await genRes.json();

    // 2) 생성된 xlsx 다운로드 — DRM 때문에 백엔드가 read() 바이트로 내려보낸다.
    const dlUrl = `${serverUrl}/api/analysis/mooring-fitting/report-download?output_dir=${encodeURIComponent(session.outputDir)}`;
    const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" }, runtimeConfig);
    if (!dlRes.ok) {
      const detail = await readBackendError(dlRes);
      return { ok: false, error: `보고서 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}` };
    }
    const buf = Buffer.from(await dlRes.arrayBuffer());

    // 3) 사용자 PC 저장 (저장 대화상자)
    const target = windowOfSession(session) || mainWindow;
    const saveRes = await dialog.showSaveDialog(target, {
      title: "Mooring Fitting 강도검토 보고서 저장",
      defaultPath: meta?.fileName || "MooringFitting_Report.xlsx",
      filters: [{ name: "Excel 통합 문서", extensions: ["xlsx"] }],
    });
    if (saveRes.canceled || !saveRes.filePath) {
      return { ok: false, canceled: true, error: "저장이 취소되었습니다." };
    }
    fs.writeFileSync(saveRes.filePath, buf);
    return {
      ok: true,
      savedPath: saveRes.filePath,
      pages: meta?.pages ?? null,
      warnings: Array.isArray(meta?.warnings) ? meta.warnings : [],
      usedStudioFigures: !!meta?.usedStudioFigures,
    };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// MooringFittingStudio "최종 BDF 출력" → 백엔드 apply-edit(편집 반영 BDF 생성) → 사용자 PC 저장(대화상자).
// runMooringStructural 과 동일하게 session.outputDir(서버측 out 폴더) 기준으로 동작한다.
// MooringFittingStudio 는 zip 추출 데이터만 보유해 로컬 폴더가 없으므로, 서버측 out 폴더에서 BDF 를 만들어 내려받는다.
// payload = { intents: Array }, 반환 = { ok, savedPath, summary } | { ok:false, canceled?, error }
ipcMain.handle("viewer:exportMooringBdf", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const intents = Array.isArray(payload?.intents) ? payload.intents : [];
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    // 1) 편집 반영 BDF 생성 (apply-edit) — 서버 out 폴더의 stage07.json 에 intents 적용 → mooring_fitting_edited.bdf
    const { res: reqRes } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/mooring-fitting/apply-edit`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folderPath: session.outputDir, intents }),
      },
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const hint = reqRes.status === 404
        ? ` - apply-edit API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `편집 반영 BDF 생성 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const body = await reqRes.json();
    const bdfPath = body?.bdfPath;
    if (!bdfPath) return { ok: false, error: "백엔드 응답에 bdfPath 가 없습니다." };

    // 2) 생성된 BDF 다운로드
    const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(bdfPath)}`;
    const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" }, runtimeConfig);
    if (!dlRes.ok) {
      const detail = await readBackendError(dlRes);
      return { ok: false, error: `BDF 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}` };
    }
    const bdfText = await dlRes.text();

    // 3) 사용자 PC 저장 (저장 대화상자)
    const target = windowOfSession(session) || mainWindow;
    const saveRes = await dialog.showSaveDialog(target, {
      title: "편집 반영 최종 BDF 저장",
      defaultPath: path.basename(bdfPath) || "mooring_fitting_edited.bdf",
      filters: [{ name: "Nastran BDF", extensions: ["bdf"] }],
    });
    if (saveRes.canceled || !saveRes.filePath) {
      return { ok: false, canceled: true, error: "저장이 취소되었습니다." };
    }
    fs.writeFileSync(saveRes.filePath, bdfText, "utf-8");
    return { ok: true, savedPath: saveRes.filePath, summary: body?.summary ?? null };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// SidePassageStudio "Model 저장(Check Plate)" → 백엔드 checkplate-export 로 원본 BDF 양식을 보존한
// 최종 BDF(셸/RBE2 추가)를 만들고 사용자 PC 에 저장(대화상자). 손실 JS 라이터(bdfExport.js) 대신
// 백엔드 라이터(convert_json_to_bdf)로 일원화해 Nastran 양식이 다시 깨지지 않게 한다.
// payload = { checkPlates: Array }, 반환 = { ok, savedPath, stats } | { ok:false, canceled?, error }
ipcMain.handle("viewer:exportSidePassageBdf", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const checkPlates = Array.isArray(payload?.checkPlates) ? payload.checkPlates : [];
    // Studio 편집 의도(RBE2 추가/삭제 등) — 백엔드가 apply_edit_json 으로 BDF 에 반영.
    const editIntents = payload?.editIntents ?? null;
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 BDF 검증을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }

    // 1) 원본 BDF + 편집의도(RBE 등) + check plate 스펙 → 양식 보존 최종 BDF 를 서버 폴더에 생성.
    //    Studio 는 여기서 저장만 한다(자체 저장 대화상자 없음). 실제 다운로드는 WorkBench 3단계
    //    '해석 모델 확인'에서 수행한다(ModelBuilder 와 동일한 흐름).
    const { res: reqRes } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/sidepassage/checkplate-export`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folderPath: session.outputDir, checkPlates, bdfName: session.sidePassageBdfName, editIntents }),
      },
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const hint = reqRes.status === 404
        ? ` - checkplate-export API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `Check Plate BDF 생성 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const body = await reqRes.json();
    const bdfPath = body?.bdfPath;
    if (!bdfPath) return { ok: false, error: "백엔드 응답에 bdfPath 가 없습니다." };

    // 2) WorkBench 본체에 저장 알림 → 3단계 '해석 모델 확인'에서 서버 BDF 를 다운로드하게 한다.
    //    filePath 는 서버측 경로(out_path) — 페이지의 다운로드 핸들러가 /api/download 로 회수한다.
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("viewer:model-saved", {
        viewerId: session.viewerId,
        filePath: bdfPath,
        fileName: path.basename(bdfPath),
        kind: "side-passage-checkplate-bdf",
        stats: body?.stats || null,
      });
    }
    // 3) Studio 닫기(저장 완료) — 사용자는 워크벤치 3단계로 돌아가 다운로드한다.
    setImmediate(() => {
      const win = windowOfSession(session);
      if (win) win.close();
    });
    return { ok: true, savedPath: bdfPath, stats: body?.stats ?? null };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ModuleUnitStudio "Save" → 편집 반영 최종 모델 JSON 을 서버에 업로드 →
// 백엔드 module-unit/export-bdf(convert_json_to_bdf)로 BDF 생성 → 다운로드 → 사용자 PC 저장.
// payload = { fileName, content }, 반환 = { ok, savedPath, stats } | { ok:false, canceled?, error }
ipcMain.handle("viewer:exportUnitBdf", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const fileName = payload?.fileName;
    const content  = payload?.content;
    if (!fileName || typeof content !== "string") {
      return { ok: false, error: "fileName / content 누락" };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    const { serverUrl } = runtimeConfig;
    const employeeId = runtimeConfig.employeeId;
    if (!employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    if (!session.parentAnalysisId) {
      return { ok: false, error: "parentAnalysisId 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 BDF 검증을 먼저 마치고 Studio 를 여세요." };
    }

    // 1) 편집 모델 JSON 업로드 (uploadEvaluationArtifact 와 동일 엔드포인트, artifact_kind='edited')
    const makeForm = () => {
      const form = new FormData();
      form.append("file", new Blob([content], { type: "application/json" }), fileName);
      form.append("employee_id", employeeId);
      form.append("parent_analysis_id", String(session.parentAnalysisId));
      form.append("artifact_kind", "edited");
      return form;
    };
    const { res: upRes } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/module-stability/upload`,
      () => ({ method: "POST", body: makeForm() }),
      runtimeConfig,
    );
    if (!upRes.ok) {
      const detail = await readBackendError(upRes);
      return { ok: false, error: `편집 모델 업로드 실패: ${upRes.status}${detail ? ` - ${detail}` : ""}` };
    }
    const upBody = await upRes.json();
    const jsonPath = upBody.remotePath;
    if (!jsonPath) return { ok: false, error: "업로드 응답에 remotePath 가 없습니다." };

    // 2) 백엔드에서 BDF 생성
    const { res: reqRes } = await fetchWithSessionRefresh(
      `${serverUrl}/api/analysis/module-unit/export-bdf`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ jsonPath }),
      },
      runtimeConfig,
    );
    if (!reqRes.ok) {
      const detail = await readBackendError(reqRes);
      const hint = reqRes.status === 404
        ? ` - export-bdf API가 해당 서버에 없습니다. 서버(${serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `BDF 생성 실패: ${reqRes.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    const body = await reqRes.json();
    const bdfPath = body?.bdfPath;
    if (!bdfPath) return { ok: false, error: "백엔드 응답에 bdfPath 가 없습니다." };

    // 3) 생성된 BDF 다운로드
    const dlUrl = `${serverUrl}/api/download?filepath=${encodeURIComponent(bdfPath)}`;
    const { res: dlRes } = await fetchWithSessionRefresh(dlUrl, { method: "GET" }, runtimeConfig);
    if (!dlRes.ok) {
      const detail = await readBackendError(dlRes);
      return { ok: false, error: `BDF 다운로드 실패: ${dlRes.status}${detail ? ` - ${detail}` : ""}` };
    }
    const bdfText = await dlRes.text();

    // 4) 사용자 PC 저장 (저장 대화상자)
    const target = windowOfSession(session) || mainWindow;
    const saveRes = await dialog.showSaveDialog(target, {
      title: "편집 반영 최종 BDF 저장",
      defaultPath: path.basename(bdfPath) || "module_unit_edited.bdf",
      filters: [{ name: "Nastran BDF", extensions: ["bdf"] }],
    });
    if (saveRes.canceled || !saveRes.filePath) {
      return { ok: false, canceled: true, error: "저장이 취소되었습니다." };
    }
    fs.writeFileSync(saveRes.filePath, bdfText, "utf-8");
    return { ok: true, savedPath: saveRes.filePath, stats: body?.stats ?? null };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ModuleUnitStudio Analysis/Save 탭의 파일 다운로드 공통부 — 백엔드 응답 본문을 받아
// 저장 대화상자로 사용자 PC 에 쓴다. 파일명은 백엔드 X-Filename 헤더(없으면 fallbackName).
async function saveUnitStructuralDownload(session, res, { title, fallbackName, filter }) {
  const buffer = Buffer.from(await res.arrayBuffer());
  let fileName = fallbackName;
  try {
    const encoded = res.headers.get("x-filename");
    if (encoded) fileName = decodeURIComponent(encoded);
  } catch {}
  const target = windowOfSession(session) || mainWindow;
  const saveRes = await dialog.showSaveDialog(target, { title, defaultPath: fileName, filters: [filter] });
  if (saveRes.canceled || !saveRes.filePath) {
    return { ok: false, canceled: true, error: "저장이 취소되었습니다." };
  }
  fs.writeFileSync(saveRes.filePath, buffer);
  return { ok: true, savedPath: saveRes.filePath };
}

// ModuleUnitStudio Analysis 탭 "Wire 포함 BDF 다운로드" — 구조 해석(SOL 101)에 들어가는 BDF.
// 자세안정성 평가 후(해석 전)에는 백엔드가 해석과 같은 함수로 새로 만들고,
// analysisId 가 오면(해석 성공 후) 그 해석이 실제로 푼 BDF 를 그대로 내려준다(OP2 와 짝).
// payload = { stabilityPath, safetyFactor, analysisId? }
ipcMain.handle("viewer:downloadLiftingBdf", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!session.parentAnalysisId) {
      return { ok: false, error: "parentAnalysisId 가 viewer:open 시점에 등록되지 않았습니다. WorkBench 에서 BDF 검증을 먼저 마치고 Studio 를 여세요." };
    }
    const analysisId = Number(payload?.analysisId);
    const hasAnalysis = Number.isInteger(analysisId) && analysisId > 0;
    if (!hasAnalysis && !payload?.stabilityPath) {
      return { ok: false, error: "자세안정성 평가 결과(stability JSON)가 없습니다. Hoist 탭에서 평가를 먼저 실행하세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    const { res } = await fetchWithSessionRefresh(
      `${runtimeConfig.serverUrl}/api/analysis/unit-structural/lifting-bdf`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          parentAnalysisId: session.parentAnalysisId,
          stabilityPath: payload?.stabilityPath ?? null,
          safetyFactor: Number(payload?.safetyFactor ?? 1.2),
          analysisId: hasAnalysis ? analysisId : null,
        }),
      },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      const hint = res.status === 404 || res.status === 405
        ? ` - 서버(${runtimeConfig.serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
        : "";
      return { ok: false, error: `Wire 포함 BDF 생성 실패: ${res.status}${detail ? ` - ${detail}` : ""}${hint}` };
    }
    return await saveUnitStructuralDownload(session, res, {
      title: "Wire 포함 구조 해석 BDF 저장",
      fallbackName: "module_unit_lifting.bdf",
      filter: { name: "Nastran BDF", extensions: ["bdf"] },
    });
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ModuleUnitStudio Hoist 탭 — LogBook 의 다른 Unit 권상 Wire 배치 참조(보기 전용).
// 백엔드 /api/logbook/lifting-refs 가 LogBook 서버 간 API 로 중계한다(보이는 범위 = LogBook 권한).
const LIFTING_REF_ERRORS = {
  logbook_integration_disabled: "LogBook 연동이 꺼져 있습니다(서버 설정).",
  logbook_lifting_refs_unsupported: "LogBook 서버가 이 기능을 아직 모릅니다. LogBook 을 최신으로 갱신해야 합니다.",
  logbook_unreachable: "LogBook 서버에 연결하지 못했습니다.",
  logbook_file_not_found: "LogBook 에서 찾을 수 없거나 볼 권한이 없습니다.",
  logbook_not_wire_model: "Wire 배치를 읽을 수 있는 권상 모델이 아닙니다.",
  logbook_wb_unavailable: "LogBook 이 WorkBench 사용자 정보를 확인하지 못했습니다. 잠시 뒤 다시 시도하세요.",
  logbook_no_result: "이 실적에는 구조 해석 결과가 함께 오지 않았습니다(Wire 모델만 보관).",
  logbook_result_unreadable: "LogBook 에 있는 실적 결과 파일을 읽지 못했습니다(DRM·형식 오류).",
  logbook_storage_unreachable: "LogBook 저장소(공유 폴더)에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요.",
};

async function fetchLiftingRefs(event, path) {
  const session = sessionFromEvent(event);
  if (!session) return noSessionError();
  const runtimeConfig = await getWorkbenchRuntimeConfig(session);
  if (!runtimeConfig.employeeId) {
    return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
  }
  const { res } = await fetchWithSessionRefresh(`${runtimeConfig.serverUrl}${path}`, { method: "GET" }, runtimeConfig);
  if (!res.ok) {
    const detail = await readBackendError(res);
    const known = Object.keys(LIFTING_REF_ERRORS).find((k) => detail && detail.includes(k));
    if (known) return { ok: false, error: LIFTING_REF_ERRORS[known] };
    const hint = res.status === 404 || res.status === 405
      ? ` - 서버(${runtimeConfig.serverUrl})가 최신 WorkBench 백엔드인지 확인하세요.`
      : "";
    return { ok: false, error: `권상 참조 조회 실패: ${res.status}${detail ? ` - ${detail}` : ""}${hint}` };
  }
  return { ok: true, body: await res.json() };
}

ipcMain.handle("viewer:searchLiftingRefs", async (event, payload) => {
  try {
    const params = new URLSearchParams();
    const q = String(payload?.q ?? "").trim();
    const hull = String(payload?.hullNo ?? "").trim();
    if (q) params.set("q", q.slice(0, 100));
    if (hull) params.set("hull", hull.slice(0, 8));
    // '내 모델' — All Projects 로 보낸 것 중 내가 실행·담당·올린 실적만(2026-11-06)
    if (payload?.mine === true) params.set("mine", "true");
    params.set("limit", String(Math.min(Math.max(Number(payload?.limit) || 50, 1), 200)));
    params.set("offset", String(Math.max(Number(payload?.offset) || 0, 0)));
    const out = await fetchLiftingRefs(event, `/api/logbook/lifting-refs?${params}`);
    if (!out.ok) return out;
    return {
      ok: true, total: out.body.total ?? 0, items: Array.isArray(out.body.items) ? out.body.items : [],
      // LogBook 이 '내 모델' 조건을 실제로 적용했을 때만 true(옛 서버는 mine 을 버리고 전체를 준다)
      mine: out.body.mine === true,
    };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

ipcMain.handle("viewer:getLiftingRef", async (event, payload) => {
  try {
    const fileId = Number(payload?.fileId);
    if (!Number.isInteger(fileId) || fileId <= 0) return { ok: false, error: "fileId 가 올바르지 않습니다." };
    const out = await fetchLiftingRefs(event, `/api/logbook/lifting-refs/${fileId}`);
    return out.ok ? { ok: true, item: out.body } : out;
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// Hoist 탭 실적 → "결과 화면으로 열기" — 실적과 함께 보낸 구조 해석 결과를 별도 Module Unit Studio 창(읽기 전용)으로 연다.
// 실적 창은 하나 — 이미 떠 있으면 openViewerSession 이 그 창의 컨텍스트를 바꾸고 다시 읽는다.
// 계획: docs/plans/2026-11-06-mu-lifting-reference-stress-check.md. 모델 JSON 은 임시 폴더에 써서 initialFolder 로 넘기고
// (Studio 는 폴더의 JSON 을 단계로 읽는다), 결과 JSON 은 세션에 실어 viewer:getReferenceContext 로 준다.
// 이 창은 parentAnalysisId 가 없어 해석·업로드 IPC 가 거부된다.
ipcMain.handle("viewer:openLiftingRefResult", async (event, payload) => {
  try {
    const fileId = Number(payload?.fileId);
    if (!Number.isInteger(fileId) || fileId <= 0) return { ok: false, error: "fileId 가 올바르지 않습니다." };
    const out = await fetchLiftingRefs(event, `/api/logbook/lifting-refs/${fileId}/result`);
    if (!out.ok) return out;
    const body = out.body || {};
    if (!body.model || typeof body.model !== "object" || !body.result || typeof body.result !== "object") {
      return { ok: false, error: "실적 결과 형식이 올바르지 않습니다." };
    }
    const dir = path.join(app.getPath("temp"), "hitess-lifting-ref", String(fileId));
    await fs.promises.rm(dir, { recursive: true, force: true });
    await fs.promises.mkdir(dir, { recursive: true });
    const modelName = path.basename(String(body.files?.model?.name || "model.json")).replace(/[^\w.\-]/g, "_");
    await fs.promises.writeFile(path.join(dir, modelName.toLowerCase().endsWith(".json") ? modelName : `${modelName}.json`),
      JSON.stringify(body.model), "utf8");
    const caller = sessionFromEvent(event);
    const label = String(payload?.title || body.name || `실적 ${fileId}`).slice(0, 120);
    return await openViewerSession({
      viewerId: caller?.viewerId || "module-unit-studio",
      initialFolder: dir,
      serverUrl: caller?.serverUrl || null,
      // 실적 창은 하나만 쓴다(2026-11-06) — 다른 실적을 열면 같은 창의 내용이 바뀐다(창이 쌓이지 않게).
      // 제목 앞머리로 내 모델 창과 구분한다(작업표시줄에서 앞부분만 보인다).
      sourceKey: "logbook-lifting-ref",
      windowTitle: `[실적 · 읽기 전용] ${label}`,
    }, {
      reference: {
        fileId, name: body.name || null, title: payload?.title || null,
        hullNos: Array.isArray(payload?.hullNos) ? payload.hullNos.slice(0, 10) : [],
        files: body.files || {}, result: body.result,
      },
    });
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

ipcMain.handle("viewer:getReferenceContext", (event) => sessionFromEvent(event)?.reference || null);

// 지난 Unit 구조 해석 결과를 읽기 전용 Module Unit Studio 창으로 연다(2026-11-11, 응력·변위 다시 보기).
// 계획: docs/plans/2026-11-11-mu-past-structural-result-view.md. 실적 보기와 같은 길 — 모델 JSON 은 임시 폴더 →
// initialFolder, 결과 JSON 은 세션 reference(kind 'past'). 자료는 본창이 GET .../unit-structural/{id}/result-set 으로
// 받아 넘긴다(본창이 로그인 토큰을 가진다). parentAnalysisId 가 없어 해석·업로드 IPC 는 거부된다.
ipcMain.handle("viewer:openPastStructuralResult", async (event, payload) => {
  try {
    // 본창 산출물 카드만 부른다 — Studio 창이 임의 모델로 이 창을 열지 못하게.
    if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
      return { ok: false, error: "forbidden" };
    }
    const analysisId = Number(payload?.analysisId);
    if (!Number.isInteger(analysisId) || analysisId <= 0) return { ok: false, error: "analysisId 가 올바르지 않습니다." };
    const model = payload?.model;
    const result = payload?.result;
    if (!model || typeof model !== "object" || !result || typeof result !== "object") {
      return { ok: false, error: "결과 자료 형식이 올바르지 않습니다." };
    }
    const dir = path.join(app.getPath("temp"), "hitess-past-structural", String(analysisId));
    await fs.promises.rm(dir, { recursive: true, force: true });
    await fs.promises.mkdir(dir, { recursive: true });
    const rawName = path.basename(String(payload?.files?.model?.name || "model.json")).replace(/[^\w.\-]/g, "_");
    await fs.promises.writeFile(path.join(dir, rawName.toLowerCase().endsWith(".json") ? rawName : `${rawName}.json`),
      JSON.stringify(model), "utf8");
    const name = typeof payload?.name === "string" ? payload.name.slice(0, 160) : null;
    return await openViewerSession({
      viewerId: "module-unit-studio",
      initialFolder: dir,
      serverUrl: typeof payload?.serverUrl === "string" ? payload.serverUrl : null,
      // 지난 결과 창은 하나만 — 다른 기록을 열면 같은 창 내용이 바뀐다. 실적 창·내 작업 창과는 따로.
      sourceKey: "unit-structural-past",
      windowTitle: `[지난 해석 · 읽기 전용] ${name || `해석 #${analysisId}`}`,
    }, {
      reference: {
        kind: "past", analysisId, name,
        hullNos: payload?.hullNo ? [String(payload.hullNo).slice(0, 20)] : [],
        createdAt: typeof payload?.createdAt === "string" ? payload.createdAt : null,
        warnings: Array.isArray(payload?.warnings) ? payload.warnings.slice(0, 5).map(String) : [],
        files: payload?.files || {}, result,
        // 자세안정성 결과 — Studio 가 Wire·훅 위치를 그린다(없으면 null, 부재 응력만)
        stability: payload?.stability && typeof payload.stability === "object" ? payload.stability : null,
      },
    });
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// 실적 결과를 지금 Studio 창 안(실적 '응력' 보기)에서 그리도록 결과·모델 JSON 을 넘긴다(2026-11-06, 새 창 없이).
// 편집·해석 경로와 닿지 않는 보기 전용 자료다. 반환 = { ok, result, model, files } | { ok:false, error }
ipcMain.handle("viewer:getLiftingRefResult", async (event, payload) => {
  try {
    const fileId = Number(payload?.fileId);
    if (!Number.isInteger(fileId) || fileId <= 0) return { ok: false, error: "fileId 가 올바르지 않습니다." };
    const out = await fetchLiftingRefs(event, `/api/logbook/lifting-refs/${fileId}/result`);
    if (!out.ok) return out;
    const body = out.body || {};
    if (!body.model || typeof body.model !== "object" || !body.result || typeof body.result !== "object") {
      return { ok: false, error: "실적 결과 형식이 올바르지 않습니다." };
    }
    return { ok: true, result: body.result, model: body.model, files: body.files || {} };
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// MooringFittingStudio Save 탭 "결과 OP2" → 마지막 구조 해석의 OP2 를 사용자 PC 에 저장.
ipcMain.handle("viewer:downloadMooringOp2", async (event) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    if (!session.outputDir) {
      return { ok: false, error: "서버측 output_dir 가 없습니다. WorkBench 에서 해석을 완료하고 Studio 를 다시 여세요." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    const { res } = await fetchWithSessionRefresh(
      `${runtimeConfig.serverUrl}/api/analysis/mooring-fitting/op2?output_dir=${encodeURIComponent(session.outputDir)}`,
      { method: "GET" },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      return { ok: false, error: `OP2 다운로드 실패: ${res.status}${detail ? ` - ${detail}` : ""}` };
    }
    return await saveUnitStructuralDownload(session, res, {
      title: "구조 해석 결과 OP2 저장",
      fallbackName: "mooring_solve.op2",
      filter: { name: "Nastran OP2", extensions: ["op2"] },
    });
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

// ModuleUnitStudio Analysis·Save 탭 "OP2 다운로드" — 위 BDF 를 Nastran 이 푼 결과 OP2.
// payload = { analysisId }
ipcMain.handle("viewer:downloadUnitOp2", async (event, payload) => {
  try {
    const session = sessionFromEvent(event);
    if (!session) return noSessionError();
    const analysisId = Number(payload?.analysisId);
    if (!Number.isInteger(analysisId) || analysisId <= 0) {
      return { ok: false, error: "성공한 Unit 구조 해석 analysisId가 없습니다." };
    }
    const runtimeConfig = await getWorkbenchRuntimeConfig(session);
    if (!runtimeConfig.employeeId) {
      return { ok: false, error: "사용자 정보가 없습니다 (로그인 필요)." };
    }
    const { res } = await fetchWithSessionRefresh(
      `${runtimeConfig.serverUrl}/api/analysis/unit-structural/${analysisId}/op2`,
      { method: "GET" },
      runtimeConfig,
    );
    if (!res.ok) {
      const detail = await readBackendError(res);
      return { ok: false, error: `OP2 다운로드 실패: ${res.status}${detail ? ` - ${detail}` : ""}` };
    }
    return await saveUnitStructuralDownload(session, res, {
      title: "구조 해석 결과 OP2 저장",
      fallbackName: "module_unit_lifting.op2",
      filter: { name: "Nastran OP2", extensions: ["op2"] },
    });
  } catch (e) {
    return { ok: false, error: e?.message || "예외 발생" };
  }
});

app.whenReady().then(() => {
  // 이미 다른 실행이 떠 있어 끝내는 중이면 창을 만들지 않는다.
  if (!hasSingleInstanceLock) return;

  // 서버 인증서 고정 — 첫 요청보다 먼저 건다(Chromium 이 세션별로 검사 결과를 기억한다).
  // 개발 실행(npm run dev)만 개발 PC 시험용 인증서도 받는다.
  installCertificatePinning({
    app, session, extraPins: app.isPackaged ? [] : DEV_PINS, log: (m) => console.warn(m),
  });

  // Windows 토스트(렌더러 new Notification())가 앱을 식별하도록 AUMID 를 고정한다.
  // package.json build.appId 와 같은 값이어야 설치본·포터블 모두 같은 앱으로 묶인다.
  app.setAppUserModelId('com.hitess.workbench');

  // 외부 회사 네트워크 등 시스템 프록시가 설정된 환경에서도 정상 동작하도록
  // 시스템 프록시 설정을 자동으로 적용
  session.defaultSession.setProxy({ mode: 'system' })
    .catch((e) => console.warn("[proxy] system proxy setup failed:", e?.message || e));

  // CSP 헤더 설정 — XSS 방어. WorkBench 본창에만 적용한다.
  // 외부 앱 창의 응답에 이 CSP를 덮어쓰면 해당 앱의 CDN 모듈 등이 차단될 수 있다.
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    const mainWebContentsId = mainWindow && !mainWindow.isDestroyed()
      ? mainWindow.webContents.id
      : null;
    callback({
      responseHeaders: responseHeadersWithWorkbenchCsp(details, mainWebContentsId),
    });
  });

  // 외부 앱 창에서 프록시 밖으로 새는 요청을 그 앱 경로 아래로 돌린다(본창·LogBook 창은 대상 아님).
  // ⚠ onBeforeRequest 는 세션당 리스너가 하나뿐이다 — 다른 용도가 생기면 이 리스너 안에서 함께 처리할 것.
  session.defaultSession.webRequest.onBeforeRequest((details, callback) => {
    const binding = externalAppBindings.get(details.webContentsId);
    const redirectURL = binding ? redirectIntoExternalApp(details.url, binding) : null;
    callback(redirectURL ? { redirectURL } : {});
  });

  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
