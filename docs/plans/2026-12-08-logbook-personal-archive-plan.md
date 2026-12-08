# LogBook '나만 보기'와 내 해석 모델 보관함 계획

- 만든 날: 2026-12-08 (WorkBench 세션, LogBook 코드는 읽기만 함)
- 대상 저장소: LogBook(주, 접근 판정과 보관함 화면), WorkBench(보내기 창과 보관됨 표시)
- LogBook 쪽 계획 번호: **82** 로 제안(LogBook 세션이 `docs/plans/2026-12-xx-logbook-82-owner-only.md` 로 옮겨 적는다)
- 상태(2026-12-08): LogBook 1, 2, 4단계 구현(LogBook 세션, 커밋 전) + WorkBench 3, 5단계 구현과 1.8.5 릴리스(`4009864`, `8280bdf`). 145 반영과 실제 확인(나만 보기로 보내고 다른 LV2 계정에서 안 보이는지) 남음

## 1. 목표

1. My Projects 의 'LogBook 으로 보내기' 창에 **나만 보기** 를 둔다. 켜고 보내면 LogBook 에서 **보낸 사람 본인과 관리자(LV3)만** 그 자료를 본다.
2. **My Projects 는 지금처럼 한 달 보관 그대로 둔다.** 사용자가 오래 관리하고 싶은 프로젝트를 **직접 골라** 그 모델만 LogBook 으로 넘기고, LogBook 에서 장기 관리하고 다시 본다(2026-12-08 사용자 정리).

### 하지 않는 것
- My Projects 보관 기간, 연장 규칙은 바꾸지 않는다.
- 해석 결과를 LogBook 으로 자동으로 넘기지 않는다(만료 전 자동 보관도 없음). 넘기는 것은 늘 사용자가 고른 프로젝트뿐이다.

## 2. 지금 상태 (2026-12-08 코드 확인)

### WorkBench
- 보내기 창은 관리자 All Projects 창(`AdminProjectDetailModal.jsx`)을 My Projects API 로 바꿔 끼워 쓴다. 입력은 파일 선택, 묶음 이름(`title`), 메모(`note`)뿐이다. **공개 범위 선택은 없다.**
- `POST /api/analysis/{id}/logbook`(`routers/my_projects_logbook.py`): 본인 해석, 성공한 해석만. 파일이 이미 지워졌으면 막는다(`_files_available`). 그래서 **보관은 만료 전에 해야 한다.**
- 서버끼리 보내기는 `services/admin_projects.py` `send_to_logbook`: `X-HiTESS-Integration` 비밀키 + `as=<사번>`, 업로드 시작, 조각, 마치기.
- 보관 정책 원본: `services/retention_service.py` (`RETENTION_DAYS = 30`, `EXTENSION_MAX_DAYS = 180`, `EXPIRING_SOON_DAYS = 7`).
- 대시보드에 '보관 만료 임박 n' 칩이 생겼다(2026-12-08, 미커밋). 누르면 My Projects '7일 내 만료' 목록.

### LogBook
- 받는 곳: `routers/integration.py` `wb_upload_begin`(`WbUploadBegin` = name, origin, via). 비관리자는 `origin.owner == as` 일 때만 받는다.
- 보낸 파일은 보낸 사람의 **초안**(올리기와 확정)이 되고 본인이 제목과 호선을 정리해 확정한다(계획 65).
- 공개 단계는 `Entry.access` 한 칸: `shared`, `normal`, `blocked`(LV3 만, 올린 사람은 봄, 일반 사용자는 못 바꿈), `team`(74). 판정 원본은 `access.py` 한 곳이고 `CLOSED_ACCESS = ("blocked", "team")` 로 닫힌 단계를 거른다.
- 올린 사람은 자기 자료를 늘 본다. 볼 수 없는 자료는 404 로 존재를 숨긴다.
- 초안을 자동으로 지우는 정리는 찾지 못했다(휴지통만 90일 뒤 영구 삭제). 확정 자료는 기간 제한 없음.
- 사용자별 용량 제한(쿼터)과 보관함 화면은 없다. '내가 올린 자료'는 검색 필터 `uploaded_by` 로 볼 수 있다.
- 이미 있는 다시 보기 기능: BDF 3D 미리보기, 판(revision) 묶음과 3D 변경 비교, 비슷한 모델 찾기, WorkBench 로 다시 가져오기(`LogbookImportButton`).

## 3. 설계

### 3-1. 새 공개 단계 `owner_only` (나만 보기)
- 값 이름은 **`owner_only`**(10자, `Entry.access` String(10) 에 들어감). **`private` 는 쓰면 안 된다**: `database.migrate_access` 가 시작할 때마다 `access IN ('public','private')` 를 `normal` 로 바꿔(옛 13 단계 이전용) 나만 보기가 조용히 전원 공개가 된다.
- 판정: `CLOSED_ACCESS` 에 넣는다. 그러면 LV2 목록 필터와 `lifting_refs` 가 따라온다. 올린 사람 조건과 LV3 조건이 본인과 관리자를 통과시킨다.
- 예외 규칙에서 빼야 하는 곳(지금은 `E.access != "team"` 만 빼고 있어 `owner_only` 가 열린다):
  - `access.py` WB 해석 실행자(60) 규칙, 초안 담당자 규칙(`visible_entries_filter` 151, 153줄과 `can_view_entry` 의 같은 규칙), `is_wb_runner`, `is_draft_assignee`, `is_entry_assignee`.
- 바꾸기 권한: 올린 사람이 `owner_only` 와 `normal` 을 오갈 수 있게 `ensure_can_manage_access`, `can_manage_access` 를 고친다(정할 것 1).
- 재구축 보존: `ops/registry.py` 67줄이 `("shared", "blocked", "team")` 만 레지스트리에 적는다. **`owner_only` 를 넣지 않으면 재구축 뒤 일반으로 돌아가 샌다.** `ops/rebuild.py` 복원도 같이.
- 표시: `ACCESS_LABELS`, `access_of`(목록 밖 값은 `normal` 로 읽음 — 반드시 추가), 화면의 공개 단계 표와 배지.
- 개별 허락(`entry_grants`)은 지금처럼 동작해도 된다(본인이 직접 준 허락).

### 3-2. 보내기에서 공개 단계 받기
- LogBook `WbUploadBegin` 에 `access` 칸(`normal` | `owner_only`)을 더하고 `wb_origin.clean` 이 버리지 않게 한다. 묶음에 저장해 두었다가 `ingest/process.py` 초안 생성 때 `default_access`(팀원이면 `team`) 대신 쓴다.
- **옛 LogBook 이 칸을 모르고 버리면 나만 보기가 조용히 공개가 된다.** 그래서 LogBook 이 지원 여부를 알려 주는 값(통합 API 응답의 `features: ["owner_only"]` 같은 것)을 두고, WorkBench 는 지원할 때만 '나만 보기'를 보인다. 확정 응답에서 실제 저장된 공개 단계를 돌려받아 다르면 오류로 알린다.
- WorkBench: `MyLogbookExportRequest` 에 `access`, `export_analysis` 와 `send_to_logbook` 본문, `api/myProjectsLogbook.js`, 보내기 창의 '나만 보기' 스위치(My Projects 에서만, 관리자 All Projects 창에는 없음).
- **정한 계약(2026-12-08, WorkBench 쪽 구현 완료)**: WorkBench 는 묶음 시작 `POST /api/integration/uploads` 본문에 `"access": "owner_only"` 를 넣는다(꺼져 있으면 칸 자체를 보내지 않음). LogBook 은 **그 응답(201)에 받아들인 공개 단계를 `"access"` 로 돌려준다.** WorkBench 는 응답 `access` 가 `owner_only` 가 아니면 파일을 하나도 올리지 않고 `DELETE` 로 묶음을 지운 뒤 409('LogBook 이 아직 나만 보기를 지원하지 않습니다')로 멈춘다. 그래서 별도 `features` 값은 쓰지 않고, 스위치는 늘 보이되 옛 LogBook 이면 보내기가 거절된다.

### 3-3. 내 해석 모델 보관함
- **새 저장 구조를 만들지 않는다.** LogBook 자료(Entry) 그대로가 보관이다. 확정 자료는 기간 제한이 없고, 3D 미리보기와 판 비교가 이미 된다.
- LogBook 에 **'내 보관함'** 보기 하나를 더한다: 내가 올린 자료 중 WorkBench 에서 온 것(`Batch.wb_analysis_id` 있음), 원래 앱, 해석 날짜, 공개 단계, 크기 합계. 기존 검색 필터(`uploaded_by`)와 목록 부품을 쓴다.
- WorkBench 연결:
  - My Projects 행과 상세에 'LogBook 에 보관됨' 표시(이미 있는 보낸 이력 `LogbookExport` 행으로)와 LogBook 바로가기.
  - (편의, 선택) 7일 내 만료 목록에서도 'LogBook 으로 보내기' 단추를 찾기 쉽게. 자동 보관은 아니고 사용자가 누를 때만.
  - 다시 해석이 필요하면 지금 있는 'LogBook 에서 가져오기'로 WorkBench 앱에 다시 연다.
- 용량: 쿼터는 처음에 두지 않는다. 보관함 화면에 내 크기 합계를 보이고, 관리자 통계에 사용자별 합계를 더해 실측한 뒤 정한다.

## 4. 단계 (배포는 LogBook 먼저, WorkBench 나중)

| 단계 | 저장소 | 할 일 | 끝난 기준 |
|---|---|---|---|
| 1 | LogBook | `owner_only` 공개 단계(3-1) | 새는 길 시험 통과(아래 5절), 재구축 뒤에도 유지 |
| 2 | LogBook | 보내기에서 공개 단계 받기, 지원 여부 알림(3-2) | WB 대역 요청으로 owner_only 초안 생성, 팀원도 덮어써짐 |
| 3 | WorkBench | 보내기 창 '나만 보기', 지원 확인, 결과 대조(3-2) | 옛 LogBook 이면 스위치가 안 보임 |
| 4 | LogBook | '내 보관함' 보기(3-3) | 내 WB 자료 목록과 크기 합계 |
| 5 | WorkBench | 'LogBook 보관됨' 표시와 바로가기(3-3) | 보낸 프로젝트가 My Projects 에서 구분되고 LogBook 자료로 바로 간다 |

## 5. 새는 길 시험 (LogBook 74 의 점검 목록을 그대로 따른다)

`owner_only` 자료 하나를 만들고, 다른 LV2 사용자로 아래가 모두 안 보이는지(404 또는 0건) 본다. 본인과 LV3 는 보여야 한다.
- 목록과 검색, 상세, 파일 받기와 3D(`files.file_visible`), 판(revision)
- 새 자료 숫자, 관계 지도(캐시 포함), 비슷한 모델, 커버리지, 호선 정보, 태그와 분류 건수, 프로필 분포
- 보고서 색인과 보고서 목록, 묶음 목록(`routers/batches.py`), 중복 경고, 올리기 힌트
- 의견과 메모, 즐겨찾기와 최근 비교, WB 가져오기(`integration.export_content`)
- WB 해석 실행자(60)와 초안 담당자(68) 예외로 열리지 않는지
- 재구축(`ops/rebuild`) 뒤에도 `owner_only` 가 유지되는지
- `access_of` 와 `visible_entries_filter`, `can_view_entry` 가 같은 답을 내는지(`test_access_15` 에 값 추가)

조사 중 아직 끝까지 확인하지 못한 곳: `entries/duplicate_files.py`, `entries/locate.py`, `search/insight.py`, `routers/targets.py`, `routers/people.py` 안에서 접근 필터를 거치는지. 1단계 착수 때 먼저 본다.

## 6. 한계 (사용자 안내에 꼭 넣을 것)

- '나만 보기'는 **LogBook 화면에서 숨기는 것**이다. 파일은 공유 폴더(`999_LogBook`)에 있고, 그 폴더 권한이 있는 사람은 탐색기로 직접 볼 수 있다(LogBook 74 결정 12와 같은 한계).
- 관리자(LV3)는 나만 보기 자료도 본다.

## 7. 정한 것 (2026-12-08 사용자 결정, 세 가지 모두 추천안)

1. **나만 보기 자료는 올린 본인이 LogBook 에서 공개(일반)로 바꿀 수 있다.** `owner_only` 와 `normal` 을 오가는 것은 올린 사람과 LV3. (`blocked` 는 지금처럼 LV3 만)
2. **보낸 모델은 지금처럼 초안으로 들어가고 본인이 확정한다.** 다만 WorkBench 정보(앱, 호선, 해석 날짜)로 칸을 미리 채워 확인만 누르면 되게 한다. 자동 확정은 하지 않는다.
3. **보내기 창의 '나만 보기' 기본값은 꺼짐.** 마지막에 고른 값을 기억한다(이 PC, 이 사용자 기준).
