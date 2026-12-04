# Chain Locker Assessment — 신설 계획

> 만든 날: 2026-12-04 · 상태: 1차 구현 커밋 `f370c79`, 1.8.2 릴리스(2026-12-04, 145 반영 전). 9절 확인 대기. 입출력 계약은 `docs/apps/chain-locker.md`
> 원본 계산서: `\\storage.hpc.hd.com\a476854\00_PROJECT\AA_300_CF44\[개인 자료]\권혁민 책임연구원\UnLock\복사본 Chain_Locker_Design - 3380.xlsx` (시트 `Simplified`, 작성 Shin Y.C, 26.10.15, Rev.0)
> 위치: Parametric Apps (모드 `Parametric`, 신호색 emerald)

## 1. 목적

Chain Locker(원형 바닥) 의 필요 용적, 지름 범위, 최소 높이를 검사하고, 벽과 바닥의 설계 하중과 필요 판 두께를 계산한다.
엑셀 `Simplified` 시트와 같은 값을 내는 것이 첫 목표다(골든 값은 6절).

## 2. 입력 (엑셀 노란 칸)

| 키 | 항목 | 기호 | 단위 | 엑셀 셀 | 기본값(3380) |
|---|---|---|---|---|---|
| `chain_diameter_mm` | Chain Diameter | d | mm | Y9 | 111 |
| `chain_length_m` | Chain length | L | m | Y10 | 385 |
| `chain_weight_ton` | Chain weight | W | ton | Y11 | 110 |
| `density_kg_m3` | Density | ρ | kg/m³ | Y12 | 7850 |
| `locker_diameter_m` | Chain Locker 지름 | D | m | Y17 | 3.2 |
| `locker_height_m` | Chain Locker 높이 | h | m | Y21 | 10 |
| `panel_length_mm` | 바닥 판 패널 길이 | a | mm | Y22 | 825 |
| `panel_breadth_mm` | 바닥 판 패널 폭 | b | mm | Y23 | 785 |

엑셀은 L, W 라벨이 'total' 이지만 값(111 mm 체인 385 m ≈ 110 t)은 **한쪽 Locker 에 들어가는 체인 한 줄** 이다. 화면 라벨은 '한쪽 체인 길이', '한쪽 체인 무게' 로 쓴다(9절 확인 항목).

## 3. 고정 상수 (엑셀에서 색 없는 상수)

| 상수 | 값 | 근거 |
|---|---|---|
| 지름 범위 | 26d ~ 32d | 엑셀(규칙 캡처는 30d ~ 35d, 9절) |
| Free depth | 1.5 m | 규칙 7.1.3 |
| 연직 가속도 계수 az | 1.0 | Simplified 고정값(Original 은 a0·kv·fQ 로 0.53 계산) |
| 부분 안전계수 γstat, γdyn | 1.05, 1.25 | 규칙 Table 2 Chain locker pT3 |
| 항복응력 σy | 235 MPa | 엑셀 |
| 벽 허용응력 | 0.9 σy = 211.5 MPa | 엑셀 |
| 굽힘응력 계수 Ca | 0.8 | 엑셀 |
| 부식 여유 | 2.0 mm | 규칙 7.2.3 |
| 최소 두께 | 5.0 mm | 규칙 7.2.4 |

상수는 서비스 모듈 맨 위에 이름 붙여 모으고, 결과 JSON 에도 `constants` 로 함께 싣는다(나중에 기준이 바뀌어도 그때 쓴 값이 기록에 남게).

## 4. 계산식 (엑셀 수식 그대로)

```
S      = 1.1 × d² × L / 100000                      [m³]  최소 용적
Dmin   = 26 d / 1000,  Dmax = 32 d / 1000             [m]   → 판정 Dmin ≤ D ≤ Dmax
A      = π D² / 4                                     [m²]  바닥 면적
hmin   = S / A + 1.5                                  [m]   → 판정 h ≥ hmin
부피   = A × h > S                                           → 판정
Pstat  = ρ g h / 1000                                 [kPa]  (g = 9.81)
Pdyn   = Pstat × az
Pw     = 1.05 Pstat + 1.25 Pdyn                       [kPa]  벽 설계 하중
Pb     = 2.0 × W × (1 + az) / A × 9.81                [kPa]  바닥 설계 하중
t_wall = max( Pw·r / (0.9σy + Pw) + 2 , 5 )          [mm]   (Pw MPa, r = D/2 mm)
αp     = 1.2 − b / (2.1 a)
t_bot  = max( 0.0158 αp b √(Pb / (Ca σy)) + 2 , 5 )   [mm]
```

## 5. 출력

엑셀 파란 칸(주 출력): Dmin, Dmax, 지름 판정, hmin, 높이 판정, 부피 판정, t_wall, t_bot.
중간값(화면 '계산 과정' 에 표시): S, A, Pstat, Pdyn, Pw, Pb, αp.

종합 판정 = 지름, 높이, 부피 세 검사 모두 O.K 면 통과. 두께는 '필요 두께' 라 판정이 없다(엑셀과 같음).

## 6. 골든 값 (3380 기본 입력)

| 값 | 엑셀 결과 |
|---|---|
| S | 52.179435 m³ |
| Dmin / Dmax | 2.886 / 3.552 m → O.K |
| A | 8.042477 m² |
| hmin | 7.987980 m → O.K |
| 부피 | O.K |
| Pstat = Pdyn | 770.085 kPa |
| Pw | 1771.1955 kPa |
| Pb | 536.700310 kPa |
| αp | 0.746898 |
| t_wall | 15.287837 mm |
| t_bot | 17.652178 mm |

백엔드 시험이 이 값을 소수 6자리까지 대조한다.

## 7. 참조 그림

엑셀에 그림 21장이 있으나 Simplified 계산에 쓰는 것은 아래뿐이다.

| 탭 | 그림 | 방식 |
|---|---|---|
| 참조 그림 | 원통 Locker 치수도(h, D, t_wall, t_bot 화살표) | **SVG 로 다시 그림**. 엑셀처럼 화살표 옆에 입력값과 계산 두께를 실시간으로 표시 |
| 참조 그림 | 바닥 판 패널 a, b 그림(Bottom) | SVG 로 다시 그림(원 안 점선 격자, a, b 화살표) |
| 계산 근거 | 규칙 7.1 Arrangement, 7.2 Scantlings, Table 2 (Chain locker 줄 강조) | 캡처 PNG 3장(엑셀에서 꺼낸 원본), 눌러서 크게 보기 |
| 계산 수식 | 4절 수식 | 화면 글로 표시 |

빼는 그림: a0, kv, fQ, cv, cHS, cRef 등 az 계산 근거 캡처 9장과 3380 호선 자료(주요 제원, Lightship, 측면도, 좌표계) 5장 — Simplified 는 az = 1 고정이라 쓰지 않는다.
그림 원본은 `openpyxl` 로 꺼낸다(DRM 평문 사본인 UnLock 경로에서). 저장소에 넣을 때 C: 에 쓴 PNG 가 DRM 에 감싸지는지 크기(+4096)와 첫 바이트(`\x89PNG`)로 확인한다.

## 8. 구현 범위

계산이 단순해서 **엔진 exe 를 만들지 않고 백엔드 파이썬 서비스로 계산한다.** 그래서 InHouse 수동 교체가 없고 145 반영은 `git pull` + 재시작으로 끝난다.

### 백엔드
1. `app/services/chain_locker_service.py` — 4절 계산(순수 함수 `calculate(inputs) -> dict`) + Analysis 기록(`program_name="Chain Locker Assessment"`, `input_info`, `result_info` 에 주 출력과 종합 판정).
2. `app/routers/chain_locker.py` — `POST /api/chain-locker/calculate`, pydantic 검증(모든 입력 `gt=0`, `b ≤ a` 아니면 경고).
3. `app/main.py` 라우터 등록, `services/app_settings.py` `GUARDED_ROUTES` 에 `("/api/chain-locker/", "Chain Locker Assessment")`, `services/program_registry.py` `_spec("chain-locker", ..., capabilities=("calculator","passport"), input_keys=("input_json",))`.
4. `seed_guides.py` 사용 안내 한 건.
5. `tests/test_chain_locker.py` — 골든 값 대조, 판정 경계(D = Dmin, h = hmin), 최소 두께 5 mm 가 걸리는 입력, 잘못된 입력 422.

### 프론트
1. `pages/analysis/ChainLockerAssessment.jsx` — D Type Lug 틀을 따른다: `AnalysisPageBanner`, `ReferenceFormulaTabs`(참조 그림 / 계산 근거 / 계산 수식), `CalcInputField`, `VerdictHeader` + `KeyFigures`(t_wall, t_bot, hmin), 검사 3줄 표(`VerdictBadge`), 계산 과정 표, `useDraftAutosave`, 입력과 결과 JSON 내려받기, `SolverCredit`.
2. `components/analysis/chainLocker/ChainLockerFigure.jsx`, `BottomPanelFigure.jsx` — 7절 SVG.
3. `assets/images/chain_locker_rule_*.png` — 규칙 캡처 3장.
4. 등록: `App.jsx` lazy + `case 'Chain Locker Assessment'`, `DashboardContext.jsx` 앱 목록(`category: "Chain Locker"` 또는 `"Outfitting"`, `devStatus` 는 처음 `Developing`), 메타(`apiEndpoint`), 입출력 형식, `ApiApps.jsx` API 설명.

### 문서
- `docs/apps/chain-locker.md`(입출력 계약), CLAUDE.md 문서 표에 한 줄.

## 9. 확인 필요 (사용자 결정)

| # | 항목 | 추천 |
|---|---|---|
| 1 | 지름 범위: 엑셀은 26d ~ 32d 사이를 요구. 규칙 캡처 7.1.2 는 '지름이 30d ~ 35d 를 넘지 않음' 으로 **최대값만** 정한다(하한 없음). 26d 하한과 32d 상한의 출처가 규칙 발췌에 없다 | 계산서 작성자에게 출처 확인. 확인 전에는 엑셀 값 유지 |
| 2 | αp 상한: 엑셀은 상한이 없다. b < 0.42a 면 αp > 1.0 이 된다(DNV 판 두께식은 보통 1.0 상한) | 규칙 원문 확인 후 상한 넣기. 지금 값(0.747)에는 영향 없음 |
| 3 | az: Simplified 는 1 고정(보수적), Original 은 선박 제원으로 0.53 | 1차는 1 고정. 선체 가속도 앱과 잇는 '선박 제원으로 계산' 은 요청이 있을 때 |
| 4 | 두께 판정: 엑셀은 필요 두께만 낸다 | 1차는 엑셀과 같게. '적용 두께' 입력과 판정은 2차 후보 |
| 5 | L, W 라벨: 'total' 이지만 실제는 한쪽 체인 | '한쪽 체인 길이(무게)' 로 표기 |
| 6 | 화면 기여자 이름(`SolverCredit`) | 엑셀 작성자 Shin Y.C 의 한글 이름 필요 |
| 7 | 앱 범주 이름 | `Outfitting` (Lug, Davit 처럼 대상 기준) |
| 8 | 벽 압력 모델: Pstat 이 강재 밀도 7850 으로 높이 전체(10 m, free depth 포함)를 채운 값이라 등가 질량 ρAh ≈ 631 t 로 체인 무게 110 t 의 약 6배다. 규칙 pT3, h3 정의와 다를 수 있다 | 엑셀 그대로 옮기고, 규칙 pT3 원문 확인 뒤 바꿀지 결정 |
| 9 | 부피 검사 중복: h ≥ S/A + 1.5 를 통과하면 A·h > S 는 항상 통과한다. 의미 있는 검사는 A(h − 1.5) ≥ S | 화면에는 엑셀과 같게 두되 '높이 검사에 포함됨' 으로 표시. 바꾸려면 결정 필요 |
| 10 | Pb 의 2.0 계수, 벽 허용응력 0.9σy, 바닥 Ca 0.8 의 출처가 규칙 발췌에 없다 | 계산서 작성자에게 확인(엑셀 값 유지) |

## 10. 진행 순서

1. 9절 1, 2, 6, 8, 10 확인(계산서 작성자) → 계획 확정. 확인 전에도 엑셀과 같은 값으로 구현은 시작할 수 있다(상수가 한곳에 모여 있어 나중에 바꾸기 쉽다).
2. 백엔드 서비스 + 시험(골든 값 통과).
3. 프론트 페이지 + SVG 그림 + 등록.
4. 커밋 전 점검(CLAUDE.md '커밋 전 점검' 1, 3, 4, 5, 7): 재시작 후 `/api/chain-locker/calculate` 실제 호출, `npm run build`, 아이콘 이름 충돌 확인, `hitess-code-reviewer`.
5. 배포 영향: `git pull + 재시작`(백엔드) + 프론트 재배포(`/wb-release`). InHouse 교체 없음.
