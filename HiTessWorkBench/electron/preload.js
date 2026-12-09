const { contextBridge, ipcRenderer, webUtils } = require('electron')

// 허용된 IPC 채널 화이트리스트
const VALID_SEND_CHANNELS    = [
  'app-ready', 'open-external',
  // mainWindow 렌더러가 finalize-edit 처리 결과를 main 으로 보고
  'modelflow:finalize-edit-response',
  // GMU 페이지가 Hi-TESS LogBook 에서 보낸 모델을 받은 결과를 main 으로 보고
  'logbook:model-picked-result',
];
const VALID_RECEIVE_CHANNELS = [
  'app-update',
  'server-status',
  'download-progress',
  'viewer:install-progress',
  // main 이 mainWindow 렌더러에게 finalize-edit 처리를 요청
  'modelflow:finalize-edit-request',
  // main 이 viewer 창에 Unit 구조 해석 진행 상황을 stream
  'viewer:unit-structural-progress',
  // ModuleUnitStudio 실제 구조해석 완료/실패를 WorkBench 메인 화면으로 전달
  'viewer:unit-structural-completed',
  // main 이 viewer 창에 Plate 구조 해석 진행 상황을 stream
  'viewer:plate-structural-progress',
  // main 이 viewer 창에 Mooring 구조 해석 진행 상황을 stream
  'viewer:mooring-structural-progress',
  // main 이 viewer 창에 ModelBuilder 구조 해석 진행 상황을 stream
  'viewer:modelbuilder-structural-progress',
  'viewer:model-saved',
  // Hi-TESS LogBook 창에서 [WorkBench로 보내기] 한 모델(main 이 발신 창·origin 확인 후 전달)
  'logbook:model-picked',
  // 결과 묶음 저장 진행(파일 몇 번째, 받은 바이트)
  'results:bundle-progress',
];
const VALID_INVOKE_CHANNELS  = [
  'list-dir-csvs',
  'read-file-buffer',
  'download-client',
  'start-self-update',
  'preferences:get',
  'preferences:set',
  // 사용 기록: PC 정보(접속 이력) · 화면이 죽었을 때 보관한 크래시 꺼내기
  'app:client-info',
  'app:take-client-errors',
  // 회사 PC 계정 자동 로그인(Windows 통합 인증)
  'auth:windowsLogin',
  // 등록한 PC 로그인(회사 도메인에 없는 계열사 PC) — 열쇠 만들기·서명
  'device:info',
  'device:op',
  // viewer 라이프사이클
  'viewer:check-installed',
  'viewer:install',
  'viewer:open',
  'viewer:close',
  // WorkBench 가 모델을 다시 만들었을 때, 이미 열려 있는 해당 Studio 창에 경고 배너를 띄운다.
  'viewer:notifySourceUpdated',
  // viewer 호스트 어댑터(window.workbenchAPI)
  'viewer:pickFolder',
  'viewer:getInitialFolder',
  'viewer:writeFile',
  'viewer:notifyModelSaved',
  'viewer:finalizeEditedModel',
  'viewer:uploadEvaluationArtifact',
  'viewer:runStabilityAnalysis',
  'viewer:optimizeHoistPositions',
  'viewer:runUnitStructural',
  'viewer:generateUnitLiftingReport',
  'viewer:runPlateStructural',
  'viewer:runMooringStructural',
  'viewer:runModelBuilderSolve',
  'viewer:exportMooringBdf',
  'viewer:downloadMooringOp2',
  'viewer:saveMooringReportFigures',
  'viewer:generateMooringReport',
  'viewer:buildMooringReportPlan',
  'viewer:exportSidePassageBdf',
  'viewer:exportUnitBdf',
  'viewer:downloadLiftingBdf',
  'viewer:downloadUnitOp2',
  'viewer:searchLiftingRefs',
  'viewer:getLiftingRef',
  'viewer:openLiftingRefResult',
  'viewer:getLiftingRefResult',
  'viewer:getReferenceContext',
  // Studio 사용자 설정 파일(2026-11-18)
  'viewer:getStudioSettings',
  'viewer:setStudioSettings',
  // 지난 Unit 구조 해석 결과를 읽기 전용 Studio 창으로(본창 산출물 카드, 2026-11-11)
  'viewer:openPastStructuralResult',
  // 결과 폴더 다운로드/추출 (백엔드↔사용자PC 분리 환경)
  'viewer:checkPathAccess',
  'viewer:fetchResultDir',
  'viewer:readLocalFile',
  // 개발자 런북: 탐색기 열기
  'shell:openPath',
  // 해석 결과 여러 파일을 고른 폴더 하나에 저장(Truss Structural Assessment)
  'results:saveBundle',
  // Download Center: ServerIP.txt 를 C:\temp 에 바로 적용 (레거시 프로그램이 읽는 위치)
  'place-server-ip',
  // 외부/별도 웹앱을 WorkBench 내부의 별도 창(BrowserWindow)으로 오픈
  'open-app-window',
  // 외부 앱 창 닫기(WorkBench 로그아웃 때 Hi-TESS LogBook 창)
  'close-app-window',
  // HiTESS 소개 영상 전용 창(녹화 방지) 열기·로그아웃 때 닫기
  'video:open',
  'video:close',
  // 이중관 PSA 3D 결과 뷰어 창(서버가 만든 HTML 을 메모리로 띄움)
  'pipeViewer:open',
  'pipeViewer:closeAll',
];

contextBridge.exposeInMainWorld("electron", {
  sendMessage: (channel, data) => {
    if (VALID_SEND_CHANNELS.includes(channel)) {
      ipcRenderer.send(channel, data);
    }
  },
  onMessage: (channel, callback) => {
    if (VALID_RECEIVE_CHANNELS.includes(channel)) {
      const listener = (_, data) => callback(data);
      ipcRenderer.on(channel, listener);
      return () => ipcRenderer.removeListener(channel, listener);
    }
    return () => {};
  },
  // 파일시스템 접근 (폴더 내 CSV 목록 조회, 파일 내용 읽기)
  invoke: (channel, data) => {
    if (VALID_INVOKE_CHANNELS.includes(channel)) {
      return ipcRenderer.invoke(channel, data);
    }
    return Promise.resolve(null);
  },
  // Electron 32+ 대응: File 객체에서 절대 경로 추출 (File.path 제거 대체)
  getPathForFile: (file) => {
    try { return webUtils.getPathForFile(file); } catch { return ''; }
  },
});

// ClaudeModelBuilderViewer(host.js)가 기대하는 workbenchAPI 인터페이스.
// ElectronHost 가 window.workbenchAPI 존재 여부로 자동 감지됨.
contextBridge.exposeInMainWorld("workbenchAPI", {
  pickFolder: () => ipcRenderer.invoke('viewer:pickFolder'),
  getInitialFolder: () => ipcRenderer.invoke('viewer:getInitialFolder'),
  writeFile: (folderPath, fileName, content) =>
    ipcRenderer.invoke('viewer:writeFile', folderPath, fileName, content),
  notifyModelSaved: (payload) =>
    ipcRenderer.invoke('viewer:notifyModelSaved', payload),
  // Studio (다른 PC) 가 자기 로컬 폴더에 저장한 _edit_posture.json / _edited.json 을
  // 서버 PC 의 userConnection 폴더로 업로드. 반환된 remotePath 를 그대로 runStabilityAnalysis 에 넘긴다.
  // payload = { fileName, content, artifactKind? }
  uploadEvaluationArtifact: (fileName, content, artifactKind) =>
    ipcRenderer.invoke('viewer:uploadEvaluationArtifact', { fileName, content, artifactKind }),
  runStabilityAnalysis: (posturePath) =>
    ipcRenderer.invoke('viewer:runStabilityAnalysis', posturePath),
  optimizeHoistPositions: (posturePath) =>
    ipcRenderer.invoke('viewer:optimizeHoistPositions', posturePath),
  // Studio "Unit 구조 해석 실행" → 백엔드 unit-structural endpoint 호출 + 폴링까지
  // main 이 처리. 진행 상황은 onUnitStructuralProgress() 로 stream.
  runUnitStructural: (opts) =>
    ipcRenderer.invoke('viewer:runUnitStructural', opts),
  // ModuleUnitStudio 해석 완료 후 3D 자동 캡처 + 표준 XLSX 검토 보고서 생성/저장.
  generateUnitLiftingReport: (opts) =>
    ipcRenderer.invoke('viewer:generateUnitLiftingReport', opts),
  onUnitStructuralProgress: (callback) => {
    const listener = (_, data) => callback(data);
    ipcRenderer.on('viewer:unit-structural-progress', listener);
    return () => ipcRenderer.removeListener('viewer:unit-structural-progress', listener);
  },
  // Plate Studio "구조해석 수행" → 백엔드 plate-structure endpoint 호출 + 폴링 + 결과 JSON 다운로드까지
  // main 이 일괄 처리. 진행 상황은 onPlateStructuralProgress() 로 stream.
  // payload = { bdfContent: string, fileName?: string }
  runPlateStructural: (opts) =>
    ipcRenderer.invoke('viewer:runPlateStructural', opts),
  onPlateStructuralProgress: (callback) => {
    const listener = (_, data) => callback(data);
    ipcRenderer.on('viewer:plate-structural-progress', listener);
    return () => ipcRenderer.removeListener('viewer:plate-structural-progress', listener);
  },
  // Studio "최종 모델 출력" → 워크벤치 백엔드 apply-edit-intent 자동 수행
  // → mainWindow Edit 탭 표시 → Studio 창 닫기 → { ok, error }
  finalizeEditedModel: (folderPath, request) =>
    ipcRenderer.invoke('viewer:finalizeEditedModel', { folderPath, request }),
  // MooringFittingStudio "구조 해석 수행" → 백엔드 mooring-fitting/solve(편집 반영 solvable BDF)
  // 호출 + 폴링 + 결과 JSON 다운로드까지 main 이 처리. 진행 상황은 onMooringStructuralProgress() 로 stream.
  // payload = { intents: Array }
  runMooringStructural: (opts) =>
    ipcRenderer.invoke('viewer:runMooringStructural', opts),
  // MooringFittingStudio "최종 BDF 출력" → 백엔드 apply-edit(편집 반영 BDF 생성) → 사용자 PC 저장
  // payload = { intents: Array }, 반환 = { ok, savedPath, summary } | { ok:false, canceled?, error }
  exportMooringBdf: (opts) =>
    ipcRenderer.invoke('viewer:exportMooringBdf', opts),
  // MooringFittingStudio Save 탭 "결과 OP2" → 사용자 PC 저장
  downloadMooringOp2: () =>
    ipcRenderer.invoke('viewer:downloadMooringOp2'),

  // Studio 가 찍은 보고서 그림(PNG base64)을 서버 out/figures_studio 에 저장
  saveMooringReportFigures: (opts) =>
    ipcRenderer.invoke('viewer:saveMooringReportFigures', opts),
  // MooringFittingStudio "보고서 생성" → 백엔드 report(강도검토 xlsx) → 사용자 PC 저장
  // payload = { useStudioFigures?, top?, yieldStrength?, gammaM?, hullNo?, dwgNo?, reportDate?, title?, fitting? }
  // 반환 = { ok, savedPath, pages, warnings, usedStudioFigures } | { ok:false, canceled?, error }
  generateMooringReport: (opts) =>
    ipcRenderer.invoke('viewer:generateMooringReport', opts),
  // 보고서 1단계 — 캡쳐 계획(report-plan) 생성 후 계획 내용을 돌려준다
  // payload = { top?, yieldStrength?, gammaM? }, 반환 = { ok, plan } | { ok:false, error }
  buildMooringReportPlan: (opts) =>
    ipcRenderer.invoke('viewer:buildMooringReportPlan', opts),
  // SidePassageStudio "Model 저장(Check Plate)" → 백엔드 checkplate-export(원본 BDF 양식 보존
  // + 셸/RBE2 추가) → 사용자 PC 저장. payload = { checkPlates: Array },
  // 반환 = { ok, savedPath, stats } | { ok:false, canceled?, error }
  exportSidePassageBdf: (opts) =>
    ipcRenderer.invoke('viewer:exportSidePassageBdf', opts),
  // ModuleUnitStudio "Save" → 편집 반영 최종 모델 JSON 업로드 → 백엔드 convert_json_to_bdf
  // → BDF 다운로드 → 사용자 PC 저장(대화상자). payload = { fileName, content }
  // 반환 = { ok, savedPath, stats } | { ok:false, canceled?, error }
  exportUnitBdf: (opts) =>
    ipcRenderer.invoke('viewer:exportUnitBdf', opts),
  // ModuleUnitStudio Analysis 탭 — 구조 해석에 들어가는 Wire 포함 BDF 저장.
  // payload = { stabilityPath, safetyFactor, analysisId? } (analysisId 가 있으면 그 해석이 실제로 푼 BDF)
  // 반환 = { ok, savedPath } | { ok:false, canceled?, error }
  downloadLiftingBdf: (opts) =>
    ipcRenderer.invoke('viewer:downloadLiftingBdf', opts),
  // ModuleUnitStudio Analysis·Save 탭 — 구조 해석 결과 OP2 저장. payload = { analysisId }
  downloadUnitOp2: (opts) =>
    ipcRenderer.invoke('viewer:downloadUnitOp2', opts),
  // ModuleUnitStudio Hoist 탭 — LogBook 에 있는 다른 Unit 의 권상 Wire 배치 찾기(보기 전용).
  // payload = { q?, hullNo?, limit?, offset?, mine? } → { ok, total, items } | { ok:false, error }
  searchLiftingReferences: (opts) =>
    ipcRenderer.invoke('viewer:searchLiftingRefs', opts),
  // 이 exe 가 지원하는 실적 기능 — mine = '내 모델' 조건, singleWindow = 실적 창 하나 재사용(1.7.9~), inlineResult = 같은 창 응력 보기(1.7.10~).
  // 옛 exe 에는 없다 → Studio 는 '내 모델' 탭을 막고 업데이트를 안내한다(옛 exe 는 mine 을 버려 전체가 나온다).
  liftingReferenceFeatures: { mine: true, singleWindow: true, inlineResult: true },
  // payload = { fileId } → { ok, item } (item.summary.planSegments 포함) | { ok:false, error }
  getLiftingReference: (opts) =>
    ipcRenderer.invoke('viewer:getLiftingRef', opts),
  // 실적과 함께 온 구조 해석 결과를 별도 Studio 창(읽기 전용 '실적 보기')으로 연다.
  // payload = { fileId, title?, hullNos? } → { ok } | { ok:false, error }
  openLiftingReferenceResult: (opts) =>
    ipcRenderer.invoke('viewer:openLiftingRefResult', opts),
  // 실적 결과를 지금 창 안에서 그리도록 결과·모델 JSON 을 받는다. payload = { fileId } → { ok, result, model, files }
  getLiftingReferenceResult: (opts) =>
    ipcRenderer.invoke('viewer:getLiftingRefResult', opts),
  // 이 창이 실적 보기 창이면 { fileId, name, title, hullNos, files, result }, 아니면 null
  getReferenceContext: () => ipcRenderer.invoke('viewer:getReferenceContext'),
  // Studio 사용자 설정 파일 — <userData>/viewer-settings/<viewerId>.json (설치 폴더 밖, 업데이트에도 남음)
  getStudioSettings: () => ipcRenderer.invoke('viewer:getStudioSettings'),
  setStudioSettings: (patch) => ipcRenderer.invoke('viewer:setStudioSettings', patch),
  onMooringStructuralProgress: (callback) => {
    const listener = (_, data) => callback(data);
    ipcRenderer.on('viewer:mooring-structural-progress', listener);
    return () => ipcRenderer.removeListener('viewer:mooring-structural-progress', listener);
  },
  // ModelBuilder Studio "해석 실행" → 백엔드 modelbuilder/solve(SPC1+FORCE+SUBCASE)
  // 호출 + 폴링 + 결과 JSON 다운로드까지 main 이 처리. 진행 상황은 onModelBuilderAnalysisProgress() 로 stream.
  // opts = { bcs:[{nodes,dof}], loads:[{nodes,fx,fy,fz}], loadCases:[{name,bc_ids,load_ids}] }
  runModelBuilderAnalysis: (opts) =>
    ipcRenderer.invoke('viewer:runModelBuilderSolve', opts),
  onModelBuilderAnalysisProgress: (callback) => {
    const listener = (_, data) => callback(data);
    ipcRenderer.on('viewer:modelbuilder-structural-progress', listener);
    return () => ipcRenderer.removeListener('viewer:modelbuilder-structural-progress', listener);
  },
});
