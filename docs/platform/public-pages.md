# 로그인 없는 공개 페이지 (뉴스레터, 개발 연대기, 업데이트 안내)

> 2026-11-19 루트 `CLAUDE.md` 에서 그대로 옮긴 기록이다(한도 초과 정리). 규칙 요약은 `CLAUDE.md` 에 남아 있고, 진행 기록과 상세는 여기에 이어 쓴다.

### 웹 뉴스레터 — 로그인 없이 여는 공개 페이지 (2026-11-09, 26년 11월호 = 통합 3호)

주소 `http://10.14.42.145:9091/newsletter` → 최신 호로 이동(307). 사내 누구나 브라우저로 연다(인증 없음, 메일 본문에는 이 링크).
- 라우터 `app/routers/newsletter_web.py`: `/newsletter` · `/newsletter/issues.json`(호 목록, 최신이 앞 — **다음 작업: 페이지 왼쪽 '지난 호' 목록이 이것을 쓴다**) ·
  `/newsletter/{호}/`(index.html) · `/newsletter/{호}/{그림·글꼴}`(확장자 허용 표만, 경로 탈출 404, read() 바이트 + DRM 머리면 500).
- 호 = `HiTessWorkBenchBackEnd/NewsLetterWeb/<YYYY-MM>[-n]/`(**git 추적** → 145 `git pull` 만으로 반영, 재시작 불필요) — `index.html` · `issue.json`(title·number·date·summary) · `img/` · `fonts/`(SUIT 자체 포함).
  새 호 = 폴더 하나 추가, 가장 큰 id 가 최신. 그림 경로는 상대(`img/…`)라 호 주소 끝 `/` 가 필요하다(없으면 붙여 이동).
- 작업 원본·그림 준비 = `outputs/newsletter-2026-11/`(git 미추적). 대시보드 '자료 › News Letter'(PDF·PNG 아카이브, `routers/newsletters.py`, UNC)와는 별개다.
- 11월호 내용 결정(사용자): 가입자 200명 돌파(사용자가 준 숫자) · HiTESS Story 영상 10편 강조 · 새 앱 = Independent Tank·Heavy Block Lifting(김한별 책임연구원)·선체 가속도(정병훈 책임연구원) + 중량물 권상 시뮬레이터 '개발 예고' ·
  Studio 설명서 · 더 편해진 Workbench. BCC·D Type Lug·로그인 방식은 뺐다. 사람 이름 뒤에 직책. 테스트 `tests/test_newsletter_web.py`(저장소의 실제 호와 그림 경로까지 확인).
- **1분 영상판 (2026-11-10, 사용자 지시 '페이지에 영상을 넣고 아래는 지금처럼')** — 제호 바로 아래 `section.reel`(id `reel`) 에 `media/workbench-news.mp4`(10 MB, 자막 박음 — vtt 를 붙이면 두 번 나옴) + `media/workbench-news-poster.jpg`.
  라우터가 `.mp4` 를 내주고 **Range(206) 를 받는다**(없으면 넘겨 보기가 안 됨). 통계 구획에 `video`(재생함)·`video_end`(끝까지 봄)가 붙었다 — 화면 구역이 아니라 측정 스크립트가 재생 사건으로 넣는다(맨 위라 '보였다'는 늘 100%).
  제작 = `outputs/workbench-news-2026-11/`(git 미추적): `script.py`(대본, say=발음용·sub=자막) → `tts.py`(edge-tts SunHi, 문장별 mp3 + 낱말 시각, 전용 `venv`) → `build.py all`(Pillow 모션그래픽 + ffmpeg, 약 30초). 낱말 시각으로 화면 강조를 말에 맞춘다.
  ⚠ edge-tts 는 공식 API 가 아니라 막힐 수 있다(대안: Azure 같은 목소리 유료 · Windows Heami 무료·기계음). 선체 가속도 카드의 배 그림은 연출(실제 앱 화면 아님). 다음 호는 대본과 장면 함수를 새로 쓴다.
  상태: `b1506e0` 푸시 · 145 반영 후 사용자가 재생 확인(2026-11-10). **사용자 요청: 다음 호부터 매번 영상판을 만든다.** 영상이 매달 약 10 MB 씩 git 에 쌓이니 몇 호 뒤 UNC 로 옮길지 그때 묻는다.
- **조회 통계 (2026-11-10, 사용자 지시 '나만 보게')** — `services/newsletter_stats.py`. 호 페이지 GET 마다 `newsletter_views`(호 × 방문자 × 날짜 한 행, 기간 제한 없음)에 기록하고,
  서버가 보낼 때 측정 스크립트를 `</body>` 앞에 끼워 넣는다(HTML 원본은 그대로) → 화면을 떠날 때 `POST /newsletter/{호}/beacon` 으로 읽은 깊이·보인 시간·본 구획(lead·story·apps·manuals·easier).
  방문자 = IP 해시(되돌릴 수 있어 익명 보장 아님, 사람 수가 아니라 PC 수). 기록 실패는 삼켜 페이지는 늘 열린다. 열람 행이 없으면 beacon 은 무시.
  통계 `GET /api/admin/newsletter-stats` = `.env` `NEWSLETTER_STATS_VIEWERS`(기본 `A476854`) 사번만, 다른 사람은 **200 `{allowed:false}`**(403 이면 화면 네트워크 진단이 경고를 쌓는다).
  화면 = Usage Reports 맨 아래 `NewsletterStatsPanel`(allowed 일 때만 그림): 조회수·방문 PC·읽은 깊이·머문 시간·날짜별·구획 도달·**발송 전후 14일**(신규 가입·접속 사용자·해석 실행(월별 건수와 같은 기준)·영상 재생).
  발송 기준일 = 호 `issue.json` `sentDate`(YYYY-MM-DD) → 없으면 첫 조회일 — ⚠ 미리 열어 본 날이 잡히므로 **메일을 보낸 날 sentDate 를 적을 것**. 영상 재생은 activity_logs 라 30일 뒤 지워진다.
  반영 = 서버(git pull + 재시작, 새 테이블은 시작 때 생성)만으로 수집 시작, 화면 칸은 새 exe 부터. 테스트 `tests/test_newsletter_stats.py` · `utils/newsletterStats.test.js`.
  상태(2026-11-10): 커밋·1.7.16 에 포함(코드 9파일), 독립 리뷰 2회 막아야 함 0(두 번째 리뷰의 비콘 이벤트 루프 막힘 → `run_in_threadpool` 반영), 백엔드 2053 통과. 같은 IP 첫 동시 조회 1건 누락(유니크 충돌)은 통계라 그대로 둠.
  남은 일: 145 ⟳ Update+재시작 → 메일 발송일에 11월호 `sentDate` → 발송 메일(Outlook 초안은 만들어 둠). 통계 칸 화면은 눈으로 확인 안 함.
- 커밋 `0afa1bc`(뉴스레터) · `6f8ed6f`(아래). 145 반영 = ⟳ Update + **재시작**, 반영 뒤 다른 PC 브라우저로 글꼴·그림이 보이는지(git 이 받은 파일의 DRM 여부) 확인 남음.
- **API 설명서 화면(`/docs`·`/redoc`·`/openapi.json`)은 기본으로 꺼져 있다**(2026-11-10, 사용자 결정) — 9091 은 전사 개방이라 로그인 없이 API 전체 목록이 보였다.
  개발 PC 에서 쓰려면 `.env` `API_DOCS=1` + 재시작(`main.py create_app`, 테스트 `test_api_docs_switch.py`). 이 경로를 쓰는 코드는 없다.

### Hi-TESS 개발 연대기 — 로그인 없이 여는 공개 페이지 `/history` (2026-11-10)

주소 `http://10.14.42.145:9091/history` — 처음부터 지금까지 어떤 순서로 만들어졌는지(2026-12-01 부터 회고판: 올해 한눈에 + 한 장 그래프 + 걸어온 길(시기별 장, 과거 → 지금) + 함께 만든 사람 + 용어 풀이 — 아래 '회고판으로 재구성'). 해석·평가 문단('기록에서 읽히는 것')은 사용자가 필요 없다고 해 뺐다 — 되살리지 말 것. 팀원·타 부서 공유용이라 **프로젝트를 모르는 사람도 읽을 수 있는 말로** 쓴다(사용자 지시).
- 라우터 `app/routers/history_web.py`(웹 뉴스레터와 같은 방식 — 인증 없음, 허용 확장자 표, read() 바이트 + DRM 머리면 500, `/history` → `/history/` 307).
- 폴더 `HiTessWorkBenchBackEnd/HistoryWeb/`(**git 추적** → 145 `git pull` 로 내용 반영): `index.html`(그리기만) · `data.events.js`(사람이 쓰는 내용 — 시기·앱 등장·주요 변화, 큰 변화는 줄 끝 `true`) ·
  `data.auto.js`(숫자 — **`python -X utf8 scripts/history_build.py`** 가 WorkBench·WorkBenchSubModule·Logbook git 기록에서 뽑는다. 70 에서만 실행, 145 에는 하위 저장소가 없다) · `fonts/`.
  새 일이 생기면 `data.events.js` 에 한 줄 + 스크립트 실행 + 커밋.
- **입구는 Hi-TESS 메인 페이지 하나**(2026-12-07 사용자 결정 '개발 연대기도 Hi-TESS Web 으로'): 01 구역 머리의 'Hi-TESS 개발 연대기' 줄과 주소 안내의 짧은 주소 `hitess.hd.com/history`(LogBook `portal.json` redirects → 9091 `/history`). 페이지 파일은 그대로 여기(9091)에서 낸다 — 옮긴 것은 입구다.
  앱의 `Administration > Development History`(iframe 으로 넣던 화면)는 없앴다. 옛 메뉴 이름 `History`, `Development History` 는 저장된 시작 화면용으로 `Update History` 로 보인다(`constants/adminMenus.js` `LEGACY_ADMIN_MENUS`). `?embed=1` 처리는 페이지에 남아 있지만 이제 쓰는 곳이 없다.
- 공개 페이지라 내부 주소·계정·보안 세부(예: 옛 로그인 방식)는 적지 않는다. 동료 이름은 앱 만든 사람으로 나온다.
- ⚠ 로그인 없는 파일 경로(`/history/{파일}`·`/newsletter/{호}/{파일}`)는 `resolve()` 전에 경로 모양(`_SAFE_ASSET_RE` — 이름 글자와 `/` 만)부터 거른다.
  `//호스트/공유/x.js` 같은 UNC 경로가 오면 404 를 내기 전에 서버가 그 호스트로 접속했다(커밋 전 리뷰 '막아야 함', 뉴스레터 라우터도 함께 고침). 공개 파일 경로를 새로 만들면 같은 검사를 넣을 것.
- **회고판으로 재구성 (2026-12-01, 사용자 지시 '동료와 직책자가 올해 기록을 돌아볼 수 있게')** — 순서를 '최근이 위'에서 **과거 → 지금**으로 바꿨다.
  구성: ① 올해 한눈에(숫자 5칸: 개발 기간, 앱 수와 만든 사람 수, 큰 변화, 배포판 수, 코드 수정) ② 전체 흐름(그래프는 그대로, 시기 띠를 누르면 그 장으로) ③ 걸어온 길(시기 = 장 하나, 큰 변화와 새 앱을 펼쳐 두고 그 시기의 모든 기록은 `<details>` 로 접음) ④ 함께 만든 사람(만든 사람별 앱) ⑤ 용어 풀이.
  월별 기록 표(최근이 위)는 없앴다 — 같은 내용이 장 안의 '모든 기록 보기'에 있다. 기록 없는 달은 줄을 만들지 않는다.
  배포판 수 = `history_build.py` 의 `releases`(release 커밋에 붙은 서로 다른 버전 번호 수). '직접 조작' 앱 색을 보라 `#7c3aed` → 분홍 `#db2777`(파랑과 구별 안 됨, dataviz 검증기 FAIL).
  해석과 평가 문단은 이번에도 넣지 않았다. **사용 쪽 숫자(가입자, 해석 실행 수)는 넣지 않고, 인쇄 지원도 두지 않는다**(사용자 결정 2026-12-01, 출력할 일 없음).
  상태(2026-12-01): 커밋 `93cbda2` 푸시(11-17~11-30 변화 9줄, 새 앱 2개, 숫자 재계산 포함). 145 반영 = ⟳ Update 만(재시작 불필요) — 아직 안 함.
  확인 안 함: exe(Electron 26) 앱 안에서 시기 띠 클릭 이동과 '모든 기록 보기' 펼칠 때 높이, 11-30 'Hi-TESS 메인 페이지' 가 실제 공개됐는지(큰 변화로 적음 — 공개 전이면 날짜나 표시를 고칠 것).
- 디자인 평가(2026-11-10, 독립 리뷰 2건 19/32): 낱말 중간 줄바꿈·그래프 글자 크기·키보드/터치 접근·앱 이름 풀이·용어 통일('코드 수정 횟수') 반영.
  사용 쪽 숫자(가입자, 월별 실행 수)는 넣지 않기로 했다(2026-12-01).
- 반영 = 145 `git pull + 재시작`(새 라우터) → 공개 주소 동작 · 관리자 메뉴는 다음 exe. 테스트 `tests/test_history_web.py`.
  ⚠ 70 서버가 꺼져 있어 **실제 서버 호출·앱 안 iframe 화면은 확인 안 함**(TestClient·빌드·헤드리스 캡처까지).
  앱 안에서 볼 것: 끼워 넣은 화면의 위쪽 이동 단추와 시기 띠 클릭(걸어온 길의 장으로 이동)이 바깥 스크롤을 움직이는지(exe = Electron 26).


### 사용자 업데이트 안내 페이지 `/updates` (2026-11-12)

기능 업데이트를 사용자에게 알리는 공개 페이지 **한 장**(로그인 없음). 안내는 누적되고 왼쪽 목록으로 이전 안내를 본다.
- ★ **안내 1건 = 기능 1개 (2026-11-26, 사용자 지시 'LogBook 처럼')** — 기능마다 주소(`/updates/<id>`)가 하나라, 그 기능의 사용자에게 그 주소만 보낸다. 예전에는 App 하나에 기능 3~6개를 묶었다.
  그날 기존 안내 6건을 21건으로 나눴다(11-19 Mooring 고정 범위 안내는 원래 한 기능이라 그대로). 나뉜 안내는 `formerId` = 옛 안내 id 를 가진다.
  옛 주소로 들어오면 나뉜 안내 중 첫 안내를 보이고, 머리에 '이 주소의 안내는 기능마다 한 건씩 나뉘었습니다' 와 같은 때 나온 안내 목록을 띄운다(메일로 보낸 옛 링크를 살리려고). 없는 주소면 최신 안내 + '찾는 안내가 없어' 알림.
  안내 머리의 **[링크 복사]**(브라우저에서 열었을 때만, 앱 안 창은 창 머리의 [복사]) — 사내 http 주소는 보안 연결이 아니라 `navigator.clipboard` 가 없을 수 있어 예전 복사 방식으로도 시도한다.
  대시보드 NEW 는 옛 안내를 그 PC 에서 열었으면 나뉜 안내를 본 것으로 친다(`utils/updateNotices.js`, 새 exe 부터). 조회 통계의 옛 안내 id 기록은 표에 남지만 화면(안내 목록 기준)에는 더 나오지 않는다.
- **태그와 검색 (2026-11-26, 사용자 지시)** — 안내마다 `tags`(1~4개, `updates.json` 의 `tagList` 에서 고름 — Claude 가 안내를 쓸 때 단다). 서버는 태그를 걸러(16자 이하, 6개까지) `/updates/updates.json` 에 `tags`(목록 순서)와 함께 준다.
  페이지 왼쪽 맨 위 검색 칸(제목, 요약, 본문, 그림 설명, 태그를 띄어쓰기와 대소문자 없이 비교, 낱말 여럿은 모두 들어간 것만) + 'App 별로 보기' 아래 태그 단추(지금 조건의 건수, 0건 숨김). 안내 제목 아래 태그를 누르면 그 태그로 거른다.
  좁은 화면은 위쪽에 검색 칸과 App, 태그, 안내 고르기 상자(이때 위쪽 고정은 풀었다 — 높이가 커져서). 주소 `?tag=보고서`, `?q=부재` 로 거른 채 열 수 있다(주소에 다시 쓰지는 않는다).
- **가독성 다듬기 (2026-12-04, `/design`)** — 태그 묶음은 '태그로 거르기' 로 접어 둔다(펼쳐 두면 1440×900 에서 안내 목록이 첫 화면에 1건만 보였다, 태그를 고르면 펼친 채).
  그림은 누르면 페이지 안 창(`<dialog>`)에서 원본 크기로 보고, 15% 넘게 줄어든 그림에만 캡션 옆 [크게 보기] 단추(가로로 긴 캡처의 글씨가 안 읽혀서). 목차는 알약이 아니라 세로 링크 목록(태그와 헷갈려서).
  왼쪽 목록은 지금 안내를 따라 스크롤한다(목록 상자만, 페이지는 그대로). 앱 안 창(`embed`)은 목록 폭 252px.
  상태(2026-12-04): 12-07 `c622f18` 에 함께 커밋(145 는 `git pull` 만). 확인 = 브라우저 1440, 390, `?embed=1` 1100. 확인 안 함 = 배포 exe(Electron 26) 앱 안 창에서 그림 창. 그림 파일 문제(Truss 캡처의 커서, MF 그림 ① 글자 겹침)는 그대로.
- **구성 재검토 (2026-12-07, `/design` critique 두 갈래)** — 판정은 '재설계 말고 다듬기'(휴리스틱 28/40). 고친 것:
  왼쪽 열은 검색, App, 태그를 머리에 고정하고 목록만 스크롤(`.list-head`, `.list-scroll#listbox`). 예전에는 열 전체가 한 스크롤 상자라 링크로 지난 안내를 열거나 검색어를 치면 검색 칸이 밀려 사라졌다. 목록 따라가기(`revealInList`)는 안내를 옮길 때(`go`)만, 조건을 바꾸면 목록 맨 위로.
  구획 안 순서를 글 → 바뀐 점 표 → **그림** → 쓰는 법 → 점 목록 → 메모로(예전에는 그림이 맨 끝). 쓰는 법 번호는 남색 원 대신 '1.' 글자(그림의 주황 원 번호와 헷갈려서). 본문의 '그림 ①' 은 그 그림으로 가는 단추(캡션의 원 번호로 찾음, 없으면 그 구획 첫 그림), 누르면 잠깐 주황 테두리. 제목 상한 2.4rem → 2rem(DESIGN.md No-Shout).
  앱 안 창(`UpdateNoticeModal.jsx`) [주소 복사], [브라우저로 열기] 가 창 안에서 옮겨 간 안내를 가리키게 고침(예전에는 처음 연 안내, 전체로 열면 '그때그때 최신'). 이 부분은 다음 exe 부터.
  미룬 것(사용자가 고르지 않음): 목록 날짜 묶음과 항목 두 줄, 결과가 바뀌는 안내의 '이미 낸 결과' 고정 줄, 메모 색을 시험용과 다르게, 목차 빼기, 가로로 긴 캡처는 좁게 잘라 두 장으로(작성 규칙).
  상태: 커밋 `c622f18`(커밋 전 리뷰 막아야 함 0건, 지적 1건 = 순서가 바뀌어 MF 부재 분할 그림 설명 '위 순서' → '아래 순서' 로 고침). 145 = ⟳ Update 만, 앱 안 창 고침은 다음 exe. 확인 = 임시 서버(라우터만)로 1440, 1100 embed, 390 iframe, 1280×720 캡처와 검색 칸 위치 측정. 확인 안 함 = 145 반영 뒤 화면, 배포 exe 앱 안 창.
  작성 규칙(이 변경으로 생김): 본문 '그림 ①' 단추는 그림 설명(caption)의 원 번호로 그림을 찾는다. 그림이 여러 장이면 설명에 ①② 를 넣는다(없으면 그 구획 첫 그림으로 간다). 그림 위아래를 가리키는 말('위 순서')은 구획 순서(표 → 그림 → 쓰는 법)에 맞춘다.
- 상태(2026-11-26): 커밋 `12c65b5`(MB, MU 안내 첫판) → `2dcec01`·`57a2626`(보고서 그림을 실제 모델로, 이름 -v2) → `6c6eaa0`(기능별 21건, 옛 주소 알림, 링크 복사) → `4c930a0`(태그와 검색). 145 반영 = ⟳ Update(재시작하면 태그 순서와 거르기까지), 대시보드 NEW 고침은 다음 exe.
  ⚠ 11-26 MB 안내 4건의 기능은 145 에 아직 없다(MB Studio 0.1.18 미공개, 145 엔진은 11-17 이전, 질량점 기준과 U-bolt 엔진은 70 에도 미배포) — 사용자가 안내 공개를 먼저 정했다. 엔진 교체와 `/studio-release model-studio` 가 남았다.
  확인 안 함: 앱 안 안내 창과 대시보드 줄을 exe 로 본 적 없음(헤드리스 브라우저와 `?embed=1` 까지).
  그림 규칙: 해석 결과 그림은 실제 결과 폴더(전체 모델)로 그린다(`tests/fixtures` 는 부재를 줄여 조각나 보인다), 이미 공개한 그림을 고치면 새 파일 이름(그림은 브라우저에 하루 저장).
주소 `/updates/<안내 id>` 로 들어오면 그 안내가 첫 화면(없는 id 면 최신). 계획과 결정 = `docs/plans/2026-11-12-update-notice-pages-plan.md`.
- 내용 = `HiTessWorkBenchBackEnd/UpdateWeb/updates.json`(git 추적, 145 는 `git pull` 만, 재시작 불필요) + `img/`. 페이지 틀 `UpdateWeb/index.html` 은 고치지 않아도 된다.
- **관리자가 직접 쓴 안내(2026-12-10, LogBook 계획 88)** = `UpdateWeb/manual/entries.json`(`items`) + `manual/img/`(git 밖, .gitignore, 145 에만 있음). WorkBench 관리자가 `hitess.hd.com/notes`(LogBook 저장소 `portal/manual_notes.py`)에서 쓰고 고친다. `_load_data` 가 updates.json 뒤에 붙여 읽고(같은 id 면 git 글), 그림 `img/n-…` 은 `UpdateWeb/img` 에 없으면 `manual/img` 에서 찾는다. 이 폴더를 손으로 고치거나 git 에 넣지 말 것. 손글에는 `programs` 가 없어 통계의 'App 사용자 가운데 본 사람'을 세지 못한다.
- 서버 `routers/updates_web.py` + `services/update_page_stats.py`, 표 `update_page_views`. 앱 대시보드 '새 기능 안내' 줄(`components/UpdateNoticeStrip.jsx`) → 앱 안 창(`UpdateNoticeModal.jsx`, iframe `?embed=1`)에서 본 기록은 사번으로 남는다(브라우저는 IP 해시라 PC 수만).
- 통계 = Usage Reports '업데이트 안내'(뉴스레터 통계와 같은 사람만): 안내별 조회, 앱 안 본 사람, 브라우저 PC, **App 사용자 가운데 본 사람**과 명단(안 본 사람 메일 복사).
  '얼마나 읽었는지'(깊이, 머문 시간, 구획)와 전후 실행 비교는 화면에 넣지 않는다(사용자 결정).
- **명령어 `/update-notice` (2026-11-19)** — 아래 절차를 한 번에 한다(`.claude/commands/update-notice.md`). 그림은 `scripts/update_notice_annotate.py`(자르기, 주황 상자, 번호) + `outputs/update-notice/spec-<날짜>.json`.
- ★ **"업데이트 안내 써줘" = Claude 가 쓴다**: `git log`와 `changelog.json` 으로 바뀐 것을 확인 → `updates.json` 맨 앞에 한 항목
  (`id` = `YYYY-MM-DD-영문주제`, `date`, `app` = 화면에 보일 App 이름, **`programs` = App 분류** = User Management 'App 사용자' 필터와 같은 `Analysis.program_name` 키(빠지면 명단을 못 셈), `version`, `title`, `summary`,
  `sections[{id, heading, body|facts|steps|points|image|images|note}]`) → 필요하면 헤드리스 Chrome 캡처를 `img/` 에 → 페이지 캡처로 모양 확인 → 보여 주고 확인받은 뒤 커밋.
  그 기능의 `changelog.json` 항목에 `"page": "<안내 id>"` 를 달면 Update History 에 '사용자 안내 페이지' 단추가 생긴다(`test_changelog_pages_point_to_real_entries`).
  사용자 눈높이로 쓴다(내부 파일명, 버전 경과 금지). **사용 방법이 바뀌는 기능만** 안내하고, 작은 수정은 `changelog.json` 에만.
  Studio 기능의 App 분류 = 그 Studio 를 여는 App(MU Studio = `GroupModuleUnit`).
- `test: true` 안내는 개발 화면의 대시보드 줄에만 나오지만 공개 페이지 목록에는 보인다 — 시험 안내는 커밋 전에 지운다.
- 페이지 왼쪽 'App 별로 보기'(전체 + App 별 안내 수, 고르면 목록과 이전·다음이 그 App 안에서만). 고른 App 은 주소에 남지 않는다.
  통계 표와 앱 안 창에 주소 [복사]·[열기] — 복사 주소는 사내 브라우저용 `http://…:9091/updates/<id>`(`api/updates.js` `updateShareUrl`).
- 상태(2026-11-12): 커밋 `fdd3cef`·`57057db`·`16663fd`, **WorkBench 1.7.20**(`fad582a`)에 포함. 145 ⟳ Update + **재시작**(새 라우터와 표) → exe 배포는 사용자 몫.
  통계 표 = App 마다 최신 안내 한 줄, 이전 안내는 '이 App 의 이전 안내 N건' 으로 펼침(`groupEntriesByApp`, `7c64518` · 1.7.22 `da9f892`).
  **미커밋(같은 날 끝)**: 표 맨 앞 'App' 칸(굵은 App 이름 + 이전 안내 단추), '안내' 칸은 제목과 날짜만, 상세 제목 앞 App 이름표 — `UpdateStatsPanel.jsx` 한 파일, 빌드와 임시 캡처만 확인, 커밋 전 리뷰와 exe(1.7.23) 남음.
  **첫 실제 안내 = 2026-11-16 Mooring Fitting 현업 요청 5건**(`c03cc23`, 사용자 지시 '이거부터 시작') — 시험 안내 3건과 본격 작성 전 MU 안내 2건(11-11, 11-12)은 지웠다.
  작성 기준(같은 날 사용자 지적): 항목마다 `facts` 표(무엇이 바뀌었나 / 어디서 보나 / 결과에 미치는 영향)를 두고, 화면 그림은 **위치를 상자, 번호로 표시**해 넣는다(원본 캡처 그대로 넣으면 칩 같은 작은 요소를 못 찾는다).
  그림은 Pillow 로 원본(`HiTessWorkBenchBackEnd/UpdateNotice/`, 사용자가 둔 캡처)을 잘라 주황 상자와 번호를 얹는다. 회신 메일과 같은 번호를 제목에 붙인다.
  ⚠ 390px 확인은 헤드리스 Chrome `--window-size=390` 으로 하지 말 것 — 창이 그보다 좁아지지 않아 글이 잘린 것처럼 찍힌다. 390px iframe 에 넣어 찍는다.
  확인 안 함: 대시보드 줄, 앱 안 창, 통계 명단, 복사·열기 단추를 눈으로 본 적 없음(개발 앱에서 통계 표가 나오는 것만 사용자 확인). 앱 안 창을 닫는 순간의 머문 시간 기록은 전달되지 않을 수 있다(화면에서 안 씀).
- **릴리스를 커밋된 상태로 빌드한 방법(2026-11-12, 1.7.20)** — 작업 폴더에 다른 세션의 미커밋 변경(진행 중 DrawingToAnalysis)이 있으면 exe 에 섞인다.
  `git worktree add --detach C:\Coding\WorkBench-release HEAD` → `node_modules` 3곳과 `WorkBenchEnv` 를 junction 으로 연결 → 그 폴더에서 `release.ps1 -Bump -BuildOnly -Yes`
  → 본 폴더는 `check-versions.ps1` 로 같은 버전을 올려 4파일만 커밋 → exe 복사 → **junction 을 먼저 끊고**(`[IO.Directory]::Delete(p,$false)`) `git worktree remove --force`
  (그대로 지우면 원본 node_modules 까지 지울 수 있다).
