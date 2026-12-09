# 이중관 연료배관 PSA

> 2026-11-19 루트 `CLAUDE.md` 에서 그대로 옮긴 기록이다(한도 초과 정리). 규칙 요약은 `CLAUDE.md` 에 남아 있고, 진행 기록과 상세는 여기에 이어 쓴다.

### 이중관 연료배관 PSA — 엔진은 외부 연구원 소유, WorkBench 개조는 어댑터로 분리 ★엔진 수정 금지

이중관 연료배관 응력해석(PSA) 엔진(`InHouseProgram/DoublePipe/Piping Stress Analysis for all load cases/`)은
**사내 다른 연구원이 개발**한다. 과거에는 WorkBench 실행에 필요한 개조(DRM 우회·인코딩·CLI 규약)를
엔진 소스에 직접 넣어서, 연구원이 새 버전을 줄 때마다 개조가 유실됐다
(실제 사례: `FuelLine_PSA_Report.preload_template()` 의 `_MEIPASS`/`report_template.bin` DRM 폴백이
2026-08 신규 엔진에서 통째로 사라짐 → 서버에서 빈 워크북 보고서).

- 🚫 **`Piping Stress Analysis for all load cases/` 는 수정하지 않는다.** 새 버전이 오면 폴더째 덮어쓴다.
- ✅ WorkBench 개조는 전부 **어댑터**에 있다: `HiTessWorkBenchBackEnd/InHouseAdapters/doublepipe_psa/`
  (**git 추적** — 이력이 남는 것이 이 설계의 핵심). 상세: `README.md` +
  `docs/superpowers/specs/2026-08-28-doublepipe-engine-adapter-design.md`
  - `shims/` — 엔진 무수정 런타임 주입: openpyxl `load_workbook` DRM 폴백 / `MergedCell.value` 쓰기 무시 /
    `subprocess.Popen` 인코딩 교정 + `ask_delete=OFF` / stdout UTF-8.
  - `cli.py` — 연구원 `Main.py` 를 대체하는 진입점(`--load-cases` 규약은 기존 exe 와 100% 동일).
  - `patches.py` — shim 으로 못 뚫는 **엔진 로직 버그 fix** 만 선언적으로. 앵커 불일치 시 빌드 중단.
    새 항목을 넣기 전에 "shim 으로 못 하나?"를 먼저 볼 것.
- **exe·서식 템플릿 위치가 바뀌었다**: `InHouseProgram/DoublePipe/HiTessAdapter/` (엔진 폴더 밖).
  엔진 폴더를 덮어써도 지워지지 않게 하려는 것. 백엔드는 어댑터 폴더 → 구 엔진 폴더 순으로 폴백 탐색한다
  (`doublepipe_psa_service._resolve_psa_exe`).
- **엔진 갱신 = 145 엔진 폴더에 파일만 바꿔 넣기 (2026-11-26 구조 변경)**: 어댑터는 해석 흐름을 따로 갖지 않고 엔진 `Main.run_pipeline(csv_path)` 를 그대로 부른다(`hitess_adapter/cli.py`).
  Load Case 선택만 Main 이 쓰는 `HeadClass_01` 을 하위 클래스로 바꿔 끼워 처리한다(`LC_name`, `LC_name_iter01`, `LC_name_iter02`, `filename`, `datname` 을 선택한 LC 만 남김).
  그래서 개발자가 Main.py 흐름이나 보고서 함수를 바꿔도 145 에 `.py` 를 넣으면 다음 해석부터 반영된다(재시작, 재빌드 없음).
  **개발자와 지킬 약속 두 가지**: ① `Main.py` 에 `run_pipeline(csv_path)` 와 `HeadClass_01` 이름을 유지 ② `HeadClass_01` 인스턴스의 위 다섯 목록 속성 유지. 이것이 깨지면 해석이 이름을 찍고 실패한다.
  `patches.py` 7건은 옛 엔진 보호용으로 남긴다(새 엔진은 패치를 거치지 않는다). 새 흐름 판정 기준은 `Main.py` 에 `run_pipeline` 과 `make_report_pro` 가 함께 있는지다 — 10월 옛 엔진에도 `run_pipeline` 은 있어 그것만으로는 못 가른다(2026-11-26 리뷰). Load Case 선택이 적용되지 않으면 경고가 아니라 실패로 끝낸다. 새 패키지를 쓰면 `PSA_Python38` 에 넣어야 한다(70 에서 다시 만들어 폴더째 복사).
  `Main.py` 가 없거나 `run_pipeline` 이 없는 옛 엔진은 어댑터 자체 흐름(`run_adapter_pipeline`, `make_report()`)으로 돈다.
  **엔진 폴더 그대로 실행(2026-11-26 사용자 지시)**: 소스 모드에서 엔진 `Main.py` 에 `run_pipeline` 이 있으면 `psa_main` 이 엔진 사본(`build/runtime`), 패치, 서식 shim 을 모두 건너뛰고 엔진 폴더에서 바로 import 한다(한글 출력용 console shim 하나만, `__pycache__` 안 씀). WorkBench 코드가 더하는 것은 Load Case 선택뿐이다. `Piping Stress Analyiss for selected load cases` 폴더는 쓰지 않는다.
- **보고서 서식(2026-11-26)**: 새 엔진은 `make_report_pro` 가 서식 없이 보고서를 직접 만든다(엔진 폴더에 `Report for PSA.xlsx` 없음, 로고 `report_logo.png`, ISO 도면은 matplotlib).
  소스 모드에서 엔진 `Main.py` 가 `make_report_pro` 를 쓰면 백엔드가 서식 준비를 건너뛴다(옛 서식을 넣어 두면 해석이 실패해도 '보고서 있음'으로 보였다).
  옛 `make_report()` 엔진이면 엔진 폴더 서식 xlsx 를 1순위로 쓰고 `HiTessAdapter/report_template_source.bin` 에 갱신해 둔다(exe 짝 `report_template.bin` 은 건드리지 않음). DRM 에 감싸져 못 읽으면 `.bin` 으로 내려가며 경고를 남긴다. exe 모드는 예전처럼 `.bin` 1순위.
- **145 반영 순서**: 엔진 폴더 복사를 먼저, `git pull` + 재시작을 나중에. 반대로 하면 옛 엔진이 패치 없이 돈다(옛 엔진은 패치 7건이 필요했다).
- **배포 상태(2026-11-26)**: 70 에 새 엔진(연구원 11-26 판, `make_report_pro`, ISO 도면) 배치, 어댑터 위임 구조와 서식 처리 변경은 **미커밋**. 이중관 시험 109 통과 / 1 건너뜀. 70 은 Abaqus 가 없어 inp 생성과 LC 선택까지만 실측, `make_report_pro` 는 단독 실행으로 보고서 생성 확인.
  남은 일: 커밋, 푸시 → 145 엔진 폴더 교체(`.bak_20261126` 으로 rename 후 복사) → ⟳ Update + 재시작 → 145 `PSA_Python38` 의 matplotlib, PIL import 확인 → 해석 1회(로그 `[어댑터] 엔진 Main.run_pipeline 으로 실행합니다`, 보고서 ISO 시트). `HiTessAdapter\` 폴더는 손대지 않는다(exe 비상 복귀용).
  ⚠ **이 변경이 145 에 들어가기 전까지 145 는 `HiTessAdapter\report_template.bin` 이 있어야 보고서가 나온다**(지금 145 커밋판 `c203a7d` 은 옛 `make_report()` 흐름이라 그 서식을 읽는다). 2026-11-26 145 에서 그 폴더를 지웠더니 보고서가 안 나왔다 — 복원 필요. 새 판에서는 소스 모드가 이 폴더를 읽지 않는다.
- ⚠️ 엔진 폴더의 `Report for PSA.xlsx` 는 dev PC 에서 **DRM 암호화(HHIDRMC, +4096B)된 상태**로 존재한다.
  `prep.py` 가 PK 검사로 걸러 `HiTessAdapter/report_template.bin`(PK 정상 사본)으로 폴백한다.
- ⚠️ **exe 모드에서는 엔진 `.py` 만 서버에서 바꿔서는 반영되지 않는다** (2026-10-23 확인). 코드가 빌드 때
  `HiTessAdapter/PSA_AllLoadCases.exe` 안에 묶인다 — 위 '새 엔진 수령 절차' ②~④ 를 거쳐야 한다.
  `Piping Stress Analyiss for selected load cases/` 폴더는 **백엔드가 참조하지 않는다** — 엔진을 고칠 곳은 `...for all load cases/` 다.
- **소스 직접 실행 모드 (2026-10-26)** — `.env` `DOUBLEPIPE_PSA_PYTHON=<엔진 의존성 있는 Python 3.8>` 이면 exe 대신
  `python -u InHouseAdapters/doublepipe_psa/psa_entry.py` 로 돌아 **엔진 `.py` 수정이 다음 해석부터 반영**된다(재빌드·재시작 없음).
  어댑터 `runtime.py` 가 실행 때 엔진 사본(`build/runtime/<지문>`)에 `patches.py` 를 적용하고, 앵커 불일치면 종료 코드 3 으로 실패한다.
  줄을 지우면 exe 로 롤백, 경로가 틀리면 503(조용히 exe 로 돌지 않음). 상세: 어댑터 `README.md` '소스 직접 실행 모드'.
  145 용 Python 은 **휴대용 폴더 `PSA_Python38`**(70 의 Python 3.8.10 설치 폴더 + `.venv38` site-packages, PyInstaller 제외, 274MB)을
  `InHouseProgram/DoublePipe/PSA_Python38/` 에 폴더째 복사해 쓴다(145 에서 설치·pip 불필요, zip 은 DRM 이 암호화하므로 폴더째).
  70 원본: `outputs/PSA_Python38/`(git 미추적). 다시 만들 때도 같은 방식으로 한다.
  배포 상태(2026-10-26): v1.6.28(`c203a7d` 기능 · `e9e3024` 버전) 푸시·exe 빌드. 70 은 휴대용 Python 으로 inp 생성까지만 실측(Abaqus 없음).
  **145 는 소스 직접 실행 모드로 운영 중**(2026-11-26 사용자가 145 `.env` 로 확인): `DOUBLEPIPE_PSA_PYTHON=C:\KHM\HiTessWorkbench\HiTessWorkBenchGit\HiTessWorkBenchBackEnd\InHouseProgram\DoublePipe\PSA_Python38\python.exe`.
  그래서 145 는 `PSA_AllLoadCases.exe` 를 쓰지 않고 `...for all load cases/` 의 `.py` 를 해석마다 읽는다(엔진 `.py` 를 145 에 복사하면 다음 해석부터 반영).
  70 은 `.env` 에 이 줄이 없어 exe 모드다(`HiTessAdapter/PSA_AllLoadCases.exe`, 2026-09-22 빌드라 그 뒤 엔진 수정이 안 들어갔을 수 있음).
- **보고서 다운로드 'Network Error' (2026-10-26, `095ce51`)** — 145 에서 소스 모드로 돌린 해석의 `Report for PSA.xlsx` 받기가 화면에 `Network Error` 만 남기고 실패했다.
  145 작업 폴더의 보고서는 **DRM 에 감싸져 있었고(`HHIDRMC`) 같은 폴더의 csv·inp·txt·odb 는 평문** — DRM 이 xlsx 만 감싼다.
  `FileResponse` 가 Content-Length 를 stat 크기로 약속해 실제 바이트와 어긋난 것으로 보고 `/api/download` 를 **길이 없는 chunked 전송**으로 바꿨다
  (잠긴 파일 409 · 폴더 404 · 기록은 열린 뒤). **145 반영(⟳ Update) 후 실제로 풀리는지 확인 안 함.**
  exe 모드 때도 보고서가 감싸졌는지(= 소스 모드 전환 탓인지)는 미확정 — 오늘 이전 145 이중관 작업 폴더의 xlsx 머리가 `PK` 면 소스 모드(python.exe 저장) 탓이다.

### 3D 결과 뷰어 — PipeViewer3D (2026-12-09)

- All Load Cases 탭에서 해석이 끝나면 보고서 다운로드 아래 **'3D 결과 뷰어'** 버튼이 켜진다(조건은 보고서 버튼과 같음: `psaReportPath` 있음, 해석 중 아님). 누르면 서버가 HTML 을 만들고 WorkBench 가 별도 창에 띄운다. 사용자 PC 에 받는 것은 없다(Studio 처럼 zip 설치 아님).
- 뷰어 원본 PipeViewer3D 0.3.0 은 **외부 연구원 소유라 고치지 않는다**. `InHouseProgram/DoublePipe/PipeViewer3D/` 에 원본 그대로(git 밖, 145 수동 복사), 새 판이 오면 폴더째 덮어쓴다. 감싸는 곳은 어댑터 `InHouseAdapters/doublepipe_psa/pipeviewer_entry.py` 하나.
  - 재질표: 원본은 연구원 저장소 배치(`HERE.parents[1]/Y2025-…/FuelLine_ASME_Code.py`)를 찾아 WorkBench 에서는 물성 칸이 빈다. 어댑터가 PSA 엔진 폴더의 `FuelLine_ASME_Code.py` 로 바꿔 끼운다.
  - 출력: 원본 `build_html()` 결과를 가로채 작업 폴더 `_pipeviewer/<CSV 이름>_3D.htmldata` 에 쓴다(원본이 쓰는 .html 은 OS 임시 폴더에 두고 지움).
  - 원본 `main()` 을 그대로 부른다. 연구원이 `main`, `build_html`, `load_material_func` 이름을 바꾸면 어댑터를 같이 고쳐야 한다.
- 백엔드: `POST /api/doublepipe/psa-viewer {path}` → `services/doublepipe_viewer_service.py`. 경로 검사는 `/psa-model` 과 같은 `_psa_job_dir`.
  - 입력 CSV = 짝 `.inp` 가 있는 CSV → `_Y-15000.csv` → CSV 가 하나뿐일 때.
  - Python = `DOUBLEPIPE_VIEWER_PYTHON` → `DOUBLEPIPE_PSA_PYTHON`(145 운영 중) → `InHouseProgram/DoublePipe/PSA_Python38` → 70 `outputs/PSA_Python38`. numpy 만 필요. 120초 제한(`DOUBLEPIPE_VIEWER_TIMEOUT`).
  - 저장해 둔 HTML 은 뷰어 원본, 어댑터, 재질표(지문)와 입력(LC 결과 파일 목록, CSV, 기본 inp, 보고서 xlsx 의 크기와 시각)이 그대로일 때만 다시 쓴다.
  - 종료 코드 2 → 422(뷰어의 `[오류]` 줄), 그 밖 → 500, 시간 초과 → 504, 결과 머리가 HTML 이 아니면 500(DRM 의심). 뷰어의 `[경고]`(위치 일치율 낮음 등)는 응답 `warnings` 로 화면 로그와 토스트에 띄운다. 실행 기록 `_pipeviewer/pipeviewer.log`.
- Electron: `electron/pipe-viewer-window.js`, IPC `pipeViewer:open({key, title, html})`(본체 창에서만). HTML 을 디스크에 쓰지 않고 메모리에 두고 전용 스킴 `hitess-pv://`(persist 세션 `pipe-viewer`)로 띄운다(data: URL 은 2 MB 한도라 큰 모델이 안 열림, C: 에 쓰면 DRM 이 감쌀 수 있음).
  - 창은 sandbox, preload 없음, CSP `connect-src 'none'`(외부 통신 없음), 새 창과 다른 주소 이동 막음. 같은 작업이면 창 재사용, 본체가 닫히거나 로그아웃하면 함께 닫힌다(`pipeViewer:closeAll`, 공용 PC 에서 앞사람 결과가 남지 않게).
  - ⚠ `protocol.registerSchemesAsPrivileged` 는 앱에서 한 번만 부를 수 있다. 다른 스킴이 필요해지면 `registerPipeViewerScheme` 의 목록에 합친다.
  - ⚠ 브라우저 새 탭(Blob 주소)으로 대신 열지 않는다. Blob 문서는 본체와 출처가 같아 뷰어 HTML 이 본체 로그인 정보에 닿을 수 있다(원본 뷰어가 CSV 글자를 그대로 `innerHTML` 에 넣음). 옛 exe 나 브라우저는 업데이트 안내만 한다.
- 확인(2026-12-09, 70): 70 에 Abaqus 가 없어 진짜 결과 폴더가 없다. 연구원 샘플 `H3445_해석결과_3D.html` 에 담긴 결과로 엔진 모양의 가짜 작업 폴더(29 LC)를 만들어 어댑터 → 서비스 → Electron 26 과 40 창까지 실행했다(첫 생성 0.65초, 다시 열기 0.01초, L28 101.1% 가 원본 샘플과 같음, 외부 fetch 가 CSP 로 막힘). WorkBench 화면의 버튼은 눈으로 확인 안 함. 145 실제 작업 폴더로는 확인 안 함.
- 배포: 145 에 `InHouseProgram/DoublePipe/PipeViewer3D/` 폴더 복사(`.py`, `assets`) → `git pull` + 백엔드 재시작 → WorkBench 새 exe(프론트와 Electron 변경). 145 는 `DOUBLEPIPE_PSA_PYTHON` 이 있어 Python 설정은 따로 필요 없다.
- 연구원 확인요청 문서(`PipeViewer3D_서버개발자_확인요청.md`) §6 에 줄 답: 1번 exe 패키징 불필요(`PSA_Python38` 소스 실행), 3번 다운로드가 아니라 WorkBench 별도 창, 9번 해석이 끝난 작업 폴더를 그대로 씀.

### PIPING ISOMETRIC DRAWING (FOR MAKER) — PipeISO.exe (2026-12-02)

- 1단계(Design Inner Support) 화면, 실행 버튼 바로 위. **업로드한 외관 CSV** 를 그대로 넘긴다(사용자 결정, Inner Support 실행 전에도 누를 수 있음).
- 경로: 프론트 `handleGeneratePipeIso` → `POST /api/doublepipe/pipe-iso` → `services/doublepipe_iso_service.py` → `InHouseProgram/DoublePipe/PipeISO/PipeISO.exe "<CSV>" "<userConnection 작업 폴더>"`. 작업 폴더 이름 `<시각>_<사번>_DoublePipeISO`, 실행 기록 `pipe_iso.log`. 성공과 실패 모두 My Projects 에 `DoublePipeFuelLine`, `workflow_step: pipe_iso` 로 기록하고 PDF 경로는 `result_info.iso_pdf`(상세 화면에서 내려받기, `utils/doublePipeProject.js` `isPipeIso`).
- 호출 규약 원문: `InHouseProgram/DoublePipe/PipeISO/PipeISO_개발자_연동_가이드.md`(1.1.0). 두 번째 인자는 가이드의 `C:\KYH\PIPE_ISO` 대신 작업 폴더를 넘긴다(사용자 결정) — 결과를 옮길 필요가 없다.
- ⚠ **stdin 을 파이프로 주고 줄바꿈을 넣어야 한다**(`input=b"\n"`). `CREATE_NO_WINDOW` 로 띄우면 1.1.0 은 끝에 '종료하려면 아무 키나 누르세요' 에서 멈춘다. stdin 을 물려받거나 `DEVNULL` 이어도 멈춘다(2026-12-02 실측, 가이드의 Python 예제 그대로면 120초 시간 초과). 가이드는 '입력 대기 없음' 이라고 적고 있어 개발자에게 알릴 일.
- 종료 코드 2 → 422(엔진의 마지막 `[오류]` 줄을 그대로 보여 줌), 1 → 500, 시간 초과(120초, `DOUBLEPIPE_PIPEISO_TIMEOUT`) → 504, exe 없음 → 503, 실행 자체 실패 → 500. PDF 는 `RESULT:` 줄 경로만 쓰고, 그 경로가 작업 폴더 밖이면 거절한다.
- 배포: `PipeISO\` 폴더 **통째**(exe + `_internal`)를 145 의 같은 경로에 수동 복사(InHouseProgram 은 git 밖, 70 폴더 안 시험용 CSV 와 PDF 는 빼고), 백엔드는 `git pull` + 재시작(라우터 추가).
- DRM: 70 에서 작업 폴더의 PDF 는 디스크에 감싸진다(+4096 B), 파이썬 `read()` 는 평문. 그래서 서비스가 읽은 바이트가 `%PDF` 가 아니면 500('서버 DRM 에 막혔을 수 있음')으로 막는다. 145 에서 이 오류가 나면 가이드 7절대로 `PipeISO.exe`(또는 백엔드 파이썬) DRM 예외 요청.
- 배포 상태(2026-12-02): `1f8a807`(기능, My Projects 기록 포함) + 1.8.0 `ddd541c` 푸시. **145 미반영**(PipeISO 폴더 복사, git pull, 재시작, 1.8.0 exe). 70 은 실제 exe 로 서비스와 HTTP 경로까지 확인, 9091 재시작 뒤 앱 화면과 My Projects 표시는 눈으로 확인 안 함.
- PipeISO 개발자에게 알릴 것: 가이드는 '입력 대기 없음' 인데 콘솔 없이 띄우면 키를 기다린다(가이드 4절 Python 예제 그대로면 시간 초과).
