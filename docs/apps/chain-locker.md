# Chain Locker Assessment — 입출력 계약

계획과 확인 대기 항목: `docs/plans/2026-12-04-chain-locker-assessment-plan.md`

## 기본 정보

| 항목 | 값 |
|------|-----|
| 앱 이름 | `Chain Locker Assessment` |
| 메뉴 라벨 | `'Chain Locker Assessment'` (App.jsx renderPage) |
| devStatus | `Developing` |
| 카테고리 | Parametric (`category: "Chain Locker"`) |
| 기여자 | 신윤철 (원본 엑셀 작성자) |
| 원본 | `Chain_Locker_Design - 3380.xlsx` Simplified 시트 (평문 사본 UNC UnLock 폴더) |

## 실행 방식

엔진 exe 없음. 백엔드 `app/services/chain_locker_service.py` 가 직접 계산한다.
145 반영은 `git pull` + 재시작뿐(InHouse 교체 없음).

- API: `POST /api/chain-locker/calculate` (라우터 `app/routers/chain_locker.py`, `GUARDED_ROUTES` 등록)
- 작업 폴더: `userConnection/<시각>_<사번>_ChainLocker/` 에 `input.json`, `result.json`
- 계산서: `program_registry` `chain-locker` (report_scope supported, generic 어댑터가 결과의 `verdict` OK/NG 를 읽음)

## 입력 (모두 0 보다 크고 상한 이하, b ≤ a)

`chain_diameter_mm`, `chain_length_m`, `chain_weight_ton`, `density_kg_m3`, `locker_diameter_m`, `locker_height_m`, `panel_length_mm`, `panel_breadth_mm`
L, W 는 한쪽 Locker 에 들어가는 체인 한 줄 기준(엑셀 라벨은 total 이지만 값이 한쪽 기준).

- 상한: d 1000 mm, L 10000 m, W 10000 t, ρ 30000, D 100 m, h 100 m, a, b 100000 mm. 무한대와 NaN 거절. 백엔드 라우터와 프론트 `utils/chainLocker.js` 두 곳에 같은 값(사본 동기화 표).
- **b > a 는 거절한다**(엑셀에는 없는 검사). a, b 를 바꿔 넣으면 αp 가 작아지거나 음수가 되어 바닥 두께가 최소 5 mm 로 비보수적으로 나오기 때문(2026-12-04 리뷰 지적).

## 결과 JSON

```
{ program, inputs, constants,
  dimension: { min_volume_m3, diameter_min_m, diameter_max_m, bottom_area_m2, height_min_m, volume_m3 },
  load: { az, p_stat_kPa, p_dyn_kPa, p_wall_kPa, p_bottom_kPa },
  scantling: { sigma_allow_MPa, t_wall_mm, t_wall_by_min, alpha_p, t_bottom_mm, t_bottom_by_min },
  checks: [{ key: diameter|height|volume, label, value, unit, limit_min, limit_max, ok }],
  warnings: [string], verdict: "OK" | "NG" }
```

`result_info`(DB): `input_json`, `output_json`, `verdict`, `t_wall_mm`, `t_bottom_mm`, `height_min_m`.

## 고칠 때 주의

- 고정 상수는 서비스 맨 위 `CONSTANTS` 한 곳에 있다. 화면의 '계산 수식' 탭 문구(`ChainLockerAssessment.jsx` `FORMULAS`)도 같이 고친다.
- 골든 값 시험 `tests/test_chain_locker.py` 는 엑셀 3380 결과 그대로다. 상수를 바꾸면 이 시험이 깨지는 것이 정상이니 새 기준값과 출처를 함께 적는다.
- 참조 그림 SVG = `components/analysis/chainLocker/ChainLockerFigures.jsx`, 규칙 캡처 = `assets/images/ChainLocker_rule_*.png`(엑셀에서 꺼냄, Table 2 의 Chain locker 줄은 노란 상자로 강조).
