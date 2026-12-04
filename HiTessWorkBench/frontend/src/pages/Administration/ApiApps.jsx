import React, { useState, useMemo } from 'react';
import { Webhook, ChevronDown, ChevronUp, Terminal, CheckCircle, Clock, ArrowRight, Server, Search, X, Copy, Check } from 'lucide-react';
import { API_BASE_URL } from '../../config';
import PageHeader from '../../components/ui/PageHeader';

// ─── 데이터 정의 ──────────────────────────────────────────────────────────────

const API_LIST = [
  {
    id: 'truss-model-builder',
    name: 'Truss Model Builder',
    method: 'POST',
    endpoint: '/api/analysis/truss/request',
    status: 'Active',
    category: 'File-Based',
    description: 'CSV 형식의 노드/부재 파일을 업로드하여 트러스 구조 해석 모델(BDF)을 생성합니다. 비동기 처리이며 job_id로 진행 상태를 폴링합니다.',
    cli: 'TrussModelBuilder.exe <exe_dir> <node_csv_path> <member_csv_path>',
    params: [
      { name: 'node_file', type: 'file (CSV, form)', required: true, desc: '노드 좌표 CSV 파일' },
      { name: 'member_file', type: 'file (CSV, form)', required: true, desc: '부재 정보 CSV 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench, 외부 연동 시 External API 권장' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/truss/request \\
  -F "node_file=@nodes.csv" \\
  -F "member_file=@members.csv" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'truss-assessment',
    name: 'Truss Structural Assessment',
    method: 'POST',
    endpoint: '/api/analysis/assessment/request',
    status: 'Active',
    category: 'File-Based',
    description: 'Nastran BDF 파일을 업로드하여 트러스 구조 안정성 평가를 수행합니다. 결과는 JSON 및 XLSX 형식으로 제공됩니다. 비동기 처리입니다.',
    cli: 'TrussAssessment.exe <bdf_file_path>',
    params: [
      { name: 'bdf_file', type: 'file (BDF, form)', required: true, desc: 'Nastran BDF 입력 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/assessment/request \\
  -F "bdf_file=@model.bdf" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'bdf-scanner',
    name: 'BDF Scanner',
    method: 'POST',
    endpoint: '/api/analysis/bdfscanner/request',
    status: 'Active',
    category: 'File-Based',
    description: 'BDF 파일의 유효성 및 모델 정보를 스캔합니다. 옵션으로 Nastran 실행 후 F06 요약까지 수행할 수 있습니다. 비동기 처리입니다.',
    cli: 'BdfScanner.exe <bdf_file_path> [--nastran]',
    params: [
      { name: 'bdf_file', type: 'file (BDF, form)', required: true, desc: '스캔할 BDF 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'use_nastran', type: 'boolean (form)', required: false, desc: 'Nastran 실행 여부. 기본값: false' },
      { name: 'program_name', type: 'string (form)', required: false, desc: '작업 폴더 접미사. 기본값: BdfScanner' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/bdfscanner/request \\
  -F "bdf_file=@model.bdf" \\
  -F "employee_id=20001234" \\
  -F "use_nastran=true" \\
  -F "source=External API"`,
  },
  {
    id: 'f06-parser',
    name: 'F06 Parser',
    method: 'POST',
    endpoint: '/api/analysis/f06parser/request',
    status: 'Active',
    category: 'File-Based',
    description: 'Nastran F06 파일에서 Displacement, SPC Force, CBAR/CBEAM/CROD Force/Stress 결과를 추출합니다. 비동기 처리입니다.',
    cli: 'F06Parser.Console.exe <f06_file_path> <output_dir>',
    params: [
      { name: 'f06_file', type: 'file (F06, form)', required: true, desc: '파싱할 Nastran F06 결과 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/f06parser/request \\
  -F "f06_file=@result.f06" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'beam-analysis',
    name: 'Simple Beam Assessment',
    method: 'POST',
    endpoint: '/api/analysis/beam/request',
    status: 'Active',
    category: 'File-Based',
    description: 'JSON 형식의 보 해석 입력 파일을 업로드하여 FEM 기반 1D 보 해석을 수행합니다. 결과 JSON은 Beam Result Viewer에서 시각화됩니다. 비동기 처리입니다.',
    cli: 'HiTESS.FemEngine.Adapter.exe <input_json_path> <work_dir>',
    params: [
      { name: 'beam_file', type: 'file (JSON, form)', required: true, desc: '보 해석 입력 JSON 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/beam/request \\
  -F "beam_file=@beam_input.json" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'hitess-model-builder',
    name: 'HiTESS Model Builder',
    method: 'POST',
    endpoint: '/api/analysis/modelflow/request',
    status: 'Active',
    category: 'File-Based',
    description: '구조 CSV를 기준으로 선택적 배관/장비 CSV를 함께 받아 phase JSON, BDF, InputAudit, StageSummary를 생성합니다. Nastran 실행 옵션도 포함합니다. 비동기 처리입니다.',
    cli: 'Cmb.Cli.exe build-full --input <csv_dir> --output <work_dir> [options]',
    params: [
      { name: 'stru_file', type: 'file (CSV, form)', required: true, desc: '구조 CSV 파일' },
      { name: 'pipe_file', type: 'file (CSV, form)', required: false, desc: '배관 CSV 파일' },
      { name: 'equip_file', type: 'file (CSV, form)', required: false, desc: '장비 CSV 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'mesh_size', type: 'float (form)', required: false, desc: '전체 기본 메시 크기(mm). 기본값: 500.0' },
      { name: 'mesh_size_structure', type: 'float (form)', required: false, desc: '구조 전용 메시 크기(mm)' },
      { name: 'mesh_size_pipe', type: 'float (form)', required: false, desc: '배관 전용 메시 크기(mm)' },
      { name: 'ubolt_full_fix', type: 'boolean (form)', required: false, desc: 'U-bolt 구속을 full fix로 적용. 기본값: false' },
      { name: 'run_nastran', type: 'boolean (form)', required: false, desc: 'BDF 생성 후 Nastran 실행 여부. 기본값: false' },
      { name: 'nastran_path', type: 'string (form)', required: false, desc: 'Nastran 실행 파일 경로' },
      { name: 'leg_z_tol', type: 'float (form)', required: false, desc: 'Leg Z 좌표 허용 오차' },
      { name: 'hull_no', type: 'string (form)', required: false, desc: '호선 번호(영문·숫자·-·_ 20자 이내). BDF 첫 줄 주석으로 남음. 비우면 CSV 파일명 앞 4자리' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/modelflow/request \\
  -F "stru_file=@structure.csv" \\
  -F "pipe_file=@pipe.csv" \\
  -F "equip_file=@equipment.csv" \\
  -F "employee_id=20001234" \\
  -F "mesh_size=500" \\
  -F "run_nastran=false" \\
  -F "source=External API"`,
  },
  {
    id: 'mast-post',
    name: 'Mast Post Assessment',
    method: 'POST',
    endpoint: '/api/davit/mast-post',
    status: 'Active',
    category: 'Davit',
    description: 'Post 높이와 플랫폼 하중을 입력하면 구조 기준을 만족하는 최적 파이프 후보(1~5순위)를 산출합니다. 결과는 DB에 저장되며 My Projects에서 확인할 수 있습니다.',
    cli: 'PostDavitCalculation.exe mast-post <work_dir> <height_mm> <weight_kg>',
    params: [
      { name: 'height_mm', type: 'float', required: true, desc: 'Post 전체 높이 (mm)' },
      { name: 'weight_kg', type: 'float', required: true, desc: '플랫폼 하중 (kg)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번 (기본값: "unknown")' },
    ],
    example: JSON.stringify({ height_mm: 3000, weight_kg: 500, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'jib-rest-1dan',
    name: 'Jib Rest Assessment (1단)',
    method: 'POST',
    endpoint: '/api/davit/jib-rest-1dan',
    status: 'Active',
    category: 'Davit',
    description: 'Jib Rest 1단 구조 설계 계산. Jib 치수·자중·모멘트 팔·높이를 입력하여 기준을 만족하는 단일 파이프 후보를 산출합니다.',
    cli: 'PostDavitCalculation.exe jib-rest-1dan <work_dir> <input_json_path>',
    params: [
      { name: 'jh', type: 'float', required: true, desc: 'Jib 높이 (mm)' },
      { name: 'jb', type: 'float', required: true, desc: 'Jib 폭 (mm)' },
      { name: 'wj', type: 'float', required: true, desc: 'Jib 자중 (kg)' },
      { name: 'ww', type: 'float', required: true, desc: '윈치+받침대 자중 (kg)' },
      { name: 'wc', type: 'float', required: true, desc: '실린더 자중 (kg)' },
      { name: 'lj', type: 'float', required: true, desc: 'Jib 모멘트 팔 (mm)' },
      { name: 'lw', type: 'float', required: true, desc: '윈치 모멘트 팔 (mm)' },
      { name: 'lc', type: 'float', required: true, desc: '실린더 모멘트 팔 (mm)' },
      { name: 'lr', type: 'float', required: true, desc: 'Jib Rest 모멘트 팔 (mm)' },
      { name: 'h1', type: 'float', required: true, desc: 'Jib Rest 전체 높이 (mm)' },
      { name: 'h4', type: 'float', required: true, desc: '플랫폼 높이 (mm)' },
      { name: 'pw', type: 'float', required: true, desc: '플랫폼 자중 (kg)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번 (기본값: "unknown")' },
    ],
    example: JSON.stringify({ jh: 990, jb: 670, wj: 14500, ww: 1200, wc: 3000, lj: 12074, lw: 4604, lc: 2478, lr: 22100, h1: 9029, h4: 4111, pw: 288, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'jib-rest-2dan',
    name: 'Jib Rest Assessment (2단)',
    method: 'POST',
    endpoint: '/api/davit/jib-rest-2dan',
    status: 'Active',
    category: 'Davit',
    description: '1단 계산에서 선택한 하단 파이프(D1, T1)를 기반으로 2단 구조를 검토합니다. 1단의 모든 파라미터에 상단 구간 높이(H2), Reducer 높이(H3), 하단 파이프 치수(D1, T1)를 추가로 입력합니다.',
    cli: 'PostDavitCalculation.exe jib-rest-2dan <work_dir> <input_json_path>',
    params: [
      { name: '(1단 파라미터 전체)', type: 'float/string', required: true, desc: '위 1단 요청과 동일한 파라미터 포함' },
      { name: 'h2', type: 'float', required: true, desc: '상단 파이프 구간 높이 (mm)' },
      { name: 'h3', type: 'float', required: true, desc: 'Reducer 높이 (mm)' },
      { name: 'd1', type: 'float', required: true, desc: '하단 파이프 외경 (mm)' },
      { name: 't1', type: 'float', required: true, desc: '하단 파이프 두께 (mm)' },
    ],
    example: JSON.stringify({ jh: 990, jb: 670, wj: 14500, ww: 1200, wc: 3000, lj: 12074, lw: 4604, lc: 2478, lr: 22100, h1: 9029, h4: 4111, pw: 288, h2: 2454, h3: 1000, d1: 762, t1: 7.9, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'd-type-lug',
    name: 'D Type Lug Assessment',
    method: 'POST',
    endpoint: '/api/d-type-lug/calculate',
    status: 'Active',
    category: 'Parametric',
    description: 'D-Type 러그의 3개 브라켓 타입과 12개 각도 케이스에 대해 A~E 단면 Usage Factor를 계산합니다.',
    cli: 'D_TypeLugCalculation.exe <input_json_path> -o <output_json_path> --pretty',
    params: [
      { name: 'load.force_N', type: 'float', required: true, desc: '설계 하중 (N)' },
      { name: 'geometry', type: 'object', required: true, desc: 'l1/l2, h1~h5, t1~t3, r1/r2, pin_radius, d1~d3, w1/w2, w1_prime/w2_prime' },
      { name: 'material.yield_base_MPa', type: 'float', required: true, desc: '모재 항복응력 (MPa)' },
      { name: 'material.yield_weld_MPa', type: 'float', required: true, desc: '용접부 허용 기준 응력 (MPa)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({
      load: { force_N: 1000000 },
      geometry: {
        l1: 850, l2: 200, h1: 365, h2: 190, h3: 190, h4: 115, h5: 74,
        t1: 32, t2: 32, t3: 34, r1: 150, r2: 44, pin_radius: 41.5,
        d1: 66, d2: 151, d3: 105, w1: 6, w2: 8, w1_prime: 0, w2_prime: 0,
      },
      material: { yield_base_MPa: 235, yield_weld_MPa: 291.7647058823529 },
      employee_id: "20001234",
    }, null, 2),
  },
  {
    id: 'chain-locker',
    name: 'Chain Locker Assessment',
    method: 'POST',
    endpoint: '/api/chain-locker/calculate',
    status: 'Developing',
    category: 'Parametric',
    description: '원형 Chain Locker 의 최소 용적, 지름 범위(26d~32d), 최소 높이를 검사하고 벽과 바닥의 필요 판 두께를 계산합니다. 엔진 exe 없이 백엔드가 직접 계산합니다.',
    cli: null,
    params: [
      { name: 'chain_diameter_mm', type: 'float', required: true, desc: '체인 지름 d (mm)' },
      { name: 'chain_length_m', type: 'float', required: true, desc: '한쪽 Locker 에 들어가는 체인 길이 L (m)' },
      { name: 'chain_weight_ton', type: 'float', required: true, desc: '한쪽 Locker 에 들어가는 체인 무게 W (ton)' },
      { name: 'density_kg_m3', type: 'float', required: true, desc: '밀도 ρ (kg/m3)' },
      { name: 'locker_diameter_m', type: 'float', required: true, desc: 'Chain Locker 지름 D (m)' },
      { name: 'locker_height_m', type: 'float', required: true, desc: 'Chain Locker 높이 h (m)' },
      { name: 'panel_length_mm', type: 'float', required: true, desc: '바닥 판 패널 길이 a, 긴 변 (mm)' },
      { name: 'panel_breadth_mm', type: 'float', required: true, desc: '바닥 판 패널 폭 b, 짧은 변 (mm)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({
      chain_diameter_mm: 111, chain_length_m: 385, chain_weight_ton: 110, density_kg_m3: 7850,
      locker_diameter_m: 3.2, locker_height_m: 10, panel_length_mm: 825, panel_breadth_mm: 785,
      employee_id: "20001234",
    }, null, 2),
  },
  {
    id: 'column-buckling',
    name: 'Column Buckling Load Calculator',
    method: 'POST',
    endpoint: '/api/column-buckling/calculate',
    status: 'Active',
    category: 'Parametric',
    description: 'AISC 기준으로 기둥 좌굴 허용 사용하중을 계산합니다. 편심량은 서버 계산 로직에서 20mm로 고정됩니다.',
    cli: 'ColumnBucklingApp.exe <member_name> <length_mm>',
    params: [
      { name: 'member_name', type: 'string', required: true, desc: '단면 부재명. 예: 300A PIPE' },
      { name: 'length_mm', type: 'float', required: true, desc: '기둥 길이(mm)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({ member_name: "300A PIPE", length_mm: 3500, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'section-property',
    name: 'Section Property Calculator',
    method: 'POST',
    endpoint: '/api/section-property/calculate',
    status: 'Active',
    category: 'Parametric',
    description: '단면 형상과 치수를 입력하여 면적, 도심, 단면 2차 모멘트 등 단면 특성값을 계산합니다. polygon은 꼭짓점 좌표 3개 이상이 필요합니다.',
    cli: 'SectionPropertyCalculator.exe <input_json_path>',
    params: [
      { name: 'shape', type: 'string', required: true, desc: 'rod, tube, rectangle, rectTube, ishape, channel, angle, tee, polygon' },
      { name: 'params', type: 'object', required: false, desc: '단면별 치수 파라미터(mm). 예: tube는 { d, t }' },
      { name: 'vertices', type: 'array<object>', required: false, desc: 'polygon 전용 꼭짓점 배열. 예: [{ x, y }, ...]' },
      { name: 'units', type: 'string', required: false, desc: 'mm 또는 in. 기본값: mm' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({ shape: "tube", params: { d: 318.5, t: 10.3 }, units: "mm", employee_id: "20001234" }, null, 2),
  },
  {
    id: 'section-property-shapes',
    name: 'Section Property Shapes',
    method: 'GET',
    endpoint: '/api/section-property/shapes',
    status: 'Active',
    category: 'Parametric',
    description: 'Section Property Calculator에서 지원하는 단면 종류와 각 형상의 필수 치수 파라미터 목록을 반환합니다.',
    cli: null,
    params: [],
    example: `curl -X GET ${API_BASE_URL}/api/section-property/shapes`,
  },
  {
    id: 'groupmodule-cog',
    name: 'Group Module COG',
    method: 'POST',
    endpoint: '/api/analysis/groupmodule/cog',
    status: 'Active',
    category: 'Productivity',
    description: 'userConnection 하위 BDF 파일 경로를 입력하여 ModuleGroupUnitAnalysis.exe로 무게중심(COG)과 총 질량을 계산합니다.',
    cli: 'ModuleGroupUnitAnalysis.exe cog <bdf_path>',
    params: [
      { name: 'bdf_path', type: 'string', required: true, desc: 'userConnection 폴더 내부의 BDF 절대경로 또는 URL 인코딩된 경로' },
    ],
    example: JSON.stringify({ bdf_path: "C:\\Coding\\WorkBench\\HiTessWorkBenchBackEnd\\userConnection\\20260504_082938_A476854_HiTessModelBuilder\\model.bdf" }, null, 2),
  },
  {
    id: 'modelflow-edit-status',
    name: 'HiTESS Model Builder Edit Status',
    method: 'GET',
    endpoint: '/api/analysis/modelflow/edit-status',
    status: 'Active',
    category: 'File-Based',
    description: 'Studio가 생성한 *_edit.json 존재 여부와 edited 산출물 상태를 확인합니다. output_dir은 userConnection 하위 build-full 결과 폴더여야 합니다.',
    cli: null,
    params: [
      { name: 'output_dir', type: 'string (query)', required: true, desc: 'HiTESS Model Builder 결과 폴더 절대경로' },
    ],
    example: `curl -X GET "${API_BASE_URL}/api/analysis/modelflow/edit-status?output_dir=C%3A%5C...%5CuserConnection%5C20260504_082938_A476854_HiTessModelBuilder"`,
  },
  {
    id: 'modelflow-apply-edit',
    name: 'HiTESS Model Builder Apply Edit',
    method: 'POST',
    endpoint: '/api/analysis/modelflow/apply-edit',
    status: 'Active',
    category: 'File-Based',
    description: 'Studio가 작성한 *_edit.json을 base 모델에 적용하여 edited 폴더 산출물을 생성합니다. 옵션으로 Nastran 실행과 F06 파싱을 함께 수행합니다. 비동기 처리입니다.',
    cli: 'Cmb.Cli.exe apply-edit <output_dir> [options]',
    params: [
      { name: 'output_dir', type: 'string', required: true, desc: 'HiTESS Model Builder 결과 폴더 절대경로' },
      { name: 'strict', type: 'boolean', required: false, desc: '엄격 적용 모드. 기본값: false' },
      { name: 'run_nastran', type: 'boolean', required: false, desc: 'Edit BDF에 Nastran 자동 실행. 기본값: true' },
      { name: 'nastran_path', type: 'string', required: false, desc: 'Nastran 실행 파일 경로' },
      { name: 'parse_f06', type: 'boolean', required: false, desc: 'F06Parser 자동 실행. 기본값: true' },
    ],
    example: JSON.stringify({ output_dir: "C:\\Coding\\WorkBench\\HiTessWorkBenchBackEnd\\userConnection\\20260504_082938_A476854_HiTessModelBuilder", strict: false, run_nastran: true, parse_f06: true }, null, 2),
  },
  {
    id: 'hitessbeam-csv-to-bdf',
    name: 'HiTessBeam CSV to BDF',
    method: 'POST',
    endpoint: '/hitessbeam/csvToBdf',
    status: 'Developing',
    category: 'Temp',
    description: '기존 HiTessBeam 클라이언트 호환용 CSV to BDF 변환 API입니다. 여러 파일을 업로드하며 input.pkl에 stru/pipe/equi 파일 매핑이 포함되어야 합니다.',
    cli: 'CsvToBdf_HiTESS.exe <stru_csv> <pipe_csv|None> <equi_csv|None> <output_bdf>',
    params: [
      { name: 'userID', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'file', type: 'file[] (form)', required: true, desc: 'input.pkl 및 구조/배관/장비 CSV 파일들. 구조 CSV는 필수' },
    ],
    example: `curl -X POST ${API_BASE_URL}/hitessbeam/csvToBdf \\
  -F "userID=20001234" \\
  -F "file=@input.pkl" \\
  -F "file=@structure.csv" \\
  -F "file=@pipe.csv" \\
  -F "file=@equipment.csv"`,
  },
  {
    id: 'hitessbeam-module-unit',
    name: 'HiTessBeam Module/Group Unit',
    method: 'POST',
    endpoint: '/hitessbeam/moduleUnit',
    status: 'Developing',
    category: 'Temp',
    description: '기존 HiTessBeam 클라이언트 호환용 ModuleUnit/GroupUnit BDF 해석 API입니다. 입력 BDF를 받아 결과 BDF/F06/TXT 파일명을 반환합니다.',
    cli: 'ModuleUnit_HiTESS.exe <input_bdf> <output_bdf> <ModuleUnit|GroupUnit>',
    params: [
      { name: 'userID', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'programName', type: 'string (form)', required: true, desc: 'ModuleUnit 또는 GroupUnit' },
      { name: 'file', type: 'file (BDF, form)', required: true, desc: '입력 BDF 파일' },
    ],
    example: `curl -X POST ${API_BASE_URL}/hitessbeam/moduleUnit \\
  -F "userID=20001234" \\
  -F "programName=ModuleUnit" \\
  -F "file=@module.bdf"`,
  },

  // ── File-Based 해석 앱 (요청 진입점 + 다단계 흐름 보조) ──────────────────────
  {
    id: 'plate-structure',
    name: 'Plate Structure Analysis',
    method: 'POST',
    endpoint: '/api/analysis/plate-structure/request',
    status: 'Developing',
    category: 'File-Based',
    description: 'Nastran BDF를 업로드하면 Nastran(SOL 101) 실행 후 nastran_bridge로 결과 JSON을 생성하여 판(Plate) 구조 해석 결과를 제공합니다. Plate Studio 뷰어와 연동됩니다. 비동기 처리입니다.',
    cli: 'nastran <model>.bdf  →  nastran_bridge.exe <model>.f06 -o result.json',
    params: [
      { name: 'bdf_file', type: 'file (BDF, form)', required: true, desc: 'Nastran BDF 입력 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: PlateStudio' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/plate-structure/request \\
  -F "bdf_file=@plate.bdf" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'hpscr',
    name: 'HP-SCR 배관응력 해석',
    method: 'POST',
    endpoint: '/api/analysis/hpscr/request',
    status: 'Active',
    category: 'File-Based',
    description: 'BDF를 업로드하여 배관 응력 평가를 수행합니다. FemScanner로 3D 모델 JSON을 만든 뒤 analysis_mode에 따라 PSA 또는 POR 평가 CLI를 실행합니다. 비동기 처리입니다.',
    cli: 'FemScanner.exe <model>.bdf  →  PSA_Assessment_CLI.exe | POR_Assessment_CLI.exe <model>.bdf',
    params: [
      { name: 'bdf_file', type: 'file (BDF, form)', required: true, desc: '평가할 BDF 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'analysis_mode', type: 'string (form)', required: true, desc: '평가 모드. "PSA" 또는 "POR"' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/hpscr/request \\
  -F "bdf_file=@piping.bdf" \\
  -F "employee_id=20001234" \\
  -F "analysis_mode=PSA" \\
  -F "source=External API"`,
  },
  {
    id: 'groupmoduleunit',
    name: 'Group & Module Unit 권상 구조 해석',
    method: 'POST',
    endpoint: '/api/analysis/groupmoduleunit/request',
    status: 'Developing',
    category: 'File-Based',
    description: 'BDF를 업로드하여 nastran_bridge로 권상(Lifting) 구조 해석을 수행합니다. use_nastran=true이면 Nastran SOL 101 검증을 추가로 실행합니다. 서버에 이미 있는 BDF 경로로 요청하려면 POST /api/analysis/groupmoduleunit/request-from-path (form: bdf_server_path) 를 사용합니다. 비동기 처리입니다.',
    cli: 'nastran_bridge.exe <model>.bdf   [+ nastran SOL 101]',
    params: [
      { name: 'bdf_file', type: 'file (BDF, form)', required: true, desc: '입력 BDF 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'use_nastran', type: 'boolean (form)', required: false, desc: 'Nastran 검증 포함 여부. 기본값: false' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/groupmoduleunit/request \\
  -F "bdf_file=@module.bdf" \\
  -F "employee_id=20001234" \\
  -F "use_nastran=false" \\
  -F "source=External API"`,
  },
  {
    id: 'module-stability',
    name: 'Module Stability (자세 안정성)',
    method: 'POST',
    endpoint: '/api/analysis/module-stability/request',
    status: 'Developing',
    category: 'File-Based',
    description: 'ModuleUnit Studio가 생성한 *_posture.json 경로를 받아 ModuleAnalysis.Cli.exe로 자세(Posture) 안정성을 평가하고 *_stability.json을 생성합니다. posture 파일은 사전에 POST /api/analysis/module-stability/upload (form: file, parent_analysis_id) 로 업로드합니다. 비동기 처리입니다.',
    cli: 'ModuleAnalysis.Cli.exe <model>_posture.json <model>_stability.json',
    params: [
      { name: 'posturePath', type: 'string (JSON body)', required: true, desc: '_posture.json 절대경로 (userConnection 하위)' },
      { name: 'source', type: 'string (JSON body)', required: false, desc: '호출 출처. 기본값: ModuleUnitStudio' },
    ],
    example: JSON.stringify({ posturePath: "C:\\...\\userConnection\\..._posture.json", source: "External API" }, null, 2),
  },
  {
    id: 'unit-structural',
    name: 'Unit Structural (권상 구조 평가)',
    method: 'POST',
    endpoint: '/api/analysis/unit-structural/request',
    status: 'Developing',
    category: 'File-Based',
    description: '_stability.json을 기반으로 권상 BDF를 생성하고 Nastran SOL 101을 실행한 뒤 결과를 허용응력 기준으로 매핑합니다. nastran_bridge의 lift-run / lift-result 단계를 거칩니다. 비동기 처리입니다.',
    cli: 'nastran_bridge lift-run <bdf> --stability <json> ...  →  nastran <lifting>.bdf  →  nastran_bridge lift-result ... --allowable-mpa <v>',
    params: [
      { name: 'stability_path', type: 'string (form)', required: true, desc: '_stability.json 절대경로' },
      { name: 'parent_analysis_id', type: 'int (form)', required: true, desc: 'GroupModuleUnit Analysis.id' },
      { name: 'safety_factor', type: 'float (form)', required: false, desc: '안전계수. 기본값: 1.2' },
      { name: 'allowable_mpa', type: 'float (form)', required: false, desc: '허용응력(MPa). 기본값: 220.0' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Studio' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/unit-structural/request \\
  -F "stability_path=C:\\...\\model_stability.json" \\
  -F "parent_analysis_id=1234" \\
  -F "safety_factor=1.2" \\
  -F "allowable_mpa=220" \\
  -F "employee_id=20001234"`,
  },
  {
    id: 'mooring-fitting',
    name: 'Mooring Fitting Assessment',
    method: 'POST',
    endpoint: '/api/analysis/mooring-fitting/request',
    status: 'Developing',
    category: 'File-Based',
    description: 'Structure CSV와 Load CSV 2종을 업로드하여 MooringFitting.exe build-full로 무어링 피팅 구조 해석을 수행합니다. 결과는 3D Studio 뷰어와 연동됩니다. 비동기 처리입니다.',
    cli: 'MooringFitting.exe build-full <work_dir>',
    params: [
      { name: 'structure_file', type: 'file (CSV, form)', required: true, desc: 'Structure CSV 파일' },
      { name: 'load_file', type: 'file (CSV, form)', required: true, desc: 'Load CSV 파일' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/mooring-fitting/request \\
  -F "structure_file=@structure.csv" \\
  -F "load_file=@load.csv" \\
  -F "employee_id=20001234" \\
  -F "source=External API"`,
  },
  {
    id: 'mooring-fitting-solve',
    name: 'Mooring Fitting Solve',
    method: 'POST',
    endpoint: '/api/analysis/mooring-fitting/solve',
    status: 'Developing',
    category: 'File-Based',
    description: 'Studio에서 편집한 intents를 적용해 해석 가능한 BDF를 만들고 MooringFitting.exe solve-bdf로 구조해석을 수행합니다. intents가 비어 있으면 원본 모델로 해석합니다. 비동기 처리입니다.',
    cli: 'MooringFitting.exe solve-bdf <model>.bdf <model>.json -o result.json',
    params: [
      { name: 'output_dir', type: 'string (JSON body)', required: true, desc: 'MooringFitting out/ 폴더 절대경로 (outputDir 키로도 가능)' },
      { name: 'intents', type: 'array (JSON body)', required: false, desc: '편집 intent 배열. 기본값: []' },
    ],
    example: JSON.stringify({ output_dir: "C:\\...\\userConnection\\..._MooringFitting\\out", intents: [] }, null, 2),
  },
  {
    id: 'mooring-fitting-apply-edit',
    name: 'Mooring Fitting Apply Edit',
    method: 'POST',
    endpoint: '/api/analysis/mooring-fitting/apply-edit',
    status: 'Developing',
    category: 'File-Based',
    description: '3D Studio에서 편집한 intents를 stage07.json에 반영하여 수정된 BDF를 저장합니다. nastran_bridge 모듈을 직접 호출합니다(동기 처리).',
    cli: null,
    params: [
      { name: 'folderPath', type: 'string (JSON body)', required: true, desc: 'MooringFitting out/ 폴더 절대경로' },
      { name: 'intents', type: 'array (JSON body)', required: true, desc: '편집 intent 배열' },
      { name: 'stageRef', type: 'string (JSON body)', required: false, desc: '기준 stage (현재 stage07 고정, 미사용)' },
    ],
    example: JSON.stringify({ folderPath: "C:\\...\\out", intents: [] }, null, 2),
  },
  {
    id: 'mooring-fitting-viewer-zip',
    name: 'Mooring Fitting Viewer ZIP',
    method: 'GET',
    endpoint: '/api/analysis/mooring-fitting/viewer-zip',
    status: 'Developing',
    category: 'File-Based',
    description: 'MooringFitting 결과(Stage 00/07 BDF)를 nastran_bridge로 변환하여 3D 뷰어용 ZIP(stage00/stage07/loads JSON 포함)을 반환합니다(동기 처리).',
    cli: null,
    params: [
      { name: 'output_dir', type: 'string (query)', required: true, desc: 'MooringFitting out/ 폴더 절대경로' },
    ],
    example: `curl -X GET "${API_BASE_URL}/api/analysis/mooring-fitting/viewer-zip?output_dir=C%3A%5C...%5Cout" -o viewer.zip`,
  },
  {
    id: 'drawing-to-analysis',
    name: 'DrawingToAnalysis (PDF → BDF)',
    method: 'POST',
    endpoint: '/api/analysis/drawing-to-analysis/request',
    status: 'Developing',
    category: 'File-Based',
    description: '도면 PDF를 업로드하면 DrawingToAnalysis.exe가 LUG/Support 형상을 인식하여 BDF와 메시를 생성합니다. mode 미지정 시 파일명 prefix로 자동 판별합니다. 관리자가 등록한 카탈로그 PDF는 POST /api/analysis/drawing-to-analysis/catalogue/{filename}/run 으로 실행합니다. 비동기 처리입니다.',
    cli: 'DrawingToAnalysis.exe all --pdf <pdf> --out-dir <dir> --mesh-size <mm>   (support: support all ... --page <N>)',
    params: [
      { name: 'pdf_file', type: 'file (PDF, form)', required: true, desc: '변환할 도면 PDF' },
      { name: 'employee_id', type: 'string (form)', required: true, desc: '요청 사번' },
      { name: 'mesh_size', type: 'float (form)', required: false, desc: '메시 크기(mm). 기본값: 10.0' },
      { name: 'mode', type: 'string (form)', required: false, desc: "'lug' | 'support'. 미지정 시 파일명으로 자동 판별" },
      { name: 'source', type: 'string (form)', required: false, desc: '호출 출처. 기본값: Workbench' },
    ],
    example: `curl -X POST ${API_BASE_URL}/api/analysis/drawing-to-analysis/request \\
  -F "pdf_file=@lug_drawing.pdf" \\
  -F "employee_id=20001234" \\
  -F "mesh_size=10" \\
  -F "mode=lug"`,
  },
  {
    id: 'drawing-rebuild',
    name: 'DrawingToAnalysis Rebuild',
    method: 'POST',
    endpoint: '/api/analysis/drawing-to-analysis/rebuild',
    status: 'Developing',
    category: 'File-Based',
    description: '변환 후 편집한 LUG/Support 파라미터로 BDF와 메시를 재생성합니다. DrawingToAnalysis.exe lug-from-params를 호출합니다. 비동기 처리입니다.',
    cli: 'DrawingToAnalysis.exe lug-from-params --params <json> --out-dir <dir> --mesh-size <mm>',
    params: [
      { name: 'employee_id', type: 'string (JSON body)', required: true, desc: '요청 사번' },
      { name: 'work_dir', type: 'string (JSON body)', required: true, desc: '이전 작업 폴더(절대경로, userConnection 하위)' },
      { name: 'mode', type: 'string (JSON body)', required: true, desc: "'lug' | 'support'" },
      { name: 'params', type: 'object (JSON body)', required: true, desc: '편집된 LugParams/SupportParams' },
      { name: 'source', type: 'string (JSON body)', required: false, desc: '호출 출처. 기본값: Workbench-Rebuild' },
    ],
    example: JSON.stringify({ employee_id: "20001234", work_dir: "C:\\...\\out", mode: "lug", params: {} }, null, 2),
  },
  {
    id: 'drawing-solve',
    name: 'DrawingToAnalysis Solve',
    method: 'POST',
    endpoint: '/api/analysis/drawing-to-analysis/solve',
    status: 'Developing',
    category: 'File-Based',
    description: '변환/재구축된 BDF에 사용자 정의 하중·경계조건·RBE를 주입하고 Nastran SOL 101을 실행합니다. 비동기 처리입니다.',
    cli: 'nastran solved_model.bdf',
    params: [
      { name: 'employee_id', type: 'string (JSON body)', required: true, desc: '요청 사번' },
      { name: 'work_dir', type: 'string (JSON body)', required: true, desc: '변환/재구축 결과 폴더 절대경로' },
      { name: 'bdf_path', type: 'string (JSON body)', required: true, desc: '해석 대상 BDF 절대경로' },
      { name: 'mode', type: 'string (JSON body)', required: false, desc: "'lug' | 'support'. 기본값: lug" },
      { name: 'loads', type: 'array (JSON body)', required: false, desc: '하중 세트 [{nodes, fx, fy, fz}]' },
      { name: 'bcs', type: 'array (JSON body)', required: false, desc: "경계조건 세트 [{nodes, dof:'123456'}]" },
      { name: 'hole_rbe', type: 'object (JSON body)', required: false, desc: 'Lug Hole RBE2 {center_id, center, ring_node_ids}' },
      { name: 'rbe3_sets', type: 'array (JSON body)', required: false, desc: 'Area RBE3 [{ref_id, center, node_ids}]' },
      { name: 'load_cases', type: 'array (JSON body)', required: false, desc: 'Load Case [{name, bc_ids, load_ids}]' },
      { name: 'source', type: 'string (JSON body)', required: false, desc: '호출 출처. 기본값: Workbench-Solve' },
    ],
    example: JSON.stringify({ employee_id: "20001234", work_dir: "C:\\...\\out", bdf_path: "C:\\...\\out\\model.bdf", mode: "lug", loads: [{ nodes: [101], fx: 0, fy: 0, fz: -10000 }], bcs: [{ nodes: [1, 2], dof: "123456" }], load_cases: [{ name: "LC1", bc_ids: [1], load_ids: [1] }] }, null, 2),
  },

  // ── Parametric 계산 앱 ────────────────────────────────────────────────────
  {
    id: 'carling-free',
    name: 'Carling Free Calculator',
    method: 'POST',
    endpoint: '/api/carling/free',
    status: 'Active',
    category: 'Parametric',
    description: '고정된 선체 사양(판 두께/보강재 간격/재질/부식)에 대해 카링(Carling) 강도를 검증합니다. CarlingCalculator.exe를 동기 호출합니다.',
    cli: 'CarlingCalculator.exe input.json -o output.json --pretty',
    params: [
      { name: 'load.type', type: 'string', required: false, desc: '"concentrated" | "distributed". 기본값: concentrated' },
      { name: 'load.value', type: 'float', required: true, desc: '하중 크기 (> 0)' },
      { name: 'load.position_mm', type: 'float | null', required: false, desc: '하중 위치(mm). 기본값: null' },
      { name: 'hull.plate_thickness_gross_mm', type: 'float', required: true, desc: '판 두께(mm)' },
      { name: 'hull.stiffener_span_mm', type: 'float', required: true, desc: '보강재 간격(mm)' },
      { name: 'hull.material', type: 'string', required: false, desc: 'Mild | HT32 | HT36. 기본값: Mild' },
      { name: 'hull.corrosion_mm', type: 'float', required: true, desc: '부식량(mm)' },
      { name: 'safety_factor', type: 'float', required: false, desc: '안전계수. 기본값: 1.0' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({ load: { type: "concentrated", value: 50000, position_mm: null }, hull: { plate_thickness_gross_mm: 12, stiffener_span_mm: 800, material: "Mild", corrosion_mm: 1.5 }, safety_factor: 1.0, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'carling-optimization',
    name: 'Carling Design Optimization',
    method: 'POST',
    endpoint: '/api/carling/optimization',
    status: 'Active',
    category: 'Parametric',
    description: '카링 높이/두께 탐색 범위를 받아 기준을 만족하는 최적 단면 후보군을 산출합니다. CarlingCalculator.exe를 동기 호출합니다.',
    cli: 'CarlingCalculator.exe input.json -o output.json --pretty',
    params: [
      { name: 'load', type: 'object', required: true, desc: '{ type, value, position_mm } — Free와 동일' },
      { name: 'hull.plate_thickness_gross_mm', type: 'float', required: true, desc: '판 두께(mm)' },
      { name: 'hull.stiffener_span_mm', type: 'float', required: true, desc: '보강재 간격(mm)' },
      { name: 'hull.corrosion_type', type: 'string', required: false, desc: 'NON-CSR | CSR-TANK. 기본값: NON-CSR' },
      { name: 'hull.plate_corrosion_mm', type: 'float', required: true, desc: '판 부식량(mm)' },
      { name: 'carling.material', type: 'string', required: false, desc: 'Mild | HT32 | HT36. 기본값: Mild' },
      { name: 'carling.height_mm', type: 'object', required: true, desc: '탐색 범위 { min, max, step }' },
      { name: 'carling.thickness_gross_mm', type: 'object', required: true, desc: '탐색 범위 { min, max, step }' },
      { name: 'effective_breadth_mm', type: 'float', required: false, desc: '유효 폭(mm). 기본값: 600.0' },
      { name: 'safety_factor', type: 'float', required: false, desc: '안전계수. 기본값: 1.0' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({ load: { type: "concentrated", value: 50000 }, hull: { plate_thickness_gross_mm: 12, stiffener_span_mm: 800, corrosion_type: "NON-CSR", plate_corrosion_mm: 1.5 }, carling: { material: "Mild", height_mm: { min: 150, max: 350, step: 50 }, thickness_gross_mm: { min: 8, max: 16, step: 2 } }, effective_breadth_mm: 600, safety_factor: 1.0, employee_id: "20001234" }, null, 2),
  },
  {
    id: 'hole-calculation',
    name: 'Simplified Hole Fatigue Assessment',
    method: 'POST',
    endpoint: '/api/hole-calculation/calculate',
    status: 'Active',
    category: 'Parametric',
    description: 'DNVGL-RP-C203 기반으로 선체 관통 홀(슬리브 용접부)의 간이 피로 평가를 수행하여 용접 토우/루트의 Usage Factor를 산출합니다. HoleCalculation.exe를 동기 호출합니다.',
    cli: 'HoleCalculation.exe input.json -o output.json',
    params: [
      { name: 'ship_type', type: 'string', required: false, desc: 'CNTR | GAS | TANKER | BULK | ETC. 기본값: CNTR' },
      { name: 'ship_length_m', type: 'float', required: true, desc: '선박 길이(m)' },
      { name: 'section_modulus_m3', type: 'float', required: true, desc: '단면계수(m³)' },
      { name: 'operating_area', type: 'string', required: false, desc: 'North Atlantic | World Wide. 기본값: North Atlantic' },
      { name: 'reduction_factor_on_operating_area', type: 'float | null', required: false, desc: '운항해역 감소계수. null이면 자동' },
      { name: 'fraction_time_factor', type: 'float | null', required: false, desc: '시간점유율. null이면 선종별 자동' },
      { name: 'plate_thickness_mm', type: 'float', required: true, desc: '플레이트 두께(mm)' },
      { name: 'sleeve_outer_diameter_mm', type: 'float', required: true, desc: '슬리브 외경(mm)' },
      { name: 'sleeve_thickness_mm', type: 'float', required: true, desc: '슬리브 두께(mm)' },
      { name: 'welding_type', type: 'string', required: false, desc: 'Full penetration | Partial or Fillet. 기본값: Full penetration' },
      { name: 'welding_throat_thickness_mm', type: 'float', required: true, desc: '용접 throat 두께(mm)' },
      { name: 'welding_toe_grinding', type: 'string', required: false, desc: 'Grinding | No Grinding. 기본값: Grinding' },
      { name: 'probability_level_of_exceedance', type: 'float', required: true, desc: '초과확률 수준 (예: 1e-8)' },
      { name: 'weibull_shape_parameter', type: 'float | null', required: false, desc: 'Weibull 형상모수 h. null이면 자동' },
      { name: 'design_life_cycle', type: 'float', required: true, desc: '설계 수명 사이클' },
      { name: 'max_vertical_wave_bending_moment_knm', type: 'float', required: true, desc: '최대 수직 파랑 굽힘 모멘트(kNm)' },
      { name: 'employee_id', type: 'string', required: false, desc: '요청 사번. 기본값: unknown' },
    ],
    example: JSON.stringify({ ship_type: "CNTR", ship_length_m: 300, section_modulus_m3: 50, operating_area: "North Atlantic", plate_thickness_mm: 20, sleeve_outer_diameter_mm: 200, sleeve_thickness_mm: 15, welding_type: "Full penetration", welding_throat_thickness_mm: 10, welding_toe_grinding: "Grinding", probability_level_of_exceedance: 1e-8, design_life_cycle: 1e8, max_vertical_wave_bending_moment_knm: 1500000, employee_id: "20001234" }, null, 2),
  },
];

// ─── 서브 컴포넌트 ─────────────────────────────────────────────────────────────

const MethodBadge = ({ method }) => (
  <span className={`px-2 py-0.5 text-xs font-bold rounded font-mono ${
    method === 'POST' ? 'bg-emerald-100 text-emerald-700' :
    method === 'GET'  ? 'bg-blue-100 text-blue-700' :
                        'bg-slate-100 text-slate-600'
  }`}>
    {method}
  </span>
);

const StatusBadge = ({ status }) => (
  <span className={`flex items-center gap-1 px-2.5 py-0.5 text-xs font-bold rounded-full ${
    status === 'Active'     ? 'bg-emerald-50 text-emerald-600' :
    status === 'Developing' ? 'bg-amber-50 text-amber-600' :
                              'bg-slate-100 text-slate-500'
  }`}>
    {status === 'Active' ? <CheckCircle size={11} /> : <Clock size={11} />}
    {status}
  </span>
);

// 원클릭 복사 버튼 — CLI/curl/JSON 코드 블록 위에 겹쳐서 사용.
function CopyButton({ text, className = '' }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 클립보드 접근 권한이 없는 환경 등 — 조용히 무시
    }
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className={`inline-flex items-center gap-1 px-2 py-1 text-[10px] font-bold rounded-md transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400 ${
        copied ? 'bg-emerald-500/20 text-emerald-300' : 'bg-white/10 text-slate-300 hover:bg-white/20 hover:text-white'
      } ${className}`}
    >
      {copied ? <Check size={11} /> : <Copy size={11} />}
      {copied ? '복사됨' : '복사'}
    </button>
  );
}

function ApiCard({ api }) {
  const [showExample, setShowExample] = useState(false);
  const isCurl = typeof api.example === 'string' && api.example.startsWith('curl');

  return (
    <div className="bg-white border border-gray-200 rounded-2xl shadow-sm overflow-hidden flex flex-col">
      {/* 카드 헤더 */}
      <div className="p-5 border-b border-gray-100">
        <div className="flex items-start justify-between gap-3 mb-3">
          <div className="flex items-center gap-2 flex-wrap">
            <MethodBadge method={api.method} />
            <StatusBadge status={api.status} />
            <span className="text-[10px] font-bold px-2 py-0.5 bg-slate-100 text-slate-500 rounded uppercase tracking-wider">
              {api.category}
            </span>
          </div>
        </div>
        <h3 className="text-base font-bold text-slate-800 mb-1">{api.name}</h3>
        <code className="text-xs text-violet-600 bg-violet-50 px-2 py-1 rounded font-mono break-all">
          {API_BASE_URL}{api.endpoint}
        </code>
      </div>

      {/* 설명 */}
      <div className="px-5 py-4">
        <p className="text-sm text-slate-500 leading-relaxed">{api.description}</p>
      </div>

      {/* CLI 명령어 */}
      {api.cli && (
        <div className="px-5 pb-4">
          <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">CLI Command</p>
          <div className="relative">
            <code className="block bg-slate-900 text-amber-300 text-xs rounded-xl p-3 pr-16 font-mono break-all">
              $ {api.cli}
            </code>
            <CopyButton text={api.cli} className="absolute top-2 right-2" />
          </div>
        </div>
      )}

      {/* 파라미터 테이블 */}
      <div className="px-5 pb-4">
        <p className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">Request Parameters</p>
        <div className="overflow-x-auto rounded-lg border border-gray-100">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-slate-50 text-slate-500 font-bold">
                <th scope="col" className="px-3 py-2 text-left">이름</th>
                <th scope="col" className="px-3 py-2 text-left">타입</th>
                <th scope="col" className="px-3 py-2 text-left">필수</th>
                <th scope="col" className="px-3 py-2 text-left">설명</th>
              </tr>
            </thead>
            <tbody>
              {api.params.map((p, i) => (
                <tr key={i} className="border-t border-gray-100 text-slate-600">
                  <td className="px-3 py-2 font-mono font-bold text-violet-700">{p.name}</td>
                  <td className="px-3 py-2 font-mono text-slate-500">{p.type}</td>
                  <td className="px-3 py-2">
                    {p.required
                      ? <span className="text-emerald-600 font-bold">✓</span>
                      : <span className="text-slate-300">—</span>}
                  </td>
                  <td className="px-3 py-2">{p.desc}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Request 예시 (collapsible) */}
      <div className="px-5 pb-5 mt-auto">
        <button
          onClick={() => setShowExample(v => !v)}
          className="flex items-center gap-1.5 text-xs font-bold text-slate-400 hover:text-violet-600 transition-colors cursor-pointer"
        >
          <Terminal size={13} />
          {isCurl ? 'Request 예시 (curl)' : 'Request 예시 (JSON)'}
          {showExample ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
        </button>
        {showExample && (
          <div className="relative mt-2">
            <pre className="bg-slate-900 text-emerald-300 text-xs rounded-xl p-4 pr-16 overflow-x-auto font-mono leading-relaxed">
              {api.example}
            </pre>
            <CopyButton text={api.example} className="absolute top-2 right-2" />
          </div>
        )}
      </div>
    </div>
  );
}

// ─── 메인 페이지 ──────────────────────────────────────────────────────────────

const CATEGORY_ORDER = ['File-Based', 'Davit', 'Parametric', 'Productivity', 'Temp'];

export default function ApiApps() {
  const [showArch, setShowArch] = useState(true);
  const [activeCategory, setActiveCategory] = useState('All');
  const [search, setSearch] = useState('');

  // 'All' + 실제로 존재하는 카테고리만 (정의된 순서 유지)
  const categories = useMemo(
    () => ['All', ...CATEGORY_ORDER.filter(c => API_LIST.some(a => a.category === c))],
    []
  );

  // 카테고리 + 검색어 필터 후, 정의된 순서로 그룹 정렬
  const visibleApis = useMemo(() => {
    const order = (c) => {
      const i = CATEGORY_ORDER.indexOf(c);
      return i === -1 ? 999 : i;
    };
    const term = search.trim().toLowerCase();
    const matchesSearch = (a) => !term || [a.name, a.endpoint, a.description, a.cli, a.category]
      .some(field => (field || '').toLowerCase().includes(term));
    return API_LIST
      .filter(a => activeCategory === 'All' || a.category === activeCategory)
      .filter(matchesSearch)
      .slice()
      .sort((a, b) => order(a.category) - order(b.category));
  }, [activeCategory, search]);

  return (
    <div className="max-w-7xl mx-auto pb-16">
      <PageHeader
        title="API Apps"
        icon={Webhook}
        subtitle="클라이언트 exe 또는 외부 프로그램이 워크벤치 백엔드를 직접 호출하는 API 목록입니다. 사용 방법과 파라미터 명세를 확인하세요."
        accentColor="violet"
      />

      {/* 아키텍처 설명 */}
      <div className="mb-6 bg-white border border-gray-200 rounded-2xl shadow-sm overflow-hidden">
        <button
          onClick={() => setShowArch(v => !v)}
          className="w-full flex items-center justify-between px-6 py-4 cursor-pointer hover:bg-slate-50 transition-colors"
        >
          <div className="flex items-center gap-2 text-sm font-bold text-slate-700">
            <Server size={16} className="text-violet-500" />
            작동 방식 (How It Works)
          </div>
          {showArch ? <ChevronUp size={16} className="text-slate-400" /> : <ChevronDown size={16} className="text-slate-400" />}
        </button>

        {showArch && (
          <div className="border-t border-gray-100 px-6 py-6">
            {/* 아키텍처 다이어그램 */}
            <div className="flex flex-wrap items-center justify-center gap-2 mb-6">
              {[
                { label: 'Client PC', sub: '사용자 로컬 환경', color: 'bg-slate-100 border-slate-300 text-slate-700' },
                null,
                { label: 'Client .exe', sub: '클라이언트 실행 파일', color: 'bg-violet-50 border-violet-300 text-violet-700' },
                null,
                { label: 'WorkBench Backend', sub: 'FastAPI 서버', color: 'bg-blue-50 border-blue-300 text-blue-700' },
                null,
                { label: 'DB 저장', sub: 'My Projects 이력', color: 'bg-emerald-50 border-emerald-300 text-emerald-700' },
              ].map((item, i) =>
                item === null ? (
                  <ArrowRight key={i} size={20} className="text-slate-300 shrink-0" />
                ) : (
                  <div key={i} className={`border rounded-xl px-4 py-3 text-center min-w-[120px] ${item.color}`}>
                    <div className="text-sm font-bold">{item.label}</div>
                    <div className="text-[11px] opacity-70 mt-0.5">{item.sub}</div>
                  </div>
                )
              )}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
              <div className="bg-slate-50 rounded-xl p-4">
                <p className="font-bold text-slate-700 mb-1">① 클라이언트 실행</p>
                <p className="text-slate-500 text-xs leading-relaxed">
                  사용자 PC에 설치된 <code className="bg-white px-1 rounded text-violet-600 font-mono">HiTESS_Client.exe</code> 또는
                  연동 프로그램에서 CMD 명령어로 클라이언트를 호출합니다.
                </p>
              </div>
              <div className="bg-slate-50 rounded-xl p-4">
                <p className="font-bold text-slate-700 mb-1">② HTTP 요청 전송</p>
                <p className="text-slate-500 text-xs leading-relaxed">
                  클라이언트 exe가 JSON 바디 또는 multipart form을 구성하여 워크벤치 백엔드의 REST API 엔드포인트로
                  <code className="bg-white px-1 rounded text-emerald-600 font-mono">HTTP POST</code> 요청을 보냅니다.
                </p>
              </div>
              <div className="bg-slate-50 rounded-xl p-4">
                <p className="font-bold text-slate-700 mb-1">③ 결과 저장 및 반환</p>
                <p className="text-slate-500 text-xs leading-relaxed">
                  백엔드가 계산을 수행하고 결과를 DB에 저장합니다.
                  응답 JSON을 클라이언트로 반환하며, <strong>My Projects</strong> 페이지에서 이력을 확인할 수 있습니다.
                </p>
              </div>
            </div>

            <div className="mt-4 p-4 bg-amber-50 border border-amber-200 rounded-xl text-xs text-amber-700">
              <strong>서버 주소 확인:</strong> 클라이언트 exe 설정에서 백엔드 URL을
              현재 서버 주소(<code className="font-mono">{API_BASE_URL}</code>)와 일치시켜야 합니다.
              레이아웃 상단의 서버 설정 버튼에서 변경 가능합니다.
            </div>
          </div>
        )}
      </div>

      {/* 검색 */}
      <div className="mb-4 relative max-w-md">
        <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
        <input
          type="text"
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="API 이름 · 엔드포인트 · 설명 · CLI 검색"
          className="w-full pl-9 pr-9 py-2 text-sm border border-slate-200 rounded-xl focus:outline-none focus:ring-1 focus:ring-violet-400"
        />
        {search && (
          <button
            onClick={() => setSearch('')}
            className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-300 hover:text-slate-500 cursor-pointer"
            aria-label="검색어 지우기"
          >
            <X size={15} />
          </button>
        )}
      </div>

      {/* 카테고리 필터 */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {categories.map(cat => {
          const count = cat === 'All'
            ? API_LIST.length
            : API_LIST.filter(a => a.category === cat).length;
          const active = activeCategory === cat;
          return (
            <button
              key={cat}
              onClick={() => setActiveCategory(cat)}
              className={`px-3 py-1.5 text-xs font-bold rounded-full border transition-colors cursor-pointer ${
                active
                  ? 'bg-violet-600 border-violet-600 text-white'
                  : 'bg-white border-slate-200 text-slate-500 hover:border-violet-300 hover:text-violet-600'
              }`}
            >
              {cat} <span className={active ? 'text-violet-200' : 'text-slate-400'}>{count}</span>
            </button>
          );
        })}
      </div>

      {/* 등록 개수 */}
      <div className="mb-4">
        <p className="text-sm font-bold text-slate-500 uppercase tracking-wider">
          {activeCategory === 'All' ? '전체' : activeCategory} API — {visibleApis.length}개
          {activeCategory !== 'All' && (
            <span className="text-slate-300"> / 총 {API_LIST.length}개</span>
          )}
        </p>
      </div>

      {/* API 카드 그리드 */}
      {visibleApis.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-slate-400 bg-white rounded-2xl border border-slate-200">
          <Search size={28} className="mb-2 text-slate-300" />
          <p className="text-sm font-bold">검색 결과가 없습니다.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
          {visibleApis.map(api => (
            <ApiCard key={api.id} api={api} />
          ))}
        </div>
      )}
    </div>
  );
}
