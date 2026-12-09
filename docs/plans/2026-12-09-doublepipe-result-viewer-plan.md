# 이중관 PSA 3D 결과 뷰어 연동 계획

> 작성 2026-12-09. 상태: **구현 완료(미커밋), 145 미반영.** 구현 기록과 확인 범위는 `docs/apps/doublepipe-psa.md` '3D 결과 뷰어' 절.
> 계획과 달라진 점: 브라우저 새 탭 대체 경로는 넣지 않았다(보안, Codex 검토). 캐시는 결과 파일 시각이 아니라 입력 전체(LC 파일 목록, CSV, inp, 보고서)의 서명으로 판정한다.
> 대상: 이중관 구조 연료배관 해석 > All Load Cases 탭. Stress Analysis 가 끝나면 '3D 결과 뷰어' 버튼이 켜지고, 누르면 WorkBench 가 별도 창에 결과를 띄운다.
> 뷰어 원본: PipeViewer3D 0.3.0 (`pipe3d_viewer.py`, `pipe3d_results.py`, `assets/`). 받은 곳 `E:\D_Drive\02_Structure_department\08_2026\41_PipeVIewerUpdate\PipeViewer3D`.

## 결정 (2026-12-09 사용자)

- **사용자 PC 에 내려받지 않는다.** Studio 처럼 zip 을 받아 설치하는 방식이 아니다. 서버가 HTML 을 만들고, WorkBench 가 그 HTML 을 별도 창에 띄운다.
- 사용자 PC 에 남는 것은 창을 연 동안 메모리에 있는 HTML 뿐이다(디스크에 쓰지 않음, DRM 영향 없음).

## 왜 이 구조인가

- 뷰어는 엔진 작업 폴더를 그대로 읽는다(`<LC>.inp`, `<LC>_iter02.dat`, `<LC>_stress.txt`, `<LC>.txt`). 엔진은 이 파일을 지우지 않는다(2026-12-09 엔진 소스 검색).
- 필요한 것은 Python 3.8 + numpy 뿐이고 145 `PSA_Python38` 에 numpy 1.24.4 가 있다. 145 는 이미 이 Python 으로 소스 모드 운영 중.
- 결과는 HTML 한 파일(1~2.4 MB)이라 3D 렌더링은 사용자 PC 의 창(WebGL)에서 일어나고 서버는 생성만 한다(수 초).

## 구성

1. **배치** `InHouseProgram/DoublePipe/PipeViewer3D/` — 원본 그대로(git 밖, 145 수동 복사). 엔진처럼 고치지 않고 새 판이 오면 폴더째 덮어쓴다.
2. **어댑터** `InHouseAdapters/doublepipe_psa/pipeviewer_entry.py` (git 추적)
   - `load_material_func()` 를 엔진 폴더 `FuelLine_ASME_Code.py` 로 바꿔 끼운다. 원본은 `HERE.parents[1]/Y2025-…/FuelLine_ASME_Code.py` 를 찾아서 WorkBench 배치에서는 물성 칸이 빈다.
   - `build_html` 결과를 가로채 DRM 이 감싸지 않는 이름으로 저장한다.
   - 원본 `main()` 을 그대로 부른다(개발자가 main 흐름을 바꿔도 따라감).
3. **백엔드** `services/doublepipe_viewer_service.py` + `POST /api/doublepipe/psa-viewer {path}`
   - 경로 검사는 `/psa-model` 과 같다(userConnection 안, `assert_current_user_can_access_path`).
   - CSV = 짝 `.inp` 가 있는 CSV(`doublepipe_inp_model.find_base_inp` 와 같은 규칙).
   - 캐시: 만든 HTML 이 결과 파일보다 새것이고 뷰어 판이 같으면 재사용.
   - Python = `DOUBLEPIPE_PSA_PYTHON`(없으면 70 `outputs/PSA_Python38`). 60초 제한, 콘솔 창 없음.
   - 종료 코드 2 → 422(뷰어의 `[오류]` 줄), 그 밖 → 500. 결과 머리가 `<!DOCTYPE` 가 아니면 500(DRM 의심).
   - 응답 = HTML 바이트. `GUARDED_ROUTES` 는 `/api/doublepipe/` 접두로 이미 등록됨.
4. **Electron** IPC `pipeViewer:open({title, html})`
   - main 이 HTML 을 메모리에 두고 전용 partition 의 사용자 프로토콜로 독립 BrowserWindow 에 띄운다(data URL 은 2 MB 한도라 못 씀).
   - sandbox, preload 없음, 이동과 `window.open` 막음, CSP `connect-src 'none'`(외부 통신 없음 보장).
   - 같은 작업이면 창 재사용, 창을 닫으면 메모리 해제. 웹 모드(브라우저 개발)는 Blob URL 새 탭으로 대체.
5. **프론트** 해석 완료 카드(보고서 다운로드 아래)에 '3D 결과 뷰어' 버튼. 활성 조건 = `psaReportPath` 있음 + 해석 중 아님. 첫 화면 해시 `#res=1`.
6. **2단계** My Projects 의 지난 PSA 기록 상세에도 같은 버튼(`result_info.work_dir`).

## 시험

- 70 은 Abaqus 가 없어 결과 폴더가 없다(userConnection 에 `_stress.txt` 0개). **145 의 완료된 PSA 작업 폴더 하나를 70 으로 가져와야** 백엔드부터 창까지 실측할 수 있다.
- 백엔드 단위 시험: 경로 거절, CSV 찾기, 캐시, 종료 코드 매핑(가짜 python 스크립트).

## 배포 영향

- InHouse 수동 복사: `PipeViewer3D\` 폴더.
- 백엔드 `git pull` + 재시작(라우터 추가).
- WorkBench exe 새 판(프론트와 Electron IPC).

## 연구원 확인요청 문서(§6)에 줄 답

- 1번 배포 형태: exe 패키징 불필요. 서버는 `PSA_Python38` 로 소스 실행.
- 3번 제공 방식: 다운로드가 아니라 WorkBench 별도 창.
- 9번 결과 연동: 해석이 끝난 작업 폴더를 그대로 쓴다(지워지거나 옮겨지지 않음).
