# Model Builder 엔진 회귀 측정 장치

계획서 `docs/plans/2026-11-12-modelbuilder-engine-overhaul-plan.md` 0단계 산출물.
수집한 실제 CSV 묶음마다 엔진을 돌리고, **사용자가 받는 BDF 그대로** Nastran 을 돌려 '바로 해석되는 모델인가'를 숫자로 낸다.

## 쓰는 법

```bash
# 70 InHouse 엔진으로 전체(약 62묶음, Nastran 포함 약 20~30분, 동시 3개)
python -X utf8 regress.py run --label base_v0
# 새로 빌드한 엔진
python -X utf8 regress.py run --label step2_wvol --exe <publish 폴더>\Cmb.Cli.exe
# 엔진만(빠름, Nastran 없이) / 일부 묶음만
python -X utf8 regress.py run --label quick --no-nastran --only 3469-1b41eb0c,8242-fa993eaa
# 두 실행 비교 → <새 폴더>/compare_to_<기준>.md
python -X utf8 regress.py compare ../../outputs/mb-engine-regress/base_v0 ../../outputs/mb-engine-regress/step2_wvol
# 지표 코드만 고쳤을 때(엔진, Nastran 다시 안 돌림)
python -X utf8 regress.py remeasure --label base_v0
```

- 시험 자료: `--corpus` 또는 환경 변수 `MB_CSV_CORPUS`(기본 `E:\HiTESS\ModelBuilderCsv`, manifest.csv 기준). **엔진 저장소(Public)에 CSV 를 넣지 않는다.**
- ⭐ **출력은 D: 에 쓴다**(사용자 지시 2026-11-25): 기본 출력 폴더 = `D:\mb-engine-regress`(D: 가 없는 PC 는 `outputs/mb-engine-regress`, 바꾸려면 환경 변수 `MB_REGRESS_OUT` 또는 `--out`). 실행 1회가 약 1.5 GB 라 2026-11-25 에 C: 가 가득 차(여유 0.8 GB) 회귀가 149묶음째에서 끊겼다. 11-25 이전 실행(`rel_a6188b0` 등 판정 파일만 남긴 것)은 `outputs/mb-engine-regress` 에 그대로 있고, 그 폴더에는 판정 파일만 있다. 아래 예시의 `../../outputs/mb-engine-regress/` 는 D: 경로로 읽는다. 엔진만 Nastran 과 함께 한 번 돌려 보는 시험도 C: 임시 폴더가 아니라 D: 에서 한다.
- ⭐ **검토가 끝나면 작업 파일을 바로 지운다**(사용자 지시 2026-11-25): 비교가 끝난 실행은 아래 '결과 폴더 정리'의 판정 파일만 남기고, 회귀용 exe 빌드와 임시 실행 결과도 지운다. 11-23 실행 24개를 정리하지 않아 C: 에 36 GB 가 쌓여 있었다(11-25 정리, C: 여유 7 → 40 GB). 지금 남은 최신 기준 = `D:\mb-engine-regress\s13c_crossing`(판정 파일만).
- 결과: `<출력 폴더>/<label>/`(git 미추적) — `summary.md`(표), `result.json`, 묶음마다 `metrics.json`(떠 있는 그룹 목록, RBE 목록, 겹친 노드).
- 묶음 ID = `<호선>-<입력 sha 8자리>`. 입력 내용이 같으면 실행이 여러 번이어도 한 묶음.
- 엔진 옵션은 화면 기본값(`--mesh-size 500 --ubolt-full-fix`). `--run-nastran` 은 쓰지 않는다 — 떨어진 그룹마다 SPC 를 덧붙여 결함을 가린다.
- 엔진 결과는 결정적이다(같은 입력 → 같은 BDF). 비교는 주석을 뺀 BDF 해시로 한다.

## 시험 자료 늘리기 — 주 1회 (`corpus.py`, 2026-11-23)

145 에 쌓이는 새 CSV 중 **처음 보는 묶음만** 돌리고 사람이 볼 후보를 고른다.
**2026-12-04 사용자 결정**: 145 가 보관 폴더를 UnLock 공유 `\\storage.hpc.hd.com\a476854\...\UnLock\MB_CSV` 로 통째로 넘기고, 70 은 점수판 **'새 CSV 수집' 탭**(절차도 1~7단계)의 버튼으로 그 폴더를 바로 읽는다(복사 없음). 2단계 명령(`collect_mb_csv.py` → `robocopy DataStorage\ModelBuilderCsv <UnLock\MB_CSV> /E`)은 탭에서 복사한다. 버튼 1 = `ingest --dry-run`(세기만), 버튼 2 = `triage --ingest`(말뭉치와 대장이 바뀜). 원본 경로와 마지막 결과는 `scoreboard/collect.json`, 실행 기록은 `D:\mb-engine-regress\_collect\`. 아래 손 절차도 그대로 쓸 수 있다. 수집 결과를 문제 대장, 전체 회귀, 현업 안내로 잇는 다음 설계는 `docs/plans/2026-12-04-mb-improvement-loop-plan.md`.

1. 사용자: 145 `HiTessWorkBenchBackEnd\DataStorage\ModelBuilderCsv` 폴더를 통째로 넘긴다(위 UnLock 공유, 또는 70 의 E:, D: — C: 에 두면 DRM 이 감쌀 수 있다).
2. `python -X utf8 corpus.py triage --ingest <그 폴더>`
   - ingest: manifest 를 따라 내용 해시가 새 CSV 만 `E:\HiTESS\ModelBuilderCsv` 에 더한다. 저장 규칙은 백엔드 `mb_csv_archive.archive_csv` 를 그대로 불러 쓴다(145 와 같은 규칙). 여러 번 돌려도 안전하다. 먼저 세기만 하려면 `ingest <폴더> --dry-run`.
   - 대장 `corpus_ledger.json` 에 없는 묶음 ID 만 `regress.py run --only` 로 돌린다(결과 `D:\mb-engine-regress\triage_<날짜>\`).
   - 보고서 `triage.md`: **처음 보는 지문**(미달 사유, 엔진 진단 코드, 제외와 오류 사유, 떠 있는 그룹 분류, 행 종류, 단면 계열, 배관 재질 중 대장에 없던 것)과 **고쳐 다시 올린 판**의 행 비교.
   - 새 묶음은 대장에 `status: new` 로 들어간다.
3. 처음 보는 지문의 대표 묶음을 Studio 로 보고, 사례로 삼을 것은 대장에서 `status` 를 `case` 로 바꾸고 판정을 `expected` 로 적는다.

| 명령 | 하는 일 |
|---|---|
| `corpus.py init --from <label>` | 처음 한 번. 그 회귀의 묶음을 기준선(`baseline`)으로 등록. 2026-11-23 `rel_a6188b0` 168묶음으로 만듦 |
| `corpus.py variants [--all]` | 고쳐 다시 올린 판끼리 행 비교(기본 = `new` 묶음이 뒤 판인 것만) |
| `corpus.py check <label>` | 대장의 `expected` 와 판정이 다른 묶음. 엔진을 고친 뒤 `compare` 와 함께 본다 |
| `corpus.py styles [--k 10]` | 계열과 모양새를 전체 자료로 다시 만든다 → `styles.json`(git), 대장의 `family`, `style`, 보고서 `D:\mb-engine-regress\styles_<날짜>.md` |
| `corpus.py problems init [--force]` | 문제 대장(`problems.json`)을 대장 지문으로 처음 채우고 진행 기록(`history.jsonl`) 첫 줄을 만든다(개선 순환 1단계, 2026-12-04). 이후 triage 가 끝날 때마다 자동 갱신 |
| `corpus.py problems full <label>` | 전체 회귀 결과로 문제마다 '지금 가진 묶음'을 다시 센다(0 이면 고쳐짐, 고쳐졌던 것이 다시 나오면 다시 나옴) |
| `corpus.py full [--no-nastran]` | 엔진을 고친 뒤 전체 회귀 → 직전 전체 회귀와 비교(통과에서 미달, 지표가 나빠진 묶음) → 문제 대장과 진행 기록. 점수판 수집 탭 [전체 회귀] 버튼과 같다(개선 순환 2단계) |
| `corpus.py focus` | 집중 묶음 ID 목록(모양새마다 대표 1~2개 + `focusExtra`) |

### 모양새 분류와 집중 묶음 (2026-11-26, 사용자 요청)

수집 CSV 168묶음 중 75% 가 앵글 배관 받침대라 전체 회귀 숫자는 그 모양새만 크게 보여 준다. 엔진과 Claude Code 의 집중 개선은 **집중 묶음 15개**로 먼저 보고(`regress.py run --only focus`, 약 1분), 끝에 168묶음 전체 회귀로 다른 모델이 나빠지지 않았는지 본다.
- **계열** = 구조와 배관 행 이름이 작은 쪽 기준 50% 넘게 겹치는 묶음(같은 모델을 고친 판). 168묶음 → 96계열.
- **모양새** = 계열 대표의 CSV 지표 16개(행 수, 배관 비중, 단면 종류 비율, U-bolt/직관, 크기, 관경, 장비 수 등)를 표준화해 Ward 로 10종류. 이름과 구성은 `styles_<날짜>.md`.
- `triage` 보고서 맨 앞 '모양새' 절: 새 묶음마다 '기존 계열의 새 판' / '처음 보는 계열(가장 가까운 종류)' / **'새 모양새 후보'**(어느 종류 반경의 1.25배보다도 멂). 후보는 Studio 로 보고, 넣을 것은 `styles.json` 의 `focusExtra` 에 묶음 ID 를 더한다(`styles` 를 다시 돌려도 남는다).
- 모델을 만든 뒤 계열이 30개 넘게 늘면 보고서가 `corpus.py styles` 로 다시 묶으라고 알린다.
- 한계: CSV 통계로만 나눈 것이다(화면으로 본 분류 아님). `focusExtra` 에는 사용자가 보는 샘플 `3454-98e6df58`(3454-35020)을 넣어 두었다.

- 대장 상태: `baseline` / `new`(선별만 됨) / `case`(사례로 고름) / `fixed`(엔진으로 고침) / `accepted`(그대로 둠). `expected` 예: `{"pass": false, "whyHas": ["입력 오류 행"], "note": "1점 TEE 는 제외 오류 유지(사용자 결정)"}`.
- 대장은 70 PC 에만 둔다(git 밖, 2026-11-27 사용자 지시 — 아래 '변환 채점' 첫 줄). **CSV 본문, 파일 이름, 사번은 넣지 않는다**(파일 이름에 사번이 들어 있다). 묶음 ID, 호선, 실행 날짜, 파일 해시, 판정, 지문만 둔다.
- ⚠ **같은 파일 이름 ≠ 고친 판.** AM 파일 이름이 '호선-블록-종류-사번_날짜'라 같은 날 다른 구역을 내보내면 이름이 같다. 2026-11-23 전체 자료에서 이름이 같고 내용이 다른 252쌍 중 행이 겹치는 것은 5쌍(겹침 100%)뿐이고 247쌍은 0% 였다. 그래서 행 이름이나 (종류, 위치)가 50% 넘게 겹칠 때만 고친 판으로 본다.
- 고친 판 5쌍에서 보인 사용자 손질: 배관 받침 `rest` 13/23 → 123456(8286), 배관 두께와 종류 42행(8286), 장비 `cog` 위치(3592), 구조 `weld` 빈칸 → end(3380), 배관 58행 더해 통과(3469). 엔진 개선 후보로 읽는다.
- 회귀 엔진 sha 가 대장 기준선과 다르면 보고서 머리에 ⚠ 를 띄운다(실패가 엔진 차이일 수 있다).

## 판정(계획서 4절 초안)과 참고 항목

판정 미달 사유: 엔진 종료 코드 ≠ 0, 입력 오류 행, 연결 그룹 2개 이상, 자중 해석 FATAL, 자동 구속(AUTOSPC), 자유-자유 0 Hz 모드 ≠ 6(그룹 1개일 때만 돌림).
질량 대조(1%)는 아직 없다 — CSV 질량 합계를 배관 밀도 규칙과 같게 세는 법을 정한 뒤 넣는다.

판정에 넣음(D10, 2026-11-16): 과대 변위(자중 > 500 mm). 참고(판정 미반영, 편입은 사용자 결정): 변위 큼(100~500 mm), 사라진 구조 행, 겹친 노드(1 mm 안), 요소와 같은 두 노드를 잇는 RBE, 꺾인 U-bolt RBE(배관 축 수직에서 10° 넘게).

- **사라진 구조 행** = 입력 감사에 'converted' 인데 그 행의 축선 위 표본 5점(10~90%) 모두에서 5 mm 안에 모델 부재가 없는 행. 이름이 아니라 형상으로 본다(CSV 는 한 이름을 여러 줄이 함께 쓰고, 같은 선 위 부재를 합치면 이름 하나만 남는다). 엔진이 그룹을 병진 이동한 경우도 여기에 잡힐 수 있다.
- **노이즈 제거로 지운 요소** = 단계 진단 `NOISE_REMOVED` 합계(계획서 B11).

⚠ 2026-11-12 블루스크린(ZsFw)으로 그 전 약 25분 동안 쓴 `regress.py` 와 `metrics.json` 26개가 NUL 로 손상됐다. 결과가 이상하면 `tr -cd '\000' < 파일 | wc -c` 로 먼저 본다. `remeasure` 로 `metrics.json` 은 다시 만들 수 있다.

**결과 폴더 정리(2026-11-19)**: 실행 1회 약 1GB(엔진 단계 덤프 `0[1-9]_*`, `in_stru.*`, `00_InputAudit.json`, `nas_*` 폴더)라 46GB 까지 쌓였다. 비교 기준 `base_v0`, `rel_237a6a4` 만 통째로 두고, 나머지 실행은 판정 파일(`result.json`, `summary.md`, `compare_*.md`, `metrics.json`, `engine_stdout.txt`, `00_Verdict`, `00_StageSummary`, `00_Decisions`)만 남겼다. `compare` 는 `result.json`, `metrics.json` 만 읽어 그대로 되지만, 정리한 실행에는 `remeasure` 를 못 쓴다(BDF 필요). 그 실행들의 엔진 빌드는 `outputs/mb-engine-exe/<label>` 에 남겨 두었다. 새 실행도 비교가 끝나면 같은 방식으로 정리한다.
**2026-11-25 추가 정리(사용자 승인)**: 통째로 두던 `base_v0`, `rel_237a6a4` 도 판정 파일만 남겼고(62묶음 시절 기준이라 168묶음 비교에 쓰지 않음), `outputs/mb-engine-exe` 의 예전 빌드 43개도 모두 지웠다(약 3 GB — 필요하면 엔진 git 기록에서 다시 빌드, 배포본은 InHouse 백업 사슬). 이제 어떤 예전 실행에도 `remeasure` 는 못 쓴다. 회귀용 exe 는 `D:\mb-engine-regress\_exe\<label>` 에 빌드하고 검토가 끝나면 지운다.

**회귀 위치(2026-11-26, 사용자 지시)**: 이 PC(70)에서 MB 엔진 회귀는 `D:\mb-engine-regress` 한 곳에서만 돌린다(출력과 회귀용 exe 모두). C: 의 `outputs/mb-engine-regress` 에는 예전 판정 파일만 있고 새로 쓰지 않는다. `regress.py` 는 D: 가 없으면 C: 로 떨어지니 `--out D:/mb-engine-regress` 를 명시한다.

## 사람 검토 자료와의 대응

| 출처 | 지적 | 지표 |
|---|---|---|
| 엔진 저장소 `csv/모델 변환 결과 검토.xlsx`(2026-05, 13개 모델) | 사다리 등이 그룹으로 빠짐 | 떠 있는 그룹(원인 분류) |
| 같은 곳 | U-bolt 누락으로 과대 변위(2,574~7,800 mm), Box U-bolt 누락 | 과대 변위, 받칠 구조 없는 U-bolt 노드 |
| 같은 곳 | RBE 순환 구조 중복 | 엔진 진단 `RBE2_CIRCULAR_DEPENDENCY` |
| `csv/KangSangHoonReview/CARGO COMP ROOM CSV 오류 정리.pptx`(2026-05-08) | RBE 가 꺾인 상태로 생성(예전 CSVtoBDF 보다 늘어남) | 꺾인 U-bolt RBE |
| 같은 곳 | Equivalence 안 됨 | 겹친 노드 쌍 |
| 같은 곳 | 같은 노드를 쓰는 요소와 RBE 가 동시에 있음 | 요소와 겹친 RBE |
| 같은 곳 | Stru, Pipe, RBE 번호가 구별 안 됨(HyperMesh 권상 해석 때 필요) | 지표 아님 — 번호 규칙 요청(계획서 정할 것) |

두 자료는 DRM 이라 UNC `UnLock\XLSX` 에 셸 복사해 읽었다.

## 변환 채점 (2026-11-26, 계획서 `docs/plans/2026-11-26-mb-conversion-scoreboard-plan.md`)

측정은 도구가, 채점은 Claude 채점 에이전트가, 최종 확인은 Codex 가 한다. 엔진이 스스로 점수를 매기지 않는다.
- **70 PC 전용, GitHub 에 올리지 않는다**(2026-11-27 사용자 지시): 채점과 점수판 파일(`scores/`, `scoreboard/`, `scoring/`, `score_probe.py`, `scoreboard_build.py`, `corpus.py`, `corpus_ledger.json`, `styles.*`, 계획서 `docs/plans/2026-11-26-mb-conversion-scoreboard-plan.md`)은 `.git/info/exclude` 로 git 에서 뺐다. 다른 PC 에는 없다. 백업이 없으니 지우지 말 것.
- 기준표 `scoring/rubric.md`(2.3판), 채점자 지시문 `scoring/scorer_prompt.md`, 확인자 지시문 `scoring/reviewer_prompt.md`, 측정 도구 `score_probe.py`(pack, sample, rbe, decision, near, ubolts, vanished, solve, scan).
- 채점표는 `scores/<엔진 label>/`. 첫 전체 기준선 = `scores/s15_full/`(계열 대표 96개, 요약 `summary.md`). 채점표의 `final` 이 Codex 이의를 반영한 확정 점수, `familyMembers` 는 그 점수를 물려받는 같은 계열 묶음.
- **나눠 채점(그 뒤로)**: 다시 매기는 것은 ① 새로 들어온 계열(`corpus.py triage` 의 '처음 보는 계열'), ② 엔진을 바꿔 BDF 가 달라진 계열 대표(`regress.py compare`), ③ 집중 묶음 15개. 순서: `regress.py run --label score_<엔진> --only <ID들>`(Nastran 포함, D:) → 채점 에이전트(3묶음씩, 작업 폴더를 따로) → Codex 확인(5개씩, 5시간 한도 98% 전까지) → `scores/<엔진>/` 에 복사 → D: 작업 파일 삭제. BDF 가 그대로인 계열은 앞 점수를 잇는다. **이은 계열도 앞 회차 채점표를 새 폴더(`scores/<새 회차>/`)에 복사해 둔다** — 점수판은 회차 폴더에 있는 채점표만 그 회차 점수로 보므로, 다시 채점한 것만 넣으면 나머지 계열이 그 회차에서 빠져 완성 수가 떨어진 것처럼 보이고 3D 도 안 열린다(2026-11-27 리뷰). 쉬운 글(`plain/`)도 함께 복사한다.
- **점수판(70 로컬 도구, 2026-11-26 사용자 결정으로 WorkBench 메뉴에서 뺌)**: 채점이나 재계산을 마치면 `scoreboard_build.py` 의 RUNS 에 판을 더하고(현재 판에는 회귀 출력 label `"regress"`) 돌린다. `scores/scoreboard.json` 을 다시 만들고, 현재 판 계열 대표의 최종 BDF 를 `D:\mb-engine-regress\_scoreboard\<판>\<묶음>.bdf` 로 복사한다(약 20 MB, git 밖). 그래서 **회귀 덤프를 지우기 전에** 돌린다. 보기 = `python -X utf8 scripts/mb_engine_regress/scoreboard/serve.py`(127.0.0.1:8765, 브라우저가 열림).
  - 화면은 엔진을 고쳐 가는 순서의 탭 넷이다. 화면 말은 쉬운 한국어로 쓴다(2026-11-26 사용자 요청): 계열 → 모델, 변환 점수 → 엔진 점수, 모델 점수 → 입력 점수, 판 → 회차, 기준표 → 채점 기준, 틀린 연결 → 잘못 이은 곳, scan → 자동 점검, 무개입 완성 → 완성. 엔진 표식(remark)과 판정 식은 `lib.js` 의 `REMARK_LABELS`, `humanizeHits` 가 풀어 쓰고, 원래 이름은 마우스를 올리면 보인다. 엔진에 새 remark 를 만들면 `REMARK_LABELS` 에 한 줄 더한다.
  - 채점자 설명 글(why, stageWhy, confidenceWhy, issues, cautions, Codex note)도 쉬운 말로 쓴다. 새 채점은 지시문(`scorer_prompt.md` '글 쓰는 법', `reviewer_prompt.md`)이 그렇게 쓰게 한다. 그 전에 채점한 3회차 96개는 2026-11-27 에 글만 다시 써서 `scores/s16_full_rubric23/plain/<묶음>.json` 에 두었다. 점수, 근거, 위치는 그대로다. `scoreboard_build.py` 의 `apply_plain` 이 이 글로 화면 글을 바꾸고 원래 글은 `latest.orig` 에 남긴다. 모델 화면의 '채점자 원문' 단추로 원래 글을 볼 수 있다. 채점표가 쉬운 글 파일보다 새것이면(다시 채점함) 쉬운 글은 건너뛴다.
    - **현황**: 회차별 변화(완성 수와 잘못 이은 곳 수로 엔진 발전을 본다), 어느 단계에서 멈췄나, 모델 유형별, 입력 CSV 문제로 깎인 점수.
    - **엔진 고칠 곳**: 잘못 이은 곳을 '잘못된 모양별'(판정 기준 가, 나, 다) 또는 '엔진 처리별'(remark — 고칠 코드를 가리킴)로 묶음 → 하나하나 → 3D. J, K 로 다음과 이전. 자동 점검이 못 잡는 엔진 감점(떠 있는 부분 등)은 따로 한 묶음.
    - **모델별 보기**: 목록, 3D, 근거 세 칸. 근거 글 속 `RBE 123`, `N123`, `E123` 을 누르면 3D 가 그 자리로 간다. '봤음' 표시는 그 브라우저(localStorage)에만 남는다.
    - **회차 비교**: 맨 위 판정 한 줄(나빠진 모델 = 엔진 점수나 단계가 내려갔거나 잘못 이은 곳이 늚). 엔진 커밋 전에 '나빠진 모델 없음'인지 본다. 입력 점수만 바뀐 것은 판정에 넣지 않는다.
  - 주소: `#status`, `#tasks`, `#cases/<묶음>`, `#cases/<묶음>/rbe/<번호>`, `#compare/<앞 판>/<뒤 판>`.
  - 3D 는 새로 만들지 않았다: WorkBench `frontend/src/components/bdfPreview/lb`(LogBook 뷰어 사본)와 `frontend/node_modules/three`, 백엔드 `app/services/bdf_preview` 변환기를 serve.py 가 그 자리에서 불러 쓴다. 그 셋을 고치면 이 도구도 바뀐다.
  - 계산 `scoreboard/lib.js`, 시험 `node --test scripts/mb_engine_regress/scoreboard/lib.test.js`. 측정 도구 결과(`scanWrong`, `ubGaps`)가 채점표에 있어야 엔진 다음 과제의 측정 순위가 나온다.
- 비용(2026-11-26 실측): 에이전트 1개(3묶음) 15~25만 토큰, 10~25분. 96계열 = 32개, 약 600만 토큰, 약 1시간 10분(8개씩 동시). Codex 5개 확인 = 5시간 한도 약 2%.
