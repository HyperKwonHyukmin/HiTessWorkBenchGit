/// <summary>
/// 대시보드 및 전체 해석 앱의 메타데이터를 관리하는 전역 Context입니다.
/// (신규) 백그라운드 해석 작업을 추적하고 플로팅 위젯을 제공합니다.
/// (신규) Truss Assessment 페이지 이탈 시에도 상태를 유지하기 위한 글로벌 State를 추가했습니다.
/// </summary>
import React, { createContext, useState, useEffect, useContext, useCallback, useMemo, useRef } from 'react';
import { AppWindow, UploadCloud, PenTool, SlidersHorizontal, Wrench } from 'lucide-react';
import { useNavigation } from './NavigationContext';
import { useAuth } from './AuthContext';
import { usePreferences } from './PreferencesContext';
import { usePolling } from '../hooks/usePolling';
import { POLLING_POLICY } from '../hooks/pollingPolicy';
import {
  clearAppSettings,
  getAppBlock,
  getRegisteredAppsSnapshot,
  isAppBlockedFor,
  mergeAppSetting,
  refreshAppSettings,
  useAppSettings,
  useRegisteredApps,
} from '../hooks/useAppSettings';
import { mergeRegisteredApps } from '../utils/registeredApps';
import {
  GLOBAL_JOB_HISTORY_LIMIT,
  GLOBAL_JOB_VISIBLE_MS,
  findJobForMenu,
  globalPollErrorPatch,
  isTerminalJobStatus,
  pruneExpiredJobs,
  removeJobsForMenu,
  upsertGlobalJob,
} from '../utils/globalJobs';
import { freshEntryWorkspaces } from '../utils/modelBuilderWorkspaces';
import { gmuWorkspaceKit } from '../utils/gmuLiftingWorkspaces';

const RAW_ANALYSIS_DATA = [
  // ── File-Based Apps (signature: blue) ──────────── Active ──
  // ⚠️ 아이콘(UploadCloud)과 색(bg-blue-600)은 File 모드 전체가 공유하는 시그니처다.
  //    앱마다 다른 글리프·색으로 분화하지 말 것 — 모드 정체성을 나타내는 의도된 통일이다.
  // 태그에는 파일 형식(BDF·CSV·PDF…)을 넣지 않는다 — 카드의 Input/Output 칩이 이미 표시하고,
  // 검색도 inputFormats/outputFormats 를 인덱싱하므로 태그로 중복시킬 이유가 없다.
  // art: 카탈로그 카드 도면 띠의 선화(components/ui/cardArt.jsx). 없으면 분류 기본 그림을 쓴다 —
  //   분류 기본과 다른 그림이 필요한 앱에만 적는다.
  // series: 카테고리보다 한 단계 작은 묶음. 같은 대상을 이어서 다루는 앱들을 카탈로그에서
  //   붙여 보여주기 위한 것이다(Truss = 모델 생성 → 구조 평가). 값이 없으면 단독으로 놓인다.
  { mode: "File", category: "구조 모델", series: "Truss", title: "Truss Model Builder", art: "truss", description: "Truss 설계 정보를 활용하여 구조 해석 모델을 구축합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["트러스", "모델생성"], devStatus: "Active", contributor: "권혁민" },
  { mode: "File", category: "구조 모델", series: "Truss", title: "Truss Structural Assessment", art: "truss", description: "Truss BDF 모델을 업로드하여 구조적 안정성을 평가합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["트러스", "구조평가"], devStatus: "Active", contributor: "권혁민" },
  { mode: "File", category: "구조 모델", title: "HiTESS Model Builder", description: "CSV부터 Nastran 해석까지 FEM 파이프라인 전 과정을 단일 UI에서 관리합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["Nastran", "파이프라인"], devStatus: "Active", contributor: "권혁민" },
  { mode: "File", category: "배관", title: "HP-SCR 배관응력 해석", description: "배관 BDF를 업로드하여 열변형 계산 및 배관응력 해석(PSA · POR)을 수행합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["배관", "PSA", "POR"], devStatus: "Active", contributor: "김윤환" },
  // ── File-Based Apps (signature: blue) ─────────── Developing ──
  { mode: "File", category: "배관", title: "이중관 구조 연료배관 해석", description: "이중관 연료배관의 Inner Support 설계와 전체/선택 Load Case 배관응력 해석을 준비합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["이중관", "연료배관", "PSA"], devStatus: "Developing", contributor: "김윤환" },
  { mode: "File", category: "권상·의장", title: "Group & Module Unit 권상 구조 해석", description: "Group 및 Module Unit 권상 작업 시 발생하는 구조적 안전성을 사전에 검토합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["유닛", "블록", "국부강도"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "File", category: "권상·의장", title: "Truss Module Lifting", description: "Truss 글로벌 모델을 LV와 평면 영역으로 잘라 소모듈 권상 구조 해석을 진행합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["Truss", "소모듈", "권상", "Studio"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "File", category: "권상·의장", title: "Side Passage Assessment", description: "Side Passage BDF 모델을 검증하고 Studio 기반 권상 조건·Nastran 해석·결과 판정을 진행합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["Side Passage", "Studio", "권상"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "File", category: "권상·의장", title: "DrawingToAnalysis", art: "doc", description: "설계 도면(PDF)을 업로드하여 LUG 구조 해석 BDF 모델로 변환합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["도면", "LUG"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "File", category: "권상·의장", title: "Mooring Fitting Assessment", art: "weld", description: "Mooring Fitting / Winch 보강 구조의 CSV 2종을 입력받아 8단계 BDF 파이프라인을 자동 생성합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["Mooring", "Winch", "파이프라인"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "File", category: "운송", title: "Module Unit 해상 운송 구조 해석", description: "정반에 적재된 Module Unit의 해상 운송 하중에 대한 구조 안전성과 용접부 강도를 검토합니다.", icon: UploadCloud, color: "bg-blue-600", tags: ["유닛", "해상운송", "정반", "용접부"], devStatus: "Developing", contributor: "권혁민" },
  // ── Interactive Apps (signature: violet) ──────── Active ──
  { mode: "Interactive", category: "1D Beam", title: "Simple Beam Assessment", description: "단면 형상과 치수를 직접 입력하여 단순 보(Beam)의 응력 및 변위을 평가합니다.", icon: PenTool, color: "bg-violet-600", tags: ["1D요소", "굽힘응력", "실시간"], devStatus: "Active", contributor: "권혁민" },
  { mode: "Interactive", category: "Section", title: "Section Property Calculator", description: "단면 형상과 치수를 입력하여 단면 2차 모멘트(I), 단면계수(S), 회전반경(r) 등의 단면 특성값을 산출합니다.", icon: PenTool, color: "bg-violet-600", tags: ["단면", "특성값", "계산"], devStatus: "Active", contributor: "권혁민" },
  { mode: "Interactive", category: "Weld", title: "Block Weld Assessment", description: "블록 전도 방지 구속 용접양을 산출합니다.", icon: PenTool, color: "bg-violet-600", tags: ["Weld", "Block", "용접"], devStatus: "Active", contributor: "김한별" },
  { mode: "Interactive", category: "Lifting", title: "BCC Lifting Calculator", description: "면적 중심 기반 자세 안전성을 평가합니다.", icon: PenTool, color: "bg-violet-600", tags: ["Lifting", "BCC", "면적중심", "자세안정성"], devStatus: "Active", contributor: "권혁민" },
  // ── Interactive Apps (signature: violet) ──────── Developing ──
  { mode: "Interactive", category: "Plate", title: "Plate Structure Analysis", description: "Plate 구조 해석용 Studio를 실행하여 판 구조 모델링 및 해석 작업을 진행합니다.", icon: PenTool, color: "bg-violet-600", tags: ["Plate", "Studio", "구조해석"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "Interactive", category: "Tank", title: "Independent Tank Assessment", description: "의장 단독형 탱크 구조 평가를 수행합니다.", icon: PenTool, color: "bg-violet-600", tags: ["Tank", "구조평가", "외부 앱"], devStatus: "Developing", contributor: "김한별" },
  { mode: "Interactive", category: "Lifting", title: "Heavy Block Lifting Simulation", description: "소조블록 권상 러그를 자동 배치하고 구조강도를 평가합니다.", art: "weld", icon: PenTool, color: "bg-violet-600", tags: ["Lifting", "Block", "권상", "러그", "구조강도"], devStatus: "Active", contributor: "김한별" },
  // ── Parametric Apps (signature: emerald) ──────── Active ──
  { mode: "Parametric", category: "Davit", title: "Jib Rest Assessment", description: "Jib Rest 구조물의 1단/2단 파이프 설계 후보를 산출합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Jib Rest", "1단", "2단"], devStatus: "Active", contributor: "박준석" },
  { mode: "Parametric", category: "Davit", title: "Mast Post Assessment", description: "Post 높이와 플랫폼 하중을 입력하여 기준을 만족하는 최적 파이프 후보를 산출합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Post", "파이프선정"], devStatus: "Active", contributor: "박준석" },
  { mode: "Parametric", category: "Column", title: "Column Buckling Load Calculator", description: "AISC 기준 핀-핀 경계 조건의 강재 기둥 최대 허용 사용하중을 계산합니다. 동심·편심 하중 모두 지원.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["기둥", "좌굴", "AISC", "Secant"], devStatus: "Active", contributor: "김병훈" },
  { mode: "Parametric", category: "Fatigue", title: "Simplified Hole Fatigue Assessment", description: "Welded pipe penetration의 SCF 기반 피로 평가를 수행합니다. DNVGL-RP-C203 기준.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Fatigue", "DNVGL-RP-C203", "Welded Penetration", "SCF"], devStatus: "Active", contributor: "김윤환" },
  { mode: "Parametric", category: "Lug", title: "D Type Lug Assessment", description: "D-Type 러그의 브라켓 타입별 각도 케이스 강도와 Usage Factor를 계산합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Lug", "D-Type", "Usage Factor"], devStatus: "Active", contributor: "김연태" },
  { mode: "Parametric", category: "Carling", title: "Carling Free Calculator", description: "하중과 Hull Plate 조건을 입력하여 Carling 설치 필요 여부를 판정합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Carling", "Free", "Plate"], devStatus: "Active", contributor: "박준석" },
  { mode: "Parametric", category: "Carling", title: "Carling Design Optimization", description: "Carling H/T 범위를 탐색하여 기준을 만족하는 최소 중량 후보를 산출합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Carling", "Optimization", "Weight"], devStatus: "Active", contributor: "박준석" },
  { mode: "Parametric", category: "Chain Locker", title: "Chain Locker Assessment", description: "원형 Chain Locker 의 용적, 지름, 높이를 검사하고 벽과 바닥의 필요 판 두께를 계산합니다.", icon: SlidersHorizontal, color: "bg-emerald-600", tags: ["Chain Locker", "Scantling", "판 두께"], devStatus: "Developing", contributor: "신윤철" },
  // ── Productivity Apps (signature: amber) ──────── Active ──
  { mode: "Productivity", category: "BDF Tools", title: "BDF Scanner", description: "BDF 모델 파일의 유효성을 검증하고, 선택적으로 Nastran 해석 후 F06 결과를 요약합니다.", icon: Wrench, color: "bg-amber-500", tags: ["BDF", "유효성검증", "Nastran"], devStatus: "Active", contributor: "권혁민", relatedApps: ["F06 Parser", "HiTESS Model Builder"], transferOutputs: [{ key: 'f06', label: 'F06 파일', targetApp: 'F06 Parser' }] },
  { mode: "Productivity", category: "F06 Tools", title: "F06 Parser", description: "Nastran SOL 101 F06 파일에서 Displacement, SPC Force, CBAR/CBEAM/CROD 내력·응력을 추출하고 Subcase별 테이블로 조회합니다.", icon: Wrench, color: "bg-amber-500", tags: ["F06", "Nastran", "결과추출", "1D"], devStatus: "Active", contributor: "권혁민", relatedApps: ["BDF Scanner"], acceptsTransferFrom: ['BDF Scanner'] },
  { mode: "Productivity", category: "Hull Accel", title: "선급 Rule 기반 선체 가속도 Calculation", description: "Trim & Stability Booklet PDF를 업로드하여 선박 제원과 Loading Conditions를 추출하고 선급 Rule 기반 선체 가속도를 계산합니다.", icon: Wrench, color: "bg-amber-500", tags: ["선급", "가속도", "PDF", "Loading Conditions"], devStatus: "Active", contributor: "정병훈" },
  { mode: "Productivity", category: "Report", title: "PSA 평가보고서 자동화 프로그램", description: "LNG 연료배관 PSA 평가보고서에 들어갈 Line 목록, Process Condition, Displacement, Acceleration, Manifold Load 를 입력하고 Line 별 해석 결과 폴더를 정리합니다.", icon: Wrench, color: "bg-amber-500", tags: ["PSA", "배관응력", "보고서", "LNG"], devStatus: "Developing", contributor: "권혁민" },
  { mode: "Productivity", category: "Report", title: "Analysis Report Generator", description: "완료된 해석 이력을 선택하여 표준 계산서(XLSX)를 생성합니다.", icon: Wrench, color: "bg-amber-500", tags: ["계산서", "리포트", "XLSX"], devStatus: "Developing", contributor: "권혁민" },
];

const APP_REGISTRY_OVERRIDES = {
  "Truss Model Builder": {
    menuName: "Truss Analysis",
    programNames: ["TrussModelBuilder", "Truss Model Builder"],
    apiEndpoint: "/api/analysis/truss/request",
    supportsRerun: true,
    sampleFiles: [{ label: "Node/Member CSV 입력 포맷", guideTitle: "[파일] Truss Model Builder — CSV 입력 포맷" }],
  },
  "Truss Structural Assessment": {
    menuName: "Truss Structural Assessment",
    programNames: ["Truss Assessment", "Truss Structural Assessment"],
    apiEndpoint: "/api/analysis/assessment/request",
    supportsRerun: true,
    sampleFiles: [{ label: "BDF 입력 포맷", guideTitle: "[파일] Truss Structural Assessment — BDF 입력 포맷" }],
  },
  "HiTESS Model Builder": {
    menuName: "HiTESS Model Builder",
    // AmToModelBuilder = AM 연동 클라이언트(HiTessMB.exe)가 띄운 빌드 — Model Builder 사용량으로 함께 센다.
    programNames: ["HiTessModelBuilder", "ModelBuilderAnalysis", "AmToModelBuilder", "HiTESS Model Builder"],
    communityKey: "hitess-model-builder",
    apiEndpoint: "/api/analysis/modelflow/request",
    supportsRerun: true,
    relatedApps: ["BDF Scanner", "F06 Parser"],
    transferOutputs: [{ key: "bdf_path", label: "BDF 모델", targetApp: "BDF Scanner" }],
    sampleFiles: [{ label: "CSV 패키지 입력 포맷", guideTitle: "[파일] HiTESS Model Builder — CSV 입력 포맷" }],
  },
  "HP-SCR 배관응력 해석": {
    menuName: "HP-SCR 배관응력 해석",
    programNames: ["HP-SCR", "HP-SCR PSA", "HP-SCR POR"],
    apiEndpoint: "/api/analysis/hpscr/request",
    supportsRerun: true,
    sampleFiles: [{ label: "배관 BDF 입력 포맷", guideTitle: "[파일] HP-SCR 배관응력 해석 — BDF 입력 포맷" }],
  },
  "이중관 구조 연료배관 해석": {
    menuName: "이중관 구조 연료배관 해석",
    programNames: ["DoublePipeFuelLine", "이중관 구조 연료배관 해석"],
    sampleFiles: [{ label: "Inner Pipe Config JSON", guideTitle: "[파일] 이중관 구조 연료배관 해석 — 입력 포맷" }],
  },
  "Group & Module Unit 권상 구조 해석": {
    menuName: "Group & Module Unit 권상 구조 해석",
    programNames: ["GroupModuleUnit", "Group & Module Unit 권상 구조 해석"],
    apiEndpoint: "/api/analysis/groupmodule/request",
    supportsRerun: true,
    relatedApps: ["HiTESS Model Builder", "BDF Scanner"],
  },
  "Truss Module Lifting": {
    menuName: "Truss Module Lifting",
    // 입력 검증 = 이 앱 전용 접수(/trusslifting/request), 기록 program_name = TrussModuleLifting(2026-11-17).
    // Studio 의 자세안정성, 구조 해석은 GMU 와 같은 경로를 쓰고 부모 기록으로 이 앱을 구분한다.
    programNames: ["TrussModuleLifting", "Truss Module Lifting"],
    apiEndpoint: "/api/analysis/trusslifting/request",
    supportsRerun: false,
    relatedApps: ["Truss Structural Assessment", "Group & Module Unit 권상 구조 해석"],
  },
  "Module Unit 해상 운송 구조 해석": {
    menuName: "Module Unit 해상 운송 구조 해석",
    // 1~3단계 모두 DB program_name = "ModuleOceanMoving" 으로 기록된다
    //   (작업 폴더도 userConnection/{timestamp}_{사번}_ModuleOceanMoving/ 한 곳).
    //   검증 엔진만 GMU 것을 재사용할 뿐 접수 엔드포인트는 이 앱 전용이라
    //   GMU 와 프로그램명이 겹치지 않는다.
    programNames: ["ModuleOceanMoving", "ModuleOceanTransport", "Module Unit 해상 운송 구조 해석"],
    apiEndpoint: "/api/analysis/module-ocean-transport/request",
    supportsRerun: false,
    relatedApps: ["HiTESS Model Builder", "Group & Module Unit 권상 구조 해석"],
  },
  "Side Passage Assessment": {
    menuName: "Side Passage Assessment",
    programNames: ["SidePassage", "Side Passage Assessment"],
    apiEndpoint: "/api/analysis/groupmoduleunit/request",
    supportsRerun: true,
    relatedApps: ["BDF Scanner", "HiTESS Model Builder"],
  },
  "Mooring Fitting Assessment": {
    menuName: "Mooring Fitting Assessment",
    programNames: ["MooringFitting", "MooringFittingSolve", "Mooring Fitting Assessment"],
    apiEndpoint: "/api/analysis/mooring-fitting/request",
    supportsRerun: true,
  },
  "DrawingToAnalysis": {
    menuName: "DrawingToAnalysis",
    programNames: ["DrawingToAnalysis"],
    apiEndpoint: "/api/analysis/drawing-to-analysis/request",
    transferOutputs: [{ key: "bdf", label: "BDF 모델", targetApp: "BDF Scanner" }],
  },
  "Simple Beam Assessment": {
    menuName: "Simple Beam Assessment",
    programNames: ["Simple Beam Assessment", "Beam Analysis"],
    apiEndpoint: "/api/analysis/beam/request",
    supportsRerun: true,
    sampleFiles: [{ label: "Beam JSON 입력 포맷", guideTitle: "[대화형] Simple Beam Assessment — 입력 포맷" }],
  },
  "Section Property Calculator": {
    menuName: "Section Property Calculator",
    programNames: ["Section Property Calculator"],
    apiEndpoint: "/api/section-property/calculate",
  },
  "Plate Structure Analysis": {
    menuName: "Plate Structure Analysis",
    programNames: ["Plate Structure Analysis"],
  },
  "Independent Tank Assessment": {
    menuName: "Independent Tank Assessment",
    programNames: ["IndependentTank", "IndependentTankAssessment", "Independent Tank", "Independent Tank Assessment"],
  },
  // 외부 앱(별도 창) — 실행 시 WorkBench 프록시를 통해 외부 서버 앱을 띄운다.
  "Block Weld Assessment": {
    menuName: "Block Weld Assessment",
    programNames: ["BlockWeld", "BlockWeldAssessment", "Block Weld", "Block Weld Assessment"],
  },
  "Heavy Block Lifting Simulation": {
    menuName: "Heavy Block Lifting Simulation",
    programNames: ["Heavy Block Lifting Simulation"],
  },
  // 브라우저 안에서 전부 계산되는 대화형 앱 — 서버 API 없음.
  "BCC Lifting Calculator": {
    menuName: "BCC Lifting Calculator",
    programNames: ["BCC Lifting", "BCC Lifting Calculator"],
  },
  "Jib Rest Assessment": {
    menuName: "Jib Rest Assessment",
    programNames: ["Jib Rest Assessment", "Jib Rest Assessment (1단)", "Jib Rest Assessment (2단)"],
    apiEndpoint: "/api/davit/jib-rest-1dan",
  },
  "Mast Post Assessment": {
    menuName: "Mast Post Assessment",
    programNames: ["Mast Post Assessment"],
    apiEndpoint: "/api/davit/mast-post",
  },
  "Column Buckling Load Calculator": {
    menuName: "Column Buckling Load Calculator",
    programNames: ["Column Buckling Load Calculator"],
    apiEndpoint: "/api/column-buckling/calculate",
  },
  "Simplified Hole Fatigue Assessment": {
    menuName: "Simplified Hole Fatigue Assessment",
    programNames: ["Simplified Hole Fatigue Assessment"],
  },
  "D Type Lug Assessment": {
    menuName: "D Type Lug Assessment",
    programNames: ["D Type Lug Assessment"],
    apiEndpoint: "/api/d-type-lug/calculate",
  },
  "Chain Locker Assessment": {
    menuName: "Chain Locker Assessment",
    programNames: ["Chain Locker Assessment"],
    apiEndpoint: "/api/chain-locker/calculate",
  },
  "Carling Free Calculator": {
    menuName: "Carling Free Calculator",
    programNames: ["Carling Free Calculator"],
  },
  "Carling Design Optimization": {
    menuName: "Carling Design Optimization",
    programNames: ["Carling Design Optimization"],
  },
  "BDF Scanner": {
    menuName: "BDF Scanner",
    programNames: ["BDF Scanner"],
    apiEndpoint: "/api/analysis/bdfscanner/request",
    supportsRerun: true,
    relatedApps: ["HiTESS Model Builder", "F06 Parser"],
    transferOutputs: [{ key: "f06", label: "F06 파일", targetApp: "F06 Parser" }],
    sampleFiles: [{ label: "BDF 검증 예제", guideTitle: "[생산성] BDF Scanner — 입력 포맷" }],
  },
  "F06 Parser": {
    menuName: "F06 Parser",
    programNames: ["F06 Parser"],
    apiEndpoint: "/api/analysis/f06parser/request",
    supportsRerun: true,
    relatedApps: ["BDF Scanner", "HiTESS Model Builder"],
    acceptsTransferFrom: ["BDF Scanner"],
    sampleFiles: [{ label: "F06 결과 예제", guideTitle: "[생산성] F06 Parser — 입력 포맷" }],
  },
  "선급 Rule 기반 선체 가속도 Calculation": {
    menuName: "선급 Rule 기반 선체 가속도 Calculation",
    programNames: ["HullAcceleration", "선급 Rule 기반 선체 가속도 Calculation"],
    apiEndpoint: "/api/analysis/hullacceleration/request",
    supportsRerun: true,
  },
  "PSA 평가보고서 자동화 프로그램": {
    menuName: "PSA 평가보고서 자동화 프로그램",
    // 백엔드 기록 program_name = PsaReport(routers/psa_report.py PROGRAM_NAME)
    programNames: ["PsaReport", "PSA 평가보고서 자동화 프로그램"],
  },
  "Analysis Report Generator": {
    menuName: "Analysis Report Generator",
    programNames: ["Analysis Report Generator"],
  },
};

// 카탈로그/검색/재실행 UI가 설명 문구를 추측하지 않고 사용하는 명시적 I/O 계약.
// 실제 앱 계약이 바뀌면 이 레지스트리만 함께 갱신한다.
const APP_CAPABILITY_METADATA = {
  "Truss Model Builder": { inputFormats: ["CSV ×2"], outputFormats: ["BDF"], workflow: "File" },
  "Truss Structural Assessment": { inputFormats: ["BDF"], outputFormats: ["JSON", "XLSX", "3D"], workflow: "File" },
  "HiTESS Model Builder": { inputFormats: ["CSV ×1–3"], outputFormats: ["BDF", "JSON", "F06"], workflow: "Pipeline" },
  "HP-SCR 배관응력 해석": { inputFormats: ["BDF"], outputFormats: ["XLSX", "3D"], workflow: "File" },
  "이중관 구조 연료배관 해석": { inputFormats: ["CSV", "JSON"], outputFormats: ["BDF", "XLSX"], workflow: "Pipeline" },
  "Group & Module Unit 권상 구조 해석": { inputFormats: ["BDF"], outputFormats: ["BDF", "F06", "JSON"], workflow: "Pipeline" },
  "Side Passage Assessment": { inputFormats: ["BDF"], outputFormats: ["BDF", "F06", "JSON"], workflow: "Pipeline" },
  "Module Unit 해상 운송 구조 해석": { inputFormats: ["BDF"], outputFormats: ["BDF", "F06", "JSON"], workflow: "Pipeline" },
  "DrawingToAnalysis": { inputFormats: ["PDF", "Image"], outputFormats: ["BDF", "JSON"], workflow: "Pipeline" },
  "Mooring Fitting Assessment": { inputFormats: ["CSV ×2"], outputFormats: ["BDF", "JSON", "XLSX"], workflow: "Pipeline" },
  "Simple Beam Assessment": { inputFormats: ["Direct input", "JSON"], outputFormats: ["Chart", "JSON"], workflow: "Interactive" },
  "Section Property Calculator": { inputFormats: ["Direct input"], outputFormats: ["Table", "JSON"], workflow: "Interactive" },
  "Block Weld Assessment": { inputFormats: ["Direct input"], outputFormats: ["Assessment"], workflow: "External" },
  "Plate Structure Analysis": { inputFormats: ["Direct input"], outputFormats: ["BDF", "Result"], workflow: "Studio" },
  "Independent Tank Assessment": { inputFormats: ["Direct input"], outputFormats: ["Assessment"], workflow: "External" },
  "Heavy Block Lifting Simulation": { inputFormats: ["Direct input"], outputFormats: ["Assessment"], workflow: "External" },
  "BCC Lifting Calculator": { inputFormats: ["Image (Ctrl+V)"], outputFormats: ["PNG"], workflow: "Interactive" },
  "Jib Rest Assessment": { inputFormats: ["Direct input"], outputFormats: ["Candidate table", "JSON"], workflow: "Parametric" },
  "Mast Post Assessment": { inputFormats: ["Direct input"], outputFormats: ["Candidate table", "JSON"], workflow: "Parametric" },
  "Column Buckling Load Calculator": { inputFormats: ["Direct input"], outputFormats: ["Assessment", "JSON"], workflow: "Parametric" },
  "Simplified Hole Fatigue Assessment": { inputFormats: ["Direct input"], outputFormats: ["Assessment", "JSON"], workflow: "Parametric" },
  "D Type Lug Assessment": { inputFormats: ["Direct input"], outputFormats: ["Assessment", "JSON"], workflow: "Parametric" },
  "Chain Locker Assessment": { inputFormats: ["Direct input"], outputFormats: ["Assessment", "JSON"], workflow: "Parametric" },
  "Carling Free Calculator": { inputFormats: ["Direct input"], outputFormats: ["Assessment"], workflow: "Parametric" },
  "Carling Design Optimization": { inputFormats: ["Direct input"], outputFormats: ["Candidate table"], workflow: "Parametric" },
  "BDF Scanner": { inputFormats: ["BDF"], outputFormats: ["Validation", "F06"], workflow: "File" },
  "F06 Parser": { inputFormats: ["F06"], outputFormats: ["Table", "CSV"], workflow: "File" },
  "선급 Rule 기반 선체 가속도 Calculation": { inputFormats: ["PDF"], outputFormats: ["JSON", "CSV", "TXT"], workflow: "Pipeline" },
  "PSA 평가보고서 자동화 프로그램": { inputFormats: ["Direct input", "Folder"], outputFormats: ["JSON"], workflow: "Productivity" },
  "Analysis Report Generator": { inputFormats: ["해석 이력"], outputFormats: ["XLSX"], workflow: "Productivity" },
};

export const ANALYSIS_DATA = Object.freeze(RAW_ANALYSIS_DATA.map(app => Object.freeze({
  ...app,
  menuName: app.title,
  programNames: [app.title],
  ...(APP_CAPABILITY_METADATA[app.title] ?? { inputFormats: [], outputFormats: [], workflow: app.mode }),
  ...(APP_REGISTRY_OVERRIDES[app.title] ?? {}),
  // App.jsx renderPage 에 실제 페이지가 등록된 앱만 override 를 가진다 → 진입 가능 여부 판별 플래그
  hasPage: Object.prototype.hasOwnProperty.call(APP_REGISTRY_OVERRIDES, app.title),
})));

/**
 * 코드 앱 + App Settings 에서 등록한 외부 앱(관리자 오버라이드 적용 전).
 * 이름으로 앱을 찾는 곳은 ANALYSIS_DATA 대신 이것을 써야 등록 앱도 찾는다.
 */
export const getCatalogueBaseApps = () =>
  mergeRegisteredApps(ANALYSIS_DATA, getRegisteredAppsSnapshot(), AppWindow);

/** 메뉴 이름(또는 제목)으로 카탈로그 앱을 찾는다(등록 외부 앱 포함). */
export const findCatalogueAppByMenu = (menu) =>
  getCatalogueBaseApps().find(item => getAppMenuName(item.title) === menu || item.title === menu);

const normalizeProgramName = (value) =>
  String(value ?? '').toLowerCase().replace(/[^a-z0-9가-힣]/g, '');

export const findAppByAnyName = (value) => {
  const normalizedValue = normalizeProgramName(value);
  return getCatalogueBaseApps().find(item =>
    item.title === value ||
    item.menuName === value ||
    item.programNames?.includes(value) ||
    normalizeProgramName(item.title) === normalizedValue ||
    normalizeProgramName(item.menuName) === normalizedValue ||
    item.programNames?.some(name => normalizeProgramName(name) === normalizedValue)
  );
};

export const getAppMenuName = (value) => {
  const app = findAppByAnyName(value);
  return app?.menuName ?? value;
};

const getAppStateKey = (value) => {
  const app = findAppByAnyName(value);
  return app?.title ?? value;
};

export const findAppByProgramName = (programName) => {
  const normalizedProgramName = normalizeProgramName(programName);
  return getCatalogueBaseApps().find(app =>
    app.programNames?.includes(programName) ||
    app.programNames?.some(name => normalizeProgramName(name) === normalizedProgramName)
  );
};

// program_name(내부 코드키, 예: "GroupModuleUnit")을 사용자가 읽는 앱 타이틀
// (예: "Group & Module Unit 권상 구조 해석")로 변환한다. 매칭 실패 시 원본 유지.
// ⚠ 표시(display) 전용 — program_name 기반 로직/분기에는 사용하지 말 것.
export const getDisplayProgramName = (programName) =>
  findAppByProgramName(programName)?.title || programName;

const DashboardContext = createContext();
const FavoritesContext = createContext();
const GlobalJobContext = createContext();
const AnalysisPageStateContext = createContext();
const FAVORITES_KEY = 'favorites';
// Job Center 목록은 sessionStorage 에 둔다 — 앱을 껐다 켜면 비워지고(요구사항),
// 실수로 새로고침한 경우에는 살아남는다. 보관 한도·만료 시간은 utils/globalJobs 가 정의한다.
const GLOBAL_JOBS_KEY = 'hitess_global_jobs';
const ANALYSIS_MENU_FRESH_ENTRY_KEY = 'workbench:analysis-menu-fresh-entry';
const ANALYSIS_MENU_RESUME_ENTRY_KEY = 'workbench:analysis-menu-resume-entry';
const MENU_ENTRY_MAX_AGE_MS = 5000;
// 관리자가 App 상태를 바꾼 것을 다른 사용자 화면이 따라잡는 주기.
const APP_SETTINGS_POLL_MS = 60 * 1000;
const ANALYSIS_ROUTE_MENUS = new Set(
  ANALYSIS_DATA
    .filter(app => app.hasPage)
    .map(app => getAppMenuName(app.title))
);
const INITIAL_ASSESSMENT_PAGE_STATE = {
  bdfFile: null,
  nodes: {},
  elements: [],
  nodeTableData: [],
  elemTableData: [],
  logs: [],
  detailedLogs: [],
  isRunning: false,
  progress: 0,
  statusMessage: '',
  activeTab: '3d',
  currentJobId: null,
  resultJsonData: null,
  activeResultCase: null,
  projectData: null,
};

function readLocalFavorites() {
  try {
    const stored = localStorage.getItem(FAVORITES_KEY);
    const parsed = stored ? JSON.parse(stored) : [];
    return Array.isArray(parsed) ? parsed.filter(item => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

function writeLocalFavorites(next) {
  try {
    localStorage.setItem(FAVORITES_KEY, JSON.stringify(next));
  } catch {
    // localStorage 접근이 막힌 환경에서는 Electron preferences 저장만 사용합니다.
  }
}

function readPersistedGlobalJobs() {
  try {
    // 예전에는 localStorage 에 저장해 앱을 재시작해도 목록이 남았다. 이제 세션 단위로
    // 관리하므로, 남아 있는 옛 기록은 한 번 지우고 넘어간다.
    localStorage.removeItem(GLOBAL_JOBS_KEY);
  } catch {
    // 저장소 접근이 막힌 환경에서는 무시한다.
  }
  try {
    const parsed = JSON.parse(sessionStorage.getItem(GLOBAL_JOBS_KEY) || '[]');
    if (!Array.isArray(parsed)) return [];
    const restored = parsed
      .filter(job => job?.jobId && job?.menu)
      .map(job => {
        const firstShownAt = Number(job.firstShownAt || 0);
        return {
          ...job,
          firstShownAt,
          expiresAt: firstShownAt ? Number(job.expiresAt || firstShownAt + GLOBAL_JOB_VISIBLE_MS) : null,
          displayName: job.displayName || job.menu,
          stateKey: getAppStateKey(job.stateKey || job.menu),
          menu: job.routeMenu || getAppMenuName(job.menu),
        };
      });
    return pruneExpiredJobs(restored, Date.now()).slice(0, GLOBAL_JOB_HISTORY_LIMIT);
  } catch {
    return [];
  }
}

function writePersistedGlobalJobs(jobs) {
  try {
    sessionStorage.setItem(GLOBAL_JOBS_KEY, JSON.stringify(jobs.slice(0, GLOBAL_JOB_HISTORY_LIMIT)));
  } catch {
    // ignore storage failures
  }
}

async function writeElectronFavorites(next) {
  if (!window.electron?.invoke) return;
  try {
    await window.electron.invoke('preferences:set', { favorites: next });
  } catch (e) {
    console.warn('[preferences] favorites save failed:', e);
  }
}

export function DashboardProvider({ children }) {
  const { currentMenu } = useNavigation();
  const { isAuthenticated } = useAuth();
  const { prefs: serverPrefs, hydration, updatePrefs } = usePreferences();
  // 서버 하이드레이션이 온 뒤에는 Electron 마운트 effect 가 값을 덮어쓰지 않도록 잠근다.
  const serverHydratedRef = useRef(false);
  const [favorites, setFavorites] = useState(() => readLocalFavorites());

  // 관리자가 지정한 App 오버라이드(서비스 상태·점검 안내·설명 등)를 받아 둔다.
  // 로그아웃하면 비워 코드 기본값으로 되돌린다.
  useEffect(() => {
    if (!isAuthenticated) {
      clearAppSettings();
      return undefined;
    }
    let cancelled = false;
    refreshAppSettings().then(() => {
      if (cancelled) return;
    });
    // 다른 관리자가 상태를 바꿨을 수 있으므로 주기적으로 다시 확인한다.
    const timer = setInterval(refreshAppSettings, APP_SETTINGS_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [isAuthenticated]);

  useEffect(() => {
    let cancelled = false;

    const loadFavorites = async () => {
      if (!window.electron?.invoke) return;
      // 서버 하이드레이션이 이미 왔으면 Electron 값을 쓰지 않는다(사번 구분 없음 → 앞 사람 값이
      // 새 사번의 서버 실효값을 덮어쓰는 사고 방지, spec D4).
      if (serverHydratedRef.current) return;

      try {
        const result = await window.electron.invoke('preferences:get');
        if (cancelled || !result?.ok) return;

        const preferences = result.preferences || {};
        const hasStoredFavorites = Object.prototype.hasOwnProperty.call(preferences, 'favorites');
        const electronFavorites = Array.isArray(preferences.favorites)
          ? preferences.favorites.filter(item => typeof item === 'string')
          : [];

        if (hasStoredFavorites) {
          setFavorites(electronFavorites);
          writeLocalFavorites(electronFavorites);
          return;
        }

        const localFavorites = readLocalFavorites();
        if (localFavorites.length > 0) {
          setFavorites(localFavorites);
          await writeElectronFavorites(localFavorites);
        }
      } catch (e) {
        console.warn('[preferences] favorites load failed:', e);
      }
    };

    loadFavorites();
    return () => {
      cancelled = true;
    };
  }, []);

  // PreferencesContext 의 서버 pull 이 끝날 때마다 즐겨찾기를 3곳(state · localStorage · Electron)에
  // 반영한다. hydration === 0 (아직 안 왔음) 이면 아무것도 하지 않는다.
  useEffect(() => {
    if (hydration === 0) return;
    serverHydratedRef.current = true;
    const next = Array.isArray(serverPrefs.favorites)
      ? serverPrefs.favorites.filter(x => typeof x === 'string')
      : [];
    setFavorites(next);
    writeLocalFavorites(next);
    writeElectronFavorites(next);
  }, [hydration, serverPrefs.favorites]);

  // =========================================================
  // [핵심 추가] Truss Assessment 페이지의 상태를 전역으로 보존
  // =========================================================
  const [assessmentPageState, setAssessmentPageState] = useState(INITIAL_ASSESSMENT_PAGE_STATE);

  const [modelBuilderPageState, setModelBuilderPageState] = useState(null);
  // GMU 권상 작업 탭 저장소(utils/gmuLiftingWorkspaces). 예전 analysisPageStates[GMU] 단일 상태를 대신한다.
  const [gmuLiftingPageState, setGmuLiftingPageState] = useState(null);
  const [analysisPageStates, setAnalysisPageStates] = useState({});
  const setAnalysisPageState = useCallback((menuName, updater) => {
    if (!menuName) return;
    setAnalysisPageStates(prev => {
      const current = prev[menuName] || {};
      const next = typeof updater === 'function' ? updater(current) : updater;
      return { ...prev, [menuName]: { ...current, ...(next || {}) } };
    });
  }, []);
  const clearAnalysisPageState = useCallback((menuName) => {
    if (!menuName) return;
    setAnalysisPageStates(prev => {
      const next = { ...prev };
      delete next[menuName];
      return next;
    });
  }, []);

  // 프로그램 간 연계: 다른 앱에서 GMU/Side Passage로 BDF를 전달할 때 사용
  const [gmuHandoff, setGmuHandoff]   = useState(null); // { bdfServerPath, sourceApp }
  const clearGmuHandoff = useCallback(() => setGmuHandoff(null), []);
  const [sidePassageHandoff, setSidePassageHandoff] = useState(null); // { bdfServerPath, sourceApp }
  const clearSidePassageHandoff = useCallback(() => setSidePassageHandoff(null), []);

  // 프로그램 간 연계: Carling Free Calculator → Design Optimization 입력 이관
  const [carlingHandoff, setCarlingHandoff] = useState(null); // { load, hull, material }
  const clearCarlingHandoff = useCallback(() => setCarlingHandoff(null), []);

  const [pendingJobTransfer, setPendingJobTransferRaw] = useState(null);
  const setPendingJobTransfer = useCallback((payload) => setPendingJobTransferRaw(payload), []);
  const clearPendingJobTransfer = useCallback(() => setPendingJobTransferRaw(null), []);

  const [globalJobs, setGlobalJobs] = useState(() => (
    isAuthenticated ? readPersistedGlobalJobs() : []
  ));
  // ⚠ globalJob 은 '가장 최근 해석' 1개일 뿐이다. 해석 페이지는 이 값이 아니라
  //   getJobForMenu(자기 메뉴) 로 자기 App 의 해석을 찾아야 한다. 여러 App 을 오가며
  //   해석하면 첫 항목이 다른 App 의 것이라 복원에 실패한다.
  const globalJob = globalJobs[0] || null;
  // slot = 작업 탭 id(Model Builder). 주면 그 탭의 해석만 찾는다.
  const getJobForMenu = useCallback(
    (menuName, slot) => findJobForMenu(globalJobs, getAppMenuName(menuName), slot),
    [globalJobs],
  );
  const handledFreshEntryRef = useRef({ menu: null, at: 0 });

  const resetAnalysisEntryState = useCallback((menuName) => {
    if (!ANALYSIS_ROUTE_MENUS.has(menuName)) return;
    const stateKey = getAppStateKey(menuName);
    setAnalysisPageStates(prev => {
      if (!Object.prototype.hasOwnProperty.call(prev, stateKey)) return prev;
      const next = { ...prev };
      delete next[stateKey];
      return next;
    });
    if (menuName === 'Truss Structural Assessment') {
      setAssessmentPageState(INITIAL_ASSESSMENT_PAGE_STATE);
    }
    if (menuName === 'HiTESS Model Builder') {
      // 작업 탭은 지우지 않는다 — 진행 중·결과 있는 탭은 남기고 빈 탭 하나를 열어 그리로 간다.
      // (메뉴를 다시 눌렀다고 다른 모델의 작업이 사라지면 안 된다. utils/modelBuilderWorkspaces)
      setModelBuilderPageState(prev => freshEntryWorkspaces(prev));
    }
    if (menuName === 'Group & Module Unit 권상 구조 해석') {
      setGmuLiftingPageState(prev => gmuWorkspaceKit.freshEntry(prev));
    }
    // 화면 상태만 초기화하고 Job Center 기록은 건드리지 않는다. 사이드 메뉴로 다시 들어와도
    // 서버에서 돌고 있는 해석의 추적이 끊기면 안 되고, 완료 기록도 30분 동안은 남아야 한다.
    // (새 해석을 시작하면 upsertGlobalJob 이 App 당 1개 규칙에 따라 알아서 교체한다.)
  }, []);

  const isFreshNavigationResume = useCallback((menuName) => {
    try {
      const parsed = JSON.parse(sessionStorage.getItem(ANALYSIS_MENU_RESUME_ENTRY_KEY) || 'null');
      return parsed?.menu === menuName && Date.now() - Number(parsed.at || 0) <= MENU_ENTRY_MAX_AGE_MS;
    } catch {
      return false;
    }
  }, []);

  useEffect(() => {
    const handleFreshEntry = (event) => {
      const menu = event.detail?.menu;
      if (!ANALYSIS_ROUTE_MENUS.has(menu)) return;
      resetAnalysisEntryState(menu);
    };

    window.addEventListener('workbench:analysis-fresh-entry', handleFreshEntry);
    return () => window.removeEventListener('workbench:analysis-fresh-entry', handleFreshEntry);
  }, [resetAnalysisEntryState]);

  useEffect(() => {
    if (!isAuthenticated || !ANALYSIS_ROUTE_MENUS.has(currentMenu)) return;
    if (isFreshNavigationResume(currentMenu)) return;

    const now = Date.now();
    if (
      handledFreshEntryRef.current.menu === currentMenu &&
      now - handledFreshEntryRef.current.at < 250
    ) {
      return;
    }
    handledFreshEntryRef.current = { menu: currentMenu, at: now };

    sessionStorage.setItem(ANALYSIS_MENU_FRESH_ENTRY_KEY, JSON.stringify({ menu: currentMenu, at: now }));
    resetAnalysisEntryState(currentMenu);
    window.dispatchEvent(new CustomEvent('workbench:analysis-fresh-entry', { detail: { menu: currentMenu } }));
  }, [currentMenu, isAuthenticated, isFreshNavigationResume, resetAnalysisEntryState]);

  const patchGlobalJob = useCallback((jobId, patch) => {
    setGlobalJobs(prev => prev.map(job => {
      if (job.jobId !== jobId) return job;
      const now = Date.now();
      const patchedStatus = patch?.status ?? job.status;
      const isTerminal = isTerminalJobStatus(patchedStatus);
      const nextJob = {
        ...job,
        ...patch,
        updatedAt: now,
        ...(isTerminal && !job.completedAt ? {
          completedAt: now,
          firstShownAt: job.firstShownAt || now,
          expiresAt: now + GLOBAL_JOB_VISIBLE_MS,
        } : {}),
      };
      const pageStateKey = getAppStateKey(nextJob.stateKey || nextJob.menu);
      if (pageStateKey) {
        setAnalysisPageStates(pagePrev => {
          const current = pagePrev[pageStateKey] || {};
          const isRunning = !isTerminalJobStatus(nextJob.status);
          const isSuccess = nextJob.status === 'Success';
          // Cancelled(사용자 중단)도 '결과 없이 끝난 작업'이라 errorData 로 보존한다.
          // 그래야 페이지로 돌아왔을 때 진행 중 스피너가 아니라 중단 사유가 복원된다.
          const isFailure = nextJob.status === 'Failed'
            || nextJob.status === 'Interrupted'
            || nextJob.status === 'Cancelled';
          return {
            ...pagePrev,
            [pageStateKey]: {
              ...current,
              job: {
                ...(current.job || {}),
                jobId: nextJob.jobId,
                status: nextJob.status ?? current.job?.status,
                isRunning,
                progress: nextJob.progress ?? current.job?.progress ?? 0,
                statusMessage: nextJob.message ?? current.job?.statusMessage ?? '',
                logs: current.job?.logs || [],
                completeData: isSuccess ? nextJob : current.job?.completeData,
                errorData: isFailure ? nextJob : current.job?.errorData,
                resultRestored: isRunning ? false : current.job?.resultRestored ?? false,
              },
              recoveredFromGlobalJob: true,
            },
          };
        });
      }
      return nextJob;
    }));
  }, []);

  const clearGlobalJob = useCallback((jobId = null) => {
    setGlobalJobs(prev => jobId ? prev.filter(job => job.jobId !== jobId) : []);
  }, []);

  // 페이지 '초기화'용 — 그 App 의 기록만 지운다. 무인자 clearGlobalJob() 은 목록 전체를
  // 비우므로, 한 페이지를 초기화하려다 다른 App 의 진행 중인 해석까지 날아간다.
  const clearGlobalJobForMenu = useCallback((menuName, slot) => {
    const routeMenu = getAppMenuName(menuName);
    setGlobalJobs(prev => removeJobsForMenu(prev, routeMenu, slot));
  }, []);

  // options.slot  = 작업 탭 id. 같은 App 이라도 탭이 다르면 기록을 따로 둔다(Model Builder).
  // options.label = Job Center 카드에 App 이름 뒤로 붙일 작업 이름(예: 구조 CSV 파일명).
  const startGlobalJob = useCallback((jobId, menuName, options = {}) => {
    if (!jobId) return;
    const routeMenu = getAppMenuName(menuName);
    const stateKey = getAppStateKey(menuName);
    const now = Date.now();
    const nextJob = {
      jobId,
      menu: routeMenu,
      stateKey,
      ...(options.slot ? { slot: options.slot } : {}),
      displayName: options.label ? `${menuName} · ${options.label}` : menuName,
      status: 'Running',
      progress: 0,
      message: '서버에 작업을 요청하는 중...',
      startedAt: now,
      updatedAt: now,
      firstShownAt: null,
      expiresAt: null,
    };
    // 같은 App 에서 새 해석을 시작하면 이전 기록을 교체한다(App 당 1개).
    setGlobalJobs(prev => upsertGlobalJob(prev, nextJob));
    setAnalysisPageState(stateKey, current => ({
      ...current,
      job: {
        jobId,
        status: 'Running',
        isRunning: true,
        progress: 0,
        statusMessage: '서버에 작업을 요청하는 중...',
        logs: current.job?.logs || [],
        completeData: null,
        errorData: null,
        resultRestored: false,
      },
      recoveredFromGlobalJob: true,
    }));
  }, [setAnalysisPageState]);

  useEffect(() => {
    if (!isAuthenticated) {
      setGlobalJobs(prev => prev.length > 0 ? [] : prev);
      writePersistedGlobalJobs([]);
      return;
    }
    writePersistedGlobalJobs(globalJobs);
  }, [globalJobs, isAuthenticated]);

  // 완료된 해석은 그 App 페이지에 들어가도 목록에서 지우지 않는다. 30분이 지나거나
  // 사용자가 휴지통으로 닫을 때까지 남겨 두는 것이 Job Center 의 보관 정책이다.

  useEffect(() => {
    if (!isAuthenticated || globalJobs.length === 0) return;

    const clearExpiredJobs = () => {
      setGlobalJobs(prev => pruneExpiredJobs(prev, Date.now()));
    };

    clearExpiredJobs();
    const expiringAt = globalJobs
      .map(job => job.expiresAt)
      .filter(Boolean)
      .sort((a, b) => a - b)[0];

    if (!expiringAt) return undefined;

    const timer = setTimeout(clearExpiredJobs, Math.max(0, expiringAt - Date.now()));
    return () => clearTimeout(timer);
  }, [globalJobs, isAuthenticated]);

  // StrictMode 의 updater 이중 호출로 PUT 이 두 번 나가지 않도록, 현재값은 ref 로 읽어
  // setFavorites 바깥에서 next 를 계산한다(spec §5.3).
  // ⚠ 동기화는 effect 가 아니라 렌더 중에 한다 — effect 는 paint 뒤에 돌아서 연속 토글이
  //   직전 변경을 놓친다(PreferencesContext 의 prefsRef 와 같은 관례).
  const favoritesRef = useRef(favorites);
  favoritesRef.current = favorites;

  const toggleFavorite = useCallback((title) => {
    if (!title) return;
    const current = favoritesRef.current;
    const next = current.includes(title)
      ? current.filter(t => t !== title)
      : [...current, title];
    setFavorites(next);
    writeLocalFavorites(next);
    writeElectronFavorites(next);
    updatePrefs({ favorites: next });
  }, [updatePrefs]);

  const reorderFavorite = useCallback((activeTitle, overTitle) => {
    if (!activeTitle || !overTitle || activeTitle === overTitle) return;
    const current = favoritesRef.current;
    const fromIndex = current.indexOf(activeTitle);
    const toIndex = current.indexOf(overTitle);
    if (fromIndex < 0 || toIndex < 0) return;
    const next = [...current];
    const [movedFavorite] = next.splice(fromIndex, 1);
    next.splice(toIndex, 0, movedFavorite);
    setFavorites(next);
    writeLocalFavorites(next);
    writeElectronFavorites(next);
    updatePrefs({ favorites: next });
  }, [updatePrefs]);

  const clearFavorites = useCallback(() => {
    setFavorites([]);
    writeLocalFavorites([]);
    writeElectronFavorites([]);
    updatePrefs({ favorites: [] });
  }, [updatePrefs]);

  const contextValue = useMemo(() => ({
    favorites, toggleFavorite, reorderFavorite, clearFavorites,
    globalJob, globalJobs, getJobForMenu, startGlobalJob, clearGlobalJob, clearGlobalJobForMenu,
    assessmentPageState, setAssessmentPageState,
    modelBuilderPageState, setModelBuilderPageState,
    gmuLiftingPageState, setGmuLiftingPageState,
    analysisPageStates, setAnalysisPageState, clearAnalysisPageState,
    gmuHandoff, setGmuHandoff, clearGmuHandoff,
    sidePassageHandoff, setSidePassageHandoff, clearSidePassageHandoff,
    carlingHandoff, setCarlingHandoff, clearCarlingHandoff,
    pendingJobTransfer, setPendingJobTransfer, clearPendingJobTransfer
  }), [
    favorites, toggleFavorite, reorderFavorite, clearFavorites,
    globalJob, globalJobs, getJobForMenu, startGlobalJob, clearGlobalJob, clearGlobalJobForMenu,
    assessmentPageState,
    modelBuilderPageState,
    gmuLiftingPageState,
    analysisPageStates, setAnalysisPageState, clearAnalysisPageState,
    gmuHandoff, clearGmuHandoff,
    sidePassageHandoff, clearSidePassageHandoff,
    carlingHandoff, clearCarlingHandoff,
    pendingJobTransfer, setPendingJobTransfer, clearPendingJobTransfer
  ]);

  const favoritesValue = useMemo(() => ({
    favorites,
    toggleFavorite,
    reorderFavorite,
    clearFavorites,
  }), [favorites, toggleFavorite, reorderFavorite, clearFavorites]);

  const globalJobValue = useMemo(() => ({
    globalJob,
    globalJobs,
    getJobForMenu,
    startGlobalJob,
    clearGlobalJob,
    clearGlobalJobForMenu,
  }), [clearGlobalJob, clearGlobalJobForMenu, getJobForMenu, globalJob, globalJobs, startGlobalJob]);

  const analysisPageStateValue = useMemo(() => ({
    assessmentPageState,
    setAssessmentPageState,
    modelBuilderPageState,
    setModelBuilderPageState,
    gmuLiftingPageState,
    setGmuLiftingPageState,
    analysisPageStates,
    setAnalysisPageState,
    clearAnalysisPageState,
    gmuHandoff,
    setGmuHandoff,
    clearGmuHandoff,
    sidePassageHandoff,
    setSidePassageHandoff,
    clearSidePassageHandoff,
    carlingHandoff,
    setCarlingHandoff,
    clearCarlingHandoff,
    pendingJobTransfer,
    setPendingJobTransfer,
    clearPendingJobTransfer,
  }), [
    assessmentPageState,
    modelBuilderPageState,
    gmuLiftingPageState,
    analysisPageStates,
    setAnalysisPageState,
    clearAnalysisPageState,
    gmuHandoff,
    clearGmuHandoff,
    sidePassageHandoff,
    clearSidePassageHandoff,
    carlingHandoff,
    clearCarlingHandoff,
    pendingJobTransfer,
    setPendingJobTransfer,
    clearPendingJobTransfer,
  ]);

  return (
    // [추가] Provider의 value에 assessmentPageState와 setAssessmentPageState를 넘겨줌
    <DashboardContext.Provider value={contextValue}>
      <FavoritesContext.Provider value={favoritesValue}>
        <GlobalJobContext.Provider value={globalJobValue}>
          <AnalysisPageStateContext.Provider value={analysisPageStateValue}>
            {children}
          </AnalysisPageStateContext.Provider>
        </GlobalJobContext.Provider>
      </FavoritesContext.Provider>

      {isAuthenticated && globalJobs.map(job => (
        <GlobalJobPoller
          key={`poll-${job.jobId}`}
          job={job}
          onPatchJob={patchGlobalJob}
        />
      ))}

    </DashboardContext.Provider>
  );
}

/**
 * 관리자 오버라이드가 반영된 '실효' 앱 카탈로그.
 *
 * ANALYSIS_DATA(코드 기본값) + App Settings 에서 등록한 외부 앱 위에 App Settings 값을 덮은 목록을 돌려준다.
 * 서비스 상태·차단 여부·설명/태그/담당자는 반드시 이 훅으로 읽어야 관리자가
 * 바꾼 내용이 화면에 반영된다(ANALYSIS_DATA 를 직접 읽으면 코드 기본값 고정).
 *
 * @returns {{apps: Array, getApp: (title: string) => object|undefined,
 *            getBlock: (app: object) => object|null,
 *            isBlockedFor: (app: object, isAdmin: boolean) => boolean,
 *            refresh: () => Promise<boolean>}}
 */
export const useAppCatalogue = () => {
  const overrides = useAppSettings();
  const registered = useRegisteredApps();
  const apps = useMemo(
    () => mergeRegisteredApps(ANALYSIS_DATA, registered, AppWindow)
      .map(app => mergeAppSetting(app, overrides[app.title])),
    [overrides, registered],
  );
  const getApp = useCallback(
    (title) => apps.find(app => app.title === title),
    [apps],
  );
  return useMemo(
    () => ({
      apps,
      getApp,
      getBlock: getAppBlock,
      isBlockedFor: isAppBlockedFor,
      refresh: refreshAppSettings,
    }),
    [apps, getApp],
  );
};

export const useDashboard = () => useContext(DashboardContext);
export const useFavorites = () => useContext(FavoritesContext);
export const useGlobalJobs = () => useContext(GlobalJobContext);
export const useAnalysisPageState = () => useContext(AnalysisPageStateContext);

function GlobalJobPoller({ job, onPatchJob }) {
  const isTerminal = isTerminalJobStatus(job.status);

  usePolling({
    jobId: isTerminal ? null : job.jobId,
    interval: POLLING_POLICY.analysisIntervalMs,
    maxRetries: POLLING_POLICY.globalJobMaxRetries,
    onProgress: (data) => onPatchJob(job.jobId, data),
    onComplete: (data) => onPatchJob(job.jobId, data),
    // usePolling 은 종료 상태(Failed/Interrupted/Cancelled)에서도 onError 를 부른다.
    // 서버 payload(err.status 가 있는 경우)는 그대로 반영해야 카드가 '사용자 중단'으로
    // 표시된다. 예전처럼 무조건 Failed 로 덮으면 취소·엔진 실패 메시지가 모두 사라진다.
    // ⚠ 여기서 낸 Failed 는 patchGlobalJob 을 거쳐 페이지 errorData 가 된다 — 규칙은 utils/globalJobs.
    onError: (err) => onPatchJob(job.jobId, globalPollErrorPatch(
      err, POLLING_POLICY.globalJobMaxRetries, POLLING_POLICY.analysisIntervalMs,
    )),
  });

  return null;
}
