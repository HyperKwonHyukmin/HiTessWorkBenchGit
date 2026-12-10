# LogBook 3D 뷰어 사본 — 여기서 고치지 말 것

All Projects 의 BDF 3D 미리보기(`../BdfPreviewDialog.jsx`)가 쓰는 Hi-TESS LogBook 뷰어 엔진·계산 모듈의 **무수정 사본**이다.

| 이 폴더 | LogBook 원본 (`C:\Coding\Logbook\frontend\src\`) |
|---|---|
| `components/viewer/viewerEngine.js` | `components/viewer/viewerEngine.js` |
| `lib/*.js` (13개) | `lib/` 같은 이름 |

- 원본 커밋 `20b3eaa`(LogBook), 2026-10-21 복사. lbm 형식 **v2** — 백엔드 `app/services/bdf_preview/`(LogBook `backend/app/bdf/` 사본)와 짝이다.
- 2026-12-10 다시 복사(LogBook `b2ed25b` 시점): 솔리드 요소 겉면(`4ca2df7`, `7ab75ee`), Abaqus 이름표(`1f2498c`), 첫 화면 경계 계산 재사용(`a297d4e`). 백엔드 `model.py`, `lbm.py`, 새 `solids.py` 와 이 폴더 `viewerEngine.js`, `lib/` 의 elementInfo, legend, modelIndex, nodeCheck, pidPalette. 요약의 요소 수는 `elementCount()`(솔리드는 겉면이 아니라 요소 수)로 `BdfPreviewDialog.jsx` 에서 맞췄다. 다시 복사할 때는 `cp` 로 바이트째 옮긴다(셸 출력으로 옮기면 끝 줄바꿈이 빠짐).
  알려진 한계(LogBook 원본도 같음, 2026-12-10 Codex 검토로 확인, 원본에서 고친 뒤 다시 복사할 것): ① 솔리드 겉면이 모두 쉘로 덮이면 `elementCount()` 가 솔리드 수를 빼먹는다(`faces === 0` 에서 일찍 끝남). ② 10절점 사면체처럼 중간 절점에만 보가 붙으면 `computeGroups()` 가 겉면 꼭짓점만 보므로 떨어진 그룹으로 잘못 나눈다.
- 폴더 구조를 원본과 같게 둬서 import 경로(`../../lib/…`)를 고치지 않았다. 다시 복사할 때도 덮어쓰기만 하면 된다.
- three 는 LogBook 과 같은 `~0.184.0` 이다. WorkBench three 를 올리고 내릴 때 이 엔진도 같이 확인할 것.
- 고칠 일이 생기면 LogBook 에서 고치고 백엔드·프런트 사본을 함께 다시 복사한다.
