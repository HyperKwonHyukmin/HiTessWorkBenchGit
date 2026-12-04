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
