# Truss Structural Assessment — 입출력 계약

## 기본 정보

| 항목 | 값 |
|------|-----|
| 앱 이름 | Truss Structural Assessment |
| 메뉴 라벨 | `'Truss Structural Assessment'` |
| devStatus | `stable` |
| 카테고리 | `file-based` |
| 기여자 | Kwon Hyuk min |

---

## 입력

| 항목 | 필수 | 형식 | 설명 |
|------|------|------|------|
| BDF 파일 | ✓ | `.bdf` | NASTRAN Bulk Data File (트러스 모델) |
| 하중 케이스 선택 | | UI 체크박스 | BDF 내 정의된 Load Case 중 선택 |

**BDF 최소 요구 카드**: `GRID`, `CROD`/`CTUBE`/`CBAR`, `PROD`/`PTUBE`/`PBAR`, `MAT1`, `FORCE`/`MOMENT`, `SPC`, `SUBCASE`

---

## 실행 exe

| 항목 | 값 |
|------|-----|
| 경로 | `InHouseProgram/TrussAssessment/TrussAssessment.exe` |
| 실행 방식 | `subprocess.Popen([EXE, bdf_path, out_dir])` |
| 서비스 파일 | `app/services/assessment_service.py` |
| 비동기 방식 | ThreadPoolExecutor (job_manager.py), 1.5초 폴링 |

---

## 결과 파일

| 파일명 패턴 | 형식 | 설명 |
|-------------|------|------|
| `assessment_result.json` | JSON | 부재 평가 결과 (loadCases 배열) |
| `*.xlsx` (메모리 생성) | Excel | `assessment_service._json_to_xlsx_bytes()` 로 즉시 변환, 디스크 저장 안 함 |

---

## result_info JSON 스키마

```typescript
{
  input_files:  string[];    // ["userConnection/.../input.bdf"]
  result_files: string[];    // ["userConnection/.../assessment_result.json"]
  summary: {
    totalElements:   number;   // 전체 부재 수
    passCount:       number;   // PASS 부재 수
    failCount:       number;   // FAIL 부재 수
    maxAssessment:   number;   // 최대 평가율
    loadCaseCount:   number;   // 하중 케이스 수
  };
}
```

### assessment_result.json 내부 구조

```typescript
{
  loadCases: Array<{
    id:      number;
    name:    string;
    members: Array<{
      element:       number;
      set:           string;
      property:      string;
      axial:         number;
      bending:       number;
      allowAxial:    number;
      allowBending:  number;
      assessment:    number;  // 최대 평가율 (0~1+)
      result:        "PASS" | "FAIL";
    }>;
    distributionPanels?: Array<{...}>;  // 하중분산판 (옵션)
    sideSupports?:       Array<{...}>;  // 측면 지지 (옵션)
  }>;
}
```

---

## My Projects 재열람

**만료(30일) 전:**
- 부재별 평가율 상세 (AssessmentResultViewerModal)
- 하중 케이스별 필터
- FAIL 부재 강조 표시
- Excel 내보내기 (메모리 변환, DRM 우회)
- BDF 원본 다운로드

**만료(30일) 후:**
- DB의 `summary` (총 부재 수, PASS/FAIL 카운트, 최대 평가율) 조회 가능
- 파일 다운로드 불가 (FileRetentionBadge 회색)

---

## Excel 내보내기 특이사항

`GET /api/analysis/export-xlsx?filepath=...` → `_json_to_xlsx_bytes()`:

- **디스크에 저장하지 않음** → 회사 DRM 소프트웨어 자동 암호화 우회
- `BytesIO` 메모리 내 openpyxl 변환 후 `StreamingResponse`로 반환
- 시트 구성: Load Case별 1개 시트 (SUMMARY + ELEMENT ASSESSMENT + 선택 섹션)
- 스타일: 네이비 헤더(`#002554`), FAIL 행 빨강 강조

---

## 결과 한 폴더에 모두 저장 (2026-12-03, WorkBench 1.8.1)

현업 요청: 3단계 보고서 저장에서 xlsx, f06, op2 를 파일마다 저장 경로를 골라 받던 것을 한 번에 같은 폴더로.

- 버튼 「한 폴더에 모두 저장」: 3단계 카드(`TrussAssessment.jsx`)와 결과 파일 창(`AssessmentProjectModal`, My Projects 에서도 열림) 맨 위. 개별 버튼은 그대로 둔다.
- 흐름: 폴더 선택 창 한 번 → Electron main 이 서버에서 받아 그 폴더에 바로 쓴다(IPC `results:saveBundle`, `electron/result-bundle.js`). 렌더러 메모리를 거치지 않아 큰 OP2 도 받는 대로 디스크에 흐른다. 목록은 `utils/assessmentBundle.js` 가 `result_info` 의 `JSON_`, `F06_`, `OP2_` 키로 만든다.
- 정한 것(사용자, 2026-12-03): 고른 폴더에 바로 저장(하위 폴더 안 만듦), 같은 이름이 있으면 덮어쓰기 전에 한 번 묻는다(Windows 기본 확인 창).
- 지키는 것: 받을 수 있는 경로는 `/api/download`, `/api/analysis/export-xlsx` 두 개, 파일 이름은 경로 성분과 예약 이름을 거름, `<이름>.part` 로 받은 뒤 rename, 한 번에 하나만 저장(동시 저장은 같은 .part 에 겹쳐 씀), 다시 받기의 폴더는 그 실행 중에 사용자가 고른 폴더만.
- 함정: 쓰기 스트림을 만든 뒤 `await` 를 끼우면 파일 열기 오류(쓸 수 없는 폴더)가 리스너 없이 터져 main 오류 창과 멈춤이 난다. `stream/promises` `pipeline` 에 곧바로 넘긴다(리뷰에서 재현, 시험 `result-bundle.test.js`).
- 브라우저(Electron 아님)에서는 버튼을 그리지 않는다.
- 커밋: `1e169ef`(기능), `e88d493`(1.8.1 릴리스). 배포 영향 = exe 재배포.
- 확인 안 된 것: 실제 앱에서 버튼 누르기, 1.8.1 exe 실행, 145(https)에서 수백 MB OP2 받기(크기 일치, .part 안 남음). exe 배포는 사용자 몫.
- 업데이트 안내(2026-12-04): `/updates/2026-12-03-truss-save-all-in-folder`(527142a, 그림 fd8f578 은 Hi-TESS 게시판 2번 요청 글의 캡처). 그 게시판 글에 안내 연결함.

---

## 하중분산판 Sustained 허용하중 오류 수정 (2026-12-07, 엔진)

Hi-TESS 게시판 요청(12-07): LC0(Sustained) 하중분산판 허용하중이 Temporary 와 같게 나옴.

- 원인: 엔진 `LoadDistributionChecker.Run()` 이 허용하중 표를 subcase 번호(키 0 = Sustained, 1 = Temporary)로 찾았다. Sustained 인 subcase 1 이 키 1(Temporary)을 받아, Sustained 값(BF-03 207, BF-02 232, BF-06 280 kN)은 한 번도 쓰이지 않았다. 판넬 종류 고르기(BF-03 → BF-02 → BF-06 → Fail)도 Temporary 기준이었다.
- 수정: 조건(Sustained 여부)으로 값을 고른다. 'subcase 1 = Sustained' 규칙은 그대로.
- 확인: 3321_2tk_moving_04 로 옛 exe 와 A/B — LC0 허용값만 207000/232000/280000 으로 바뀌고 부재평가, SideSupport 는 같음. 이 모델은 반력이 모두 207 kN 미만이라 판넬 종류는 그대로였다. 반력이 207 kN 을 넘는 모델(요청 글의 3635)은 LC0 판넬이 BF-02, BF-06 또는 Fail 로 바뀔 수 있다.
- 영향: 이미 저장된 결과(My Projects)는 옛 JSON 그대로라 다시 해석해야 바뀐다. `TrussModuleAssessment`(stacking) 도 같은 파일을 링크로 쓰므로 다음 빌드부터 같은 규칙이 된다.
- 배포: InHouse `TrussAssessment/TrussAssessment.exe` 교체(git 밖, exe 하나만, 백엔드 재시작 필요 없음). 70 은 12-07 교체(옛 exe = `TrussAssessment.exe.bak-20261207`, 새 sha256 `a75b9574…`), 145 도 12-07 사용자가 교체하고 요청 글 모델(`3635_2tk_261207.bdf`, SUBCASE 1 = loadstep1)로 확인.
- 회신과 안내: 게시판 회신은 사용자가 달았다. 업데이트 안내 `/updates/2026-12-07-truss-sustained-panel-allow`(`ded3273`, 그림 = 요청 글 캡처, Update History 연결). 145 ⟳ Update 뒤 요청 글에 안내 연결이 남았다.
- **정하지 않은 것(사용자 결정 대기)**: DUMMY SUBCASE 1 이 있는 모델은 subcase 1 이 빠져 모든 케이스가 Temporary 로 판정된다. 예: 70 `userConnection/20261203_150100_A476854_TrussAssessment/8276NO1Tank-LV2` = SUBCASE 1 DUMMY, SUBCASE 2 `SUBTITLE = ALL`(LC0), 3~7 `SUBCASE.1~5`. 추천안은 'DUMMY 를 뺀 첫 케이스(LC0) = Sustained'(요청 글도 'Sustain 케이스(LC0)' 라고 씀, DUMMY 없는 모델은 결과가 같음). 정해지면 엔진 `LoadDistributionChecker` 를 고치고 8276 모델로 LC0 만 바뀌는지 A/B, 안내 points 의 'SUBCASE 1' 문장도 고친다.

---

## 오류 유형

| 오류 종류 | 예시 메시지 | 원인 | 대응 |
|-----------|-------------|------|------|
| 입력 오류 | `BDF 파싱 실패: GRID 카드 없음` | 필수 카드 누락 | BDF 검토 (BDF Scanner 활용) |
| 런타임 오류 | `TrussAssessment.exe exit code 1` | 해석 내부 오류 | 로그 파일 확인 |
| 타임아웃 | `Job timeout` | 대형 모델 | 모델 경량화 또는 하중 케이스 분리 |
| 결과 없음 | `assessment_result.json not found` | exe 미정상 종료 | 서버 로그 확인 |

---

## 관련 코드

- 서비스: `app/services/assessment_service.py`
- xlsx 변환: `assessment_service._json_to_xlsx_bytes()`
- 라우터: `app/routers/analysis.py` (`/api/analysis/assessment/request`)
- 페이지: `pages/analysis/TrussAssessment.jsx`
- 결과 뷰어: `components/modals/AssessmentResultViewerModal.jsx`
- exe: `InHouseProgram/TrussAssessment/`
