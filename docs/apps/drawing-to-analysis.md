# DrawingToAnalysis (LugShell)

> 2026-11-19 루트 `CLAUDE.md` 에서 그대로 옮긴 기록이다(한도 초과 정리). 규칙 요약은 `CLAUDE.md` 에 남아 있고, 진행 기록과 상세는 여기에 이어 쓴다.

### DrawingToAnalysis — 새 러그 엔진(LugShell) 연결 (2026-11-10~, WorkBench `5af8bfd`·`32e316f`)

엔진 저장소 `WorkBenchSubModule\DrawingToAnalysis`(로컬 git, 원격 없음)에 LugShell 을 `lugshell/` 로 병합했다(git subtree) — 상세는 그 저장소 CLAUDE.md '★LugShell 병합'.
사내 치공구표준집 L형(lap) 러그 실도면을 읽는다: 선 글자 인식 → 치수 연결 → 설계 JSON(`review[]`) → gmsh 메시·BDF(하중 케이스 3개 + lap 구역 고정) → 수계산.
- exe: `DrawingToAnalysis.exe lugshell --pdf … --out-dir … --page N --src-name <원래 이름>` (gmsh DLL 포함, 123 MB). 결과 = `lug_design.json`·`lug_trace.json`·`lug_model.bdf`·`mesh_preview.png`·`lug_report.json`·`lug_handcalc.json`, 종료 코드 2 = 지원 안 하는 형식, 3 = 모델 검증 실패.
- 백엔드 `drawing_to_analysis_service.py`: Lug 모드에서 `engine_supports_lugshell(exe)`(`--help`, exe 수정 시각 캐시)가 참이면 새 명령, 아니면 옛 `all` — **서버 반영 순서가 바뀌어도 안 깨진다**. `result_info.engine='lugshell'` + `lugshell` 요약(review·핵심 치수·수계산 최대 UC). 변환 요청에 `page`.
  해석 `use_model_loads=true` = BDF 하중·경계 그대로, 출력 요청만 F06 인쇄(`with_print_outputs`, CORNER 응력 요청은 빠짐). 시험 `tests/test_drawing_lugshell.py`.
- 화면 `DrawingToAnalysis.jsx`: 쪽 번호 칸 · 새 엔진 결과면 `components/analysis/LugshellReviewPanel.jsx`(확인 항목) + [모델 하중으로 해석], 옛 파라미터·하중/경계 탭 숨김, Y↔Z 표시 교환 안 함(모델이 처음부터 X-Z).
- 확인(70): 백엔드 작업 함수를 실제 exe·Nastran 으로 끝까지(L-25: 변환 성공 → 해석 3케이스, 최대 VM 220.7/225.2/275.8) · 프론트 빌드·유틸 시험 437 · lugshell 회귀 17. **WorkBench 앱 안 화면은 눈으로 확인 안 함.**
- InHouse 70 교체: `InHouseProgram\DrawingToAnalysis\DrawingToAnalysis.exe`(백업 `.bak_20261110_before_lugshell`). **145 반영**: exe 교체(git 미추적) + `git pull`·재시작(백엔드) + 다음 WorkBench exe(화면). 서버 실도면 PDF 는 업로드 경로로 평문이 된다.
- 판정 기준(D4)은 2026-12-04 사용자 결정으로 정했다: 허용응력 = Mild Steel fy / 안전율(기본 1.67, 범위 1~5), 전단과 용접은 ÷√3, 지압은 ×1.5. 치수 작업 '하중 및 경계' 단계의 안전율 칸 → `run-params` 의 `safety_factor` → 백엔드 `lug_criteria()` 가 설계 JSON `criteria` 로 넣는다(엔진 exe 수정 없음). 결과 화면의 케이스 표에 허용응력과 UC(FE 최대 von Mises 그대로, 국부 응력 포함) 칸이 생긴다. 도면 자동 읽기 첫 결과는 엔진 임시 기준 그대로이고 '엔진 임시 기준, 참고값'으로 보인다. 기준 원문은 업무 지식 `domain/lug-analysis.md`.
- lap 구역 경계(D6)와 DAF, 하중 각도, 핀 지름은 아직 임시값이다. 화면 '확인 항목'에 그대로 보인다.
- **D형 러그 (2026-11-12, 엔진 `b04908e`)** — 템플릿 `d_type_lug` 로 치공구표준집 D-25·D-35 가 '바로 변환'(색인 7종). 엔진 `lugshell --template` 기본값이 `auto`(L형 → D형 순으로 시도)라 **백엔드 수정 없음**.
  D형 모델 = 본판 + 덧판 2 + 브래킷 4, 갑판 없이 바닥 고정. 하중 4케이스(수직·면내 45°·90°·면외 10°)·DAF 1·용접 없음은 '확인 항목'. 수계산 하단 단면은 브래킷 밑변 합성(D-25 최대 UC 0.48, 예전 식이면 1.70 NG).
  확인(70): exe 로 D-25·D-35·L-25(UC 0.77 그대로)·D-16(종료 2), 백엔드 `lugshell_summary`·`with_print_outputs` → Nastran FATAL 0. 앱 안 화면은 눈으로 확인 안 함.
  70 InHouse exe 교체 sha256 14e53f0a…(백업 `.bak_20261112_before_dtype`, 리뷰 반영 뒤 다시 빌드). **145**: exe 교체 + `git pull`(색인 `DrawingBook/book_index.json`, 재시작 불필요).
  같은 날: Nastran 은 한글·작은따옴표가 든 폴더 이름에서 FATAL 1019(파일 못 엶) — 백엔드 작업 폴더는 영문이라 무관, 손으로 돌릴 때만 주의.
- **D-50~D-100 추가 (2026-11-12 오후)** — 옆이 오목 원호인 D형 4종이 '바로 변환'(색인 11종). 백엔드 수정 없음(색인과 시험 기대 목록만).
  D-75·D-85 는 도면이 축척대로 그려지지 않아 값은 글자, 기하 대조 어긋남이 '확인 항목'에 많이 뜬다(`scale_nts`). 자중은 네 장 모두 1~2% 안.
  **D-16 은 지원 안 함으로 막았다**(브래킷 2장이 앞뒤로 엇갈린 형식 — 4장 모델로 잘못 만들던 것을 숨은선·자중 10% 검사로 차단).
  확인(70): 새 exe 로 D-16(종료 2)·D-25·D-50~D-100·L-25 끝까지, 수계산 최대 UC 0.53/0.62/0.53/0.56, Nastran FATAL 0, 엔진 회귀·백엔드 시험 26건. 앱 안 화면은 눈으로 확인 안 함.
  70 InHouse exe 교체 sha256 b0fc0b5b…(백업 `.bak_20261112_before_dtype_flank` = 14e53f0a…). **145**: exe 교체(b0fc0b5b…) **먼저** → `git pull`(색인).
- **치수 기반 재작도 (2026-11-12, 미커밋)** — 표준집 러그를 치수 파일(`DrawingBook/params/<기호>.json`, 11종)로 두고, 화면에서 3D 형상만 보며 치수를 고친 뒤 [해석 실행] 때만 메시와 해석.
  계획과 화면 흐름 = `docs/plans/2026-11-12-lug-param-catalogue-plan.md`. **도면 찾기 창은 고르기만**, 본창 왼쪽 단계 [치수 | 하중 및 경계 | 결과] + 가운데 [형상 | 해석 결과](`components/analysis/LugParamWork.jsx`),
  [해석 실행] = 변환 뒤 Nastran 자동 이어서, 케이스별 하중 크기 kN(`p_kn` → 그 케이스 swl_t). 사용자가 70 앱에서 끝까지 확인(2026-11-12).
  치수 → 형상은 엔진 `lugshell/lugshell/params/` 를 InHouse `DrawingToAnalysis/lugparams/`(git 미추적, `tools/export_lugparams.py`)로 복사해 백엔드가 import(`services/lug_params.py`). 엔진 params 를 고치면 다시 내보낼 것.
  **145 순서**: InHouse `lugparams/` 폴더 복사 → `git pull` → 백엔드 재시작(새 라우트) → 다음 WorkBench exe. 커밋 전 `hitess-code-reviewer` 미실행, 편집 화면 추가분(강조, 전체 화면, ② 단계)은 눈으로 확인 안 함.
- **T형 5종 · 결과 화면 정리 (2026-11-16, WorkBench `43dee72` · 엔진 `e8ee7b6`, 145 미반영)** — T-15~T-50 손 치수(`params/T-*.json`, 도면 찾기 '치수로 해석'), 면내 α ±180.
  결과 화면 = 응력 먼저, 케이스 요약 표(`SolveCaseSummary`), 늘 펼친 값 표, 행 클릭 = 3D 가 그 요소로(`ShellModelViewer` `focusRequest`/`onFocusDone`). 상세 = 계획 문서 'T형 진행'.
  ⚠ Job Center 조회(`GlobalJobPoller`)는 이제 최대 30분(`POLLING_POLICY.globalJobMaxRetries`) — 예전 3분에서 포기하면 그 Failed 가 페이지 저장 상태로 전해져 페이지 조회까지 멈추고 근거 없는 실패가 떴다(모든 앱 공통).
  ⚠ 이 서비스의 자식 실행(엔진 exe, bridge, Nastran)은 `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` — 서버 콘솔 창의 Ctrl+C 에 bridge 가 0xC000013A 로 죽어 모델 JSON 없이 '성공'한 일(11-16). 다른 서비스는 아직 그대로.
  **145 순서**: InHouse `DrawingToAnalysis.exe`(sha256 dfef832b…) + `lugparams/`(0.2) 먼저 → `git pull` + 재시작 → 새 exe.
- **T-5, T-10 과 A-15~A-50 (2026-11-17)** — 새 형식 `t_tilted_lug`(엔진 `254aacf`, WorkBench `d6e6f32`), `a_type_lug`(엔진 `d48a85c`, 12-02 커밋). 상세 = 계획 문서 'T-5 · T-10', 'A형' 절.
  치수 파일만 늘고 exe 는 그대로다(설계 JSON 은 서버가 만들어 `lugshell --design` 에 넘김) — 145 는 T형 exe 뒤 `lugparams/` 만 다시 복사(0.4).
  손 치수 자중 3% 규칙의 첫 예외: A-20(−6.4%), A-40(+8.0%)은 형상이 PDF 벡터와 맞아 도면 자중 표기 오차로 보고 `drawing_mass_note` 에 이유를 적는다(시험이 그때만 10%).
  치수가 없는 기하(기울기, 따낸 자리)는 PDF 벡터(`page.get_drawings()`)로 잰다 — 이 세션의 방법.
- **B형 B-5~B-25 (2026-12-02, 엔진 `95d7507`)** — 새 형식 `b_type_lug`, 벽 + 바닥 두 변 고정(엔진 새 경계 `region_u`), B-20, B-25 는 끝판 ②. 상세 = 계획 문서 'B형' 절.
  ⚠ **이번에는 exe 도 바뀐다**(벽 고정, 판 한 장 메시 결함 수정). 145 는 InHouse exe(sha256 66d02a58…) + `lugparams/`(0.6, D형 소형까지) → `git pull` → 재시작. 옛 exe 면 B형 해석 요청이 409('엔진이 옛 버전') 로 막힌다.
  수계산 하단 단면은 바닥 변만 봐서 판 한 장인 B-5~B-15 는 면외 15° 에서 NG(1.94~2.25) — 벽 용접을 넣는 식은 판단 필요.
- **D형 소형 D-2, D-5, D-8, D-16 (2026-12-02, 엔진 `95d7507`)** — 새 형식 `d_small_lug`, D-16 은 엇갈린 브래킷 2장(예전 자동 읽기가 막던 장). 상세 = 계획 문서 'D형 소형' 절.
  D-8 도면 자중은 16t 값이라 재료표 18~20t 와 어긋남(18t 로 해석, 확인 항목). 색인 'D-8P' → 'D-8B'(도면 표제란). 판 한 장 러그는 새 exe 필요(옛 exe 면 409).
- **D-R 곡가공 러그 4종 (2026-12-02, WorkBench `a16f79b`)** — D-25-25R, D-35/50/75-55R(35R, 25R 같은 파일). 도면이 '곡가공 외 D-xx 와 동일'이라 기본 D-xx 치수를 복사하고 **평판 바닥으로 근사**(사용자 결정, 깎인 깊이 3~33 mm). 엔진, exe 변경 없음 — 145 는 `git pull` 만. 상세 = 계획 문서 'D-R' 절.
- **TD형 TD-30~TD-50 (2026-12-02, 엔진 `c985c0c`, WorkBench `a16f79b`)** — 새 형식 `td_type_lug`(lugparams 0.7). 구멍이 둘이라 '하중 거는 구멍'(1 = 머리, 2 = 왼쪽)으로 골라 한 번씩 해석, 브래킷은 덧판 바깥 면에 붙음. 기본 하중 케이스가 치수에 따라 바뀌는 첫 형식이라 화면도 고침. exe 변경 없음 — 145 는 `lugparams/` 0.7 → `git pull` → 재시작 + 프론트 재배포. 상세 = 계획 문서 'TD형' 절.
- **E형 E-5 와 A형 빈틈 (2026-12-03, 미커밋)** — 새 형식 `e_type_lug`(lugparams 0.8, 네모 판 한 장 + 가운데 구멍). 도면 12~15t 중 12t 로 두어 수계산 면외 10° 하단 UC 1.41 NG(15t 면 0.93). 12t 는 2026-12-04 사용자 결정. 같은 판에서 A형 브래킷 검사 보강, 핀 지름 0 < 핀 < 구멍을 모든 형식 공통 검사로. 판 한 장이라 exe 66d02a58… 필요(옛 exe 면 409). 145 는 `lugparams/` 0.8 → `git pull` → 재시작, 화면 수정 없음. 러그 본체 형식은 이것으로 다 됨. 상세 = 계획 문서 'E형' 절.
  - 70 앱 화면 확인(2026-12-04, 개발 서버): E-5, B-5, B-20, D-16, TD-40(하중 구멍 1과 2) 모두 치수 → 하중 → Nastran 해석까지 됨. 구멍 2로 바꾸면 케이스가 0, −45, −90, 면외 15° 로 바뀌고 화살표가 왼쪽 구멍으로 감.
  - ⚠ 같은 날 70 C: 의 도면집 PDF(`PdfCatalogue/Book/ToolStandard_2018_FINAL.pdf`)가 **Microsoft IRM 보호 PDF**(`%PDF-2.0` 표지 1쪽 + `MicrosoftIRMServices` 암호 첨부)로 바뀌어 있었다. 머리가 `%PDF` 라 DRM 검사는 통과하고 판 검사(`edition_problem`, sha256)에서 막혀 '색인을 만든 판과 다릅니다' 경고가 뜬다. 70 에서는 표준집 그림과 PDF 변환이 안 되고 치수 해석은 된다. UNC UnLock 원본은 평문(색인 sha256 과 같음).
- **러그 판정 안전율 (2026-12-04, 미커밋, 치공구 작업은 여기서 멈춤)** — 기준 원문은 위 D4 줄. 화면 문구는 재질 이름 없이 "fy 235 ÷ 안전율 1.67"(엔진 기준 이름 `허용응력 fy/안전율 <값>`). `lugshell-redo` 는 기준이 바뀌면(임시 → 안전율, 안전율 변경) review 와 `lug_user_edits.json` 에 `criteria` 한 줄을 남긴다(`set_lug_criteria`).
  - 확인: 백엔드 러그 시험 49, `npm run build`, 프론트 시험 628 통과. 70 앱 B-5 에서 안전율 1.67/2/1.5 → 허용응력 141/118/157, LC5 UC 1.32/1.58/1.18(185.1 MPa ÷ 허용응력과 일치). `hitess-code-reviewer` 막아야 함 0(고치면 좋음 1, 2 반영, 3 = 문서 같이 커밋).
  - 확인 안 함: 재질 문구 변경 뒤 화면, PDF 자동 읽기 결과에서 다시 만들기 때 기준 변경 줄. 첫 탭에서 결과 직후 화면이 75초 넘게 멈춘 일이 한 번 있었고 새 탭에서는 재현 안 됨(원인 모름).
  - 커밋 범위(사용자 요청 시): WorkBench = 러그 판정 코드 10개 + `test_drawing_lugshell.py` + E-5 치수 파일과 `book_index.json` + `CLAUDE.md` 사본 동기화 표 + 이 문서 + 계획 문서. 엔진 저장소(원격 없음) = `etype.py`(새 파일), `atype.py`, `params/__init__.py`, `tools/regress.py`, E-5 예제. 빼는 것 = `config.js`, IRM 으로 바뀐 PDF 13개, 엔진 `testdata/pdf`, 다른 세션 PSA 변경.
  - 145 반영은 치공구 자동화를 마칠 때까지 하지 않음(사용자 결정). 할 때 순서 = InHouse `lugparams/` 전체 → `git pull` + 재시작 → 프론트 재배포.
