# Mooring Fitting Studio — 부재 삭제, 새 단면 부재 추가, 앵글 단면 그림 계획 (2026-12-09)

현업 문의(2026-12-09, 선체설계1부): ① CSV 추출 정확도(추출기 담당 앞, 우리 범위 밖) ② 부재를 하나씩 지우는 기능
③ 단면 목록에 없는 T, L 바를 새로 만들어 부재 추가 ④ `250x90x10/15 UA` 가 T 바처럼 그려지는데 앵글로 계산하는지.
Atlas 챙길 것 `fmxfbccyi39`(회신).

## 지금 상태 (조사 결과)

- **삭제 도구**: Studio 에는 '그룹 삭제'(연결 그룹 통째로)와 'RBE 삭제'만 있다. bridge 가 아는 kind 에 `deleteElement` 는 없다
  (`Nastran_bridge/tests/test_hull_no_comment.py` 에 이름만 나오지만 모르는 kind 로 건너뛰는 시험이다).
- **고립 노드 정리**: bridge 에 `deleteRigid` 용 정리(F-2, `nastran_bridge.py` 3769행 부근)가 있다. 편집 뒤 어떤 요소, RBE, 질량에도 안 걸린 노드를 지운다. 부재 삭제에 그대로 쓸 수 있다.
- **해석 BDF**: `_build_solvable_edited_bdf` 는 살아남은 노드와 요소만 내보내고, 죽은 노드에 걸린 FORCE, MOMENT, SPC 는 **조용히 뺀다**. 부재 삭제로 하중점 노드가 사라지면 하중이 알림 없이 빠진다.
- **부재 추가**: `addElement { elementId, startNode, endNode, refElementId, propertyId?, grades? }`. 단면은 이미 있는 PID 만 쓴다. 새 부재는 CSV 행이 없어 [단면, 재질] 행 편집도 안 된다.
- **새 단면 치수 규칙**: 엔진 `PbeamlDimMapper`(원본), 백엔드 `mooring_row_edit._new_dims`, Studio `utils/sectionSketch.rowDims`(사본). 사본 둘은 '기존 치수에서 CSV 가 정하는 칸만 바꾸는' 방식이라 종류가 다른 단면(T → I)은 못 만든다.
- **앵글 단면**: 엔진은 ANGLE 과 TBAR 를 같은 I 형 PBEAML `[H, 면재 폭, 갑판 유효폭, 웹 두께, 면재 두께, 갑판 두께]` 로 만든다. 면재가 웹 가운데에 놓인다.
  강축 단면 2차 모멘트와 상하 단면계수는 면재 위치와 무관하므로 현 판정(강축 굽힘만, 2026-11-03 사용자 결정)의 값은 같다. 약축, 비틀림, 비대칭 굽힘만 다르고, 이는 지금 평가에서 뺀 항목이다.
- **사본 일치**: bridge 두 사본(`WorkBenchSubModule/Nastran_bridge`, `InHouseProgram/NastranBridge`) sha256 같음(074107ee…, 2026-12-09).
- **git**: Studio 0.1.99, 마지막 로컬 커밋 `82b693b`, 작업 트리 깨끗함. 엔진은 `0174b89` 뒤 22개 파일 미커밋(이번 작업은 엔진을 건드리지 않을 계획).

## 3번 문의 추적 결과 (2026-12-09, 현업 CSV `Desktop\temp\MooringFitting`, 3498호선)
- 재현함: 현재 70 InHouse 엔진으로 build-full 하면 PID 14 = PBEAML I `[263, 90, 850, 8, 13, 13]`, 문의 그림과 같다(250x90x10/15 UA 55행 중 부착판 15 mm 8행, 예 185~187행).
- 원인: 엔진 `PbeamlDimMapper.AngleToIBeam` 이 ANGLE 을 면재가 가운데인 I 로 만든다(TBAR 도 같은 함수 꼴). ANGLE 행 칸은 축 두 끝과 유효폭 네 모서리뿐이라 면재가 어느 쪽인지 CSV 에 없다. Studio 그림은 PBEAML I 를 그대로 그린다.
- 영향(갑판 850 x 13, 웹 8, 면재 90 x 13 순두께로 계산): 단면적, 중립축, 강축 Ix 9,193.5 cm⁴, 상면 W 2,088.9 cm³, 하면 W 419.8 cm³ 가 실제 앵글과 같다. 다른 것은 약축 I(+0.3%)와 주축 기울기 1.0°뿐이다(갑판 없는 앵글만이면 11.1°).
  갑판에 붙은 보강재는 옆으로 못 휘어 수평축 굽힘(σ = M·y/Ix)이 실제 거동이라 판정값은 바뀌지 않는다. 결함이 아니라 그림 표기 문제 → 1단계.

## 정할 것 (추천안 먼저)

| # | 질문 | 추천 | 이유 |
|---|------|------|------|
| D1 | 지우는 단위 | **고른 부재 여러 개를 한 번에**(`deleteElement { elementIds: [...] }`, 수정 내역 한 줄) | 사각형 선택이 이미 있다. 한 부재씩이면 CSV 행 하나(조각 여러 개)를 지우기 번거롭다 |
| D2 | 하중점이나 RBE 에 걸린 노드가 고립되는 삭제 | **막는다**(Studio 가 미리 막고 bridge 도 멈춤) | 해석 BDF 가 하중을 조용히 빼서 판정이 가벼워진다 |
| D3 | 삭제로 모델이 새 연결 그룹으로 갈라질 때 | **경고만 하고 허용** | 이미 '연결 그룹 N개' 경고와 Model Check 가 있다. 떨어진 조각은 이어서 '그룹 삭제' 로 지울 수 있다 |
| D4 | 지운 부재를 참조한 복제(reinforceOf), 나눈 조각(splitOf) | **함께 지운다**(목록을 확인 창에 보임) | 남기면 출처 없는 요소가 되어 해석 BDF 조립이 멈춘다 |
| D5 | 새 단면 종류 | **TBAR, ANGLE, FLATBAR 세 가지만** | 현업 요청이 T, L 바다. PBEAM 상수 직접 입력은 과하다 |
| D6 | 새 단면 입력 | **CSV 칸 그대로**(웹 높이, 웹 두께, 면재 폭, 면재 두께, 부착판 두께, 보강재 등급, 부착판 등급), 두께는 총두께로 받아 부식 마진을 뺀다 | 현업이 아는 표기 그대로다. 순두께 규칙을 사용자가 몰라도 된다 |
| D7 | 갑판 유효폭과 부재 방향 | **가장 가까운 기존 부재(참조)를 따른다**, 화면에 참조 이름을 보인다 | 유효폭은 엔진이 모델 하나에 한 값으로 정한다. 방향을 새로 묻지 않아도 된다 |
| D8 | 앵글 그림 | **단면 그림(정보 패널, 단면 편집 그림)만 L 모양으로**, 3D 는 그대로. 그림 아래 '판정은 강축 굽힘만 보므로 면재 위치와 무관' 한 줄 | 면재가 어느 쪽인지 CSV 에 확실한 칸이 없다. 3D 까지 바꾸면 비용 대비 얻는 것이 적다 |

## 단계 (작은 것부터)

### 1단계. 앵글 단면 그림 (Studio 만, 작음) — 구현 2026-12-09, Studio 0.1.100(70 로컬만, 미커밋)
- `utils/sectionSketch.js` 모델에 `faceSide`(ANGLE = 한쪽, TBAR = 가운데) 추가, `components/SectionSketch.jsx` 가 L 모양을 그린다. 판정 안내 한 줄.
- 시험: `sectionSketch.test.js` 에 ANGLE 과 TBAR 그림 모델 차이.
- 반영: Studio 버전만(백엔드, bridge 무관).

### 2단계. 부재 삭제 — 구현 2026-12-09, Studio 0.1.101(70 로컬만, 미커밋)
> **구현 결과**(계획과 다른 점 포함):
> - bridge `delete_elements_from_params` + `deck_load_node_ids`(두 사본 바이트 같음). 보강 복제(`reinforceOf`)만 함께 지운다. 분할 조각(`splitOf`)과 추가 부재(`addedFrom`)는 따로 선 부재라 남긴다(D4 를 좁힘).
> - 고아 노드: 요소, RBE(모델 + 수정 내역), 질량 어디에도 안 걸린 끝 노드만 지우고 그 노드의 SPC 도 뺀다. **하중 노드가 고아가 되면 막는다.** SPC 노드는 계획과 달리 막지 않는다(부재가 하나도 안 붙은 구속점은 해석에 영향 없음). MF 하중점은 RBE 독립 노드라 RBE 가 붙잡아 실제로는 고아가 되지 않는다(3498 확인).
> - 백엔드: 해석 BDF 의 하중 카드가 없어진 노드를 가리키면 조용히 빼지 않고 `ValueError` → 400(그룹 삭제, RBE 삭제에도 적용). 옛 bridge 면 `deleteElement` 를 거절. 행 편집은 원래 `eid in elements` 로 걸러 지운 요소가 자동으로 빠진다.
> - Studio: 도구 막대 '부재 삭제'(빨강), 3D 클릭으로 여러 개, 빨간 튜브 강조, 선택 막대 [지우기], Del, 함께 지울 복제와 노드 미리보기, 모델이 갈라지면 경고만(D3). CSV 표 상태 '부재 지움', '일부 지움'. 규칙 사본 = `utils/memberEdits.js deleteCheck`.
> - 실제 해석: 3498(현업 CSV)에서 E25(가운데), E90(끝) 삭제 → 1155 → 1153 부재, Nastran FATAL 0.
> - 커밋 전 리뷰(`hitess-code-reviewer`, 막아야 함 0)로 고친 것: 수정 내역에서 새 부재를 지우면 삭제 묶음 전체가 아니라 그 번호만 뺀다(`pruneDeletes`), 행 편집한 행의 부재를 모두 지웠으면 그 행 편집은 건너뛴다(`apply_row_edits(removed_ids)`, CSV 표는 '부재 지움'), 하중 노드 검사만 `EditRemovesLoadError` 로 400(다른 ValueError 는 500 + traceback), 새 번호는 지우기 전 모델 기준. 새 단면 참조는 같은 행 종류(앵글, T 바 / 평철)를 먼저 찾는다.
> - 남긴 차이: RBE 를 먼저 지우고 그 RBE 에 걸린 부재를 지우면 Studio 미리보기는 편집 전 RBE 로 고아 노드를 판단한다(서버가 더 엄격하므로 하중 노드면 서버가 400).
> - 안 한 것: 보고서 1.2 Scope 의 '지운 부재 N개' 한 줄(엔진 변경이 필요해 미룸).
1. **bridge** `deleteElement { elementIds }`:
   - 요소를 지우고 D4 의 딸린 요소도 지운다. 이어서 F-2 고립 노드 정리를 이 kind 에도 돌린다.
   - 고립될 노드가 하중(FORCE, MOMENT), SPC, RBE 독립 노드면 `SystemExit`(위치 담은 문구). 하중 정보가 model JSON 에 없으면 백엔드가 막는다(아래).
   - 두 사본에 같게 넣고 sha256 비교.
   - 시험: 끝 부재 삭제 후 고립 노드 제거, 가운데 부재 삭제 후 노드 유지, 하중 노드 고립 시 멈춤, 복제 동반 삭제.
2. **백엔드**:
   - `_build_solvable_edited_bdf` 에서 하중이나 SPC 카드가 죽은 노드를 가리키면 **빼지 말고 멈춘다**(지금은 조용히 뺌). deleteGroup 에도 같이 걸리므로 기존 시험으로 영향 확인.
   - `mooring_row_edit`: 행 편집 대상에서 지운 요소를 뺀다. CSV 표 상태에 '일부 지움', '모두 지움'.
   - 재질과 판정: 지운 요소는 결과에 없으니 바뀔 것 없음. 보고서 1.2 Scope 에 '사용자가 지운 부재 N개' 한 줄(11-12 나눈 부재, 추가 부재 문구와 같은 자리).
3. **Studio**:
   - 도구 막대에 '부재 삭제'(위험 색). 작업 패널 = 고른 부재 줄(이름, CSV 행, 길이), 딸려 지워질 요소, 고립되어 지워질 노드, 막는 이유.
   - 선택 막대(`EditSelectionBar`)에 부재를 고르면 [지우기], 키보드 Del.
   - `data/editedStage.js` 가 지운 요소를 빼고 그린다. 'CSV 로 안 돌아가는 수정' 수에 넣는다.
   - 시험: `editedStage.test.js`, 고립 노드와 하중점 검사 규칙(`utils/deleteCheck.js` 새로).
4. **실제 해석**: NewCase 샘플에서 부재 몇 개 지운 편집으로 Nastran 실행, FATAL 0, 평형 잔차 기준 안, 판정 표에서 그 부재가 빠짐.

### 3단계. 새 단면으로 부재 추가 — 구현 2026-12-09, Studio 0.1.101(70 로컬만, 미커밋)
> **구현 결과**:
> - intent: `addElement.params.newSection = { kind: ANGLE|TBAR|FLATBAR, cells: { "2","3","4","5" }, dims }`. `dims` 는 Studio 화면용이고 서버는 버리고 다시 계산한다. 참조(`refElementId`)는 Studio 가 같은 모양(앵글, T 바 = I 6칸 / 평철 = T 4칸)의 가장 가까운 부재로 정한다(D7).
> - 백엔드 `mooring_row_edit.new_section_dims`(행 편집의 `_new_dims` 를 그대로 씀) + `apply_new_sections`(분할 조각이나 다른 새 부재를 참조해도 단면을 따라감, 같은 치수면 PID 재사용). bridge 는 바꾸지 않음(`propertyId` 경로 그대로).
> - 엔진 일치 확인: 3498 에서 250x90x10/15 앵글을 새 단면으로 넣으니 엔진이 만든 P8 과 치수가 같아 그 PID 를 다시 썼다(부식 마진 2 mm). 300x100x11/16 은 새 PBEAML 207 로 나가 Nastran FATAL 0, 엔진 `solve-bdf` 판정에서 AH 등급으로 응력 계산됨. 결과 JSON 의 `propertyId` 는 엔진 내부 번호(`AddOrGet`)라 BDF PID 와 원래 다르다(모든 부재 공통, 결함 아님).
> - Studio: 부재 추가 창 세 번째 길 [새 단면](종류 3개, CSV 칸 입력, 단면 그림 미리보기, 유효폭과 갑판 출처 안내), 단면 목록에 '(새 단면)', 정보 패널은 고른 종류로 그림과 이름. 규칙 사본 = `utils/sectionSketch.js newSectionDims`.
> - 안 한 것: 엔진 보고서 이름표. 엔진 `ReadRowKinds` 는 MODEL_EVIDENCE 의 행 종류로만 이름을 지어, 새 단면 PID 는 종류 없이 치수만 나온다(앵글이면 'UA' 가 빠짐). 엔진은 건드리지 않았다.
1. **규칙 한 벌 더**: 백엔드 `mooring_row_edit` 에 `dims_from_cells(kind, cells, effective_width, deck_net, corrosion)`. 엔진 `AngleToIBeam`, `TbarToIBeam`, `FlatbarToTBeam` 와 같은 결과. Studio 미리보기는 `sectionSketch` 에 같은 함수.
   - 엔진 결과와 대조하는 시험(샘플 CSV 행 → 엔진 PBEAML 치수와 0.01 mm 안).
   - CLAUDE.md 사본 동기화 표에 한 줄 추가.
2. **intent**: `addElement` 에 `newSection { kind, cells, grades }` 를 더한다(`refElementId` 는 방향, 유효폭, category 용으로 유지).
   백엔드가 새 PBEAML(새 PID)을 만들고 bridge 에는 `propertyId` 로 넘긴다. 같은 치수 새 단면은 PID 하나를 같이 쓴다.
3. **재질**: 등급은 기존 `addElement params.grades` 경로(`<bdf>.grades.json`) 그대로.
4. **이름표**: 보고서 6장과 정보 패널에 `250x90x10/15 UA (added)`. 엔진 `ProfileInfo.ShortLabel` 은 CSV 행 종류로 이름을 만들므로, 새 부재의 종류와 칸을 엔진이 받을 길을 확인해야 한다(**확인할 것** — 안 되면 엔진 손대지 않고 보고서는 'added' 만).
5. **Studio**: 부재 추가 창의 단면 고르기에 세 번째 길 [새 단면]. 종류 3개 단추, CSV 칸 입력, 단면 그림 미리보기, 참조(가장 가까운 부재) 표시. 단면 목록에도 새로 만든 단면이 '(새 단면)' 으로 보여 다음 부재에 다시 쓸 수 있다.
6. **실제 해석**: 새 TBAR, ANGLE 부재를 넣어 Nastran 실행, 새 PID 의 PBEAML 이 엔진 규칙과 같은지, 판정 등급 반영.

### 4단계. 마무리
- Studio 버전 올림(단계마다 하나씩 또는 묶어서), 설명서 '부재 분할과 추가' 쪽에 삭제와 새 단면 추가, 업데이트 안내, 커밋 전 `hitess-code-reviewer`.
- 회신 메일 초안(`/mail`): 3단계 내용 + 앵글 설명 + 빨간 상자가 떨어진 그룹이면 지금도 [그룹 삭제] 로 된다는 안내 + CSV 추출 근거 사례(3498호선 PLATE below 면재 누락, 갑판에서 떨어진 부재 누락).

## 145 반영 (사용자 몫)
| 단계 | WorkBench git pull + 재시작 | InHouse 수동 교체 | Studio 공개 |
|---|---|---|---|
| 1 그림 | 아니요 | 없음 | `/studio-release mooring-fitting-studio` |
| 2 삭제 | 예(해석 BDF, 편집 적용) | `NastranBridge/nastran_bridge.py` | 예 |
| 3 새 단면 | 예(`mooring_row_edit`, 편집 적용, 보고서용 편집 기록) | `MooringFitting/MooringFitting.exe`(보고서 Scope 문장, 2026-12-09 오후) | 예 |

**보고서 Scope 보강(2026-12-09 오후, 사용자 확인 뒤 진행)**: 끝까지 시험(사용자 CSV → 새 단면 ANGLE 추가 + 부재 삭제 → 해석 → 보고서)에서 1.2 Scope 가 새 단면 부재를 'with the section and orientation of a reference member' 로 적고 지운 부재는 밝히지 않았다. 백엔드 `_record_edit_history` 가 `mooring_solve.model.json` 의 새 부재에 `sectionKind`, 맨 위에 `deletedElements` 를 남기고, 엔진 `ReadUserMembers`, `ApplyNewSectionKinds`, `MooringReportBuilder.ModelEditsSentence` 가 'added ... with a section not in the input (beam 900004: 300x100x11/16 UA), oriented as a reference member; 1 member(s) removed (beam 25)' 로 쓴다. 새 단면의 이름표도 'UA' 가 붙는다(출신 기록이 없어 치수만 나오던 것). 엔진 시험 4건(`ReportModelEditsTests`), 백엔드 시험 1건 추가. 남은 경고 '단면 물성을 확인하지 못한 property 1종' 은 원본 모델의 미사용 PID 22 때문이고 편집 없이도 나온다(이번 변경과 무관).

옛 bridge 가 `deleteElement` 를 모르는 kind 로 **조용히 건너뛰면** 지운 부재가 해석에 남는다. 백엔드가 bridge 판을 확인하고(편집 요약의 skipped 수 또는 사용법 문자열) 모르면 해석을 멈추게 한다.

## 비용 감
1단계 반나절, 2단계 하루~하루 반, 3단계 하루 반~이틀(엔진 이름표 확인 결과에 따라).
