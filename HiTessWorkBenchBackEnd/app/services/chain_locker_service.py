"""Chain Locker Assessment — 원형 Chain Locker 용적, 치수 검사와 필요 판 두께 계산.

원본: Chain_Locker_Design - 3380.xlsx 의 Simplified 시트(작성 신윤철, 26.10.15, Rev.0).
계산이 단순해 엔진 exe 없이 여기서 직접 계산한다(InHouse 교체 없음, git pull + 재시작으로 반영).

⚠ 엑셀 수식을 그대로 옮겼다. 아래 상수 중 출처가 규칙 발췌에 없는 것(지름 범위 26d~32d,
   Pb 의 2.0 계수, 벽 허용응력 0.9σy, Ca 0.8)과 αp 상한 누락은 작성자 확인 대기 중이다
   (docs/plans/2026-12-04-chain-locker-assessment-plan.md 9절). 바꿀 때는 이 상수만 고친다.
"""
import json
import logging
import math
import os
from datetime import datetime

from .. import database, models

logger = logging.getLogger(__name__)

_SERVICES_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(os.path.dirname(_SERVICES_DIR))
_USER_CONNECTION_DIR = os.path.join(_BACKEND_DIR, "userConnection")

PROGRAM_NAME = "Chain Locker Assessment"

# 엑셀에서 색 없는 칸(고정값). 결과 JSON 에도 그대로 실어 그때 쓴 값을 기록에 남긴다.
CONSTANTS = {
    "diameter_min_factor": 26.0,      # D 하한 = 26 d (엑셀, 출처 확인 대기)
    "diameter_max_factor": 32.0,      # D 상한 = 32 d (엑셀, 출처 확인 대기)
    "free_depth_m": 1.5,              # 규칙 7.1.3
    "az": 1.0,                        # 연직 가속도 계수 — Simplified 는 1 고정
    "gamma_stat": 1.05,               # 규칙 Table 2, Chain locker pT3
    "gamma_dyn": 1.25,
    "gravity": 9.81,
    "bottom_load_factor": 2.0,        # Pb = 2.0 W (1+az) / A (엑셀, 출처 확인 대기)
    "yield_MPa": 235.0,
    "wall_allowable_ratio": 0.9,      # 벽 허용응력 = 0.9 σy (엑셀)
    "bending_coefficient_ca": 0.8,    # 바닥 Ca (엑셀)
    "corrosion_mm": 2.0,              # 규칙 7.2.3
    "min_thickness_mm": 5.0,          # 규칙 7.2.4
}

INPUT_KEYS = (
    "chain_diameter_mm", "chain_length_m", "chain_weight_ton", "density_kg_m3",
    "locker_diameter_m", "locker_height_m", "panel_length_mm", "panel_breadth_mm",
)


def _calculate(inputs: dict) -> dict:
    """엑셀 Simplified 시트와 같은 순서로 계산한다. inputs 는 INPUT_KEYS 의 양수."""
    c = CONSTANTS
    d = float(inputs["chain_diameter_mm"])
    length = float(inputs["chain_length_m"])
    weight = float(inputs["chain_weight_ton"])
    rho = float(inputs["density_kg_m3"])
    dia = float(inputs["locker_diameter_m"])
    height = float(inputs["locker_height_m"])
    a = float(inputs["panel_length_mm"])
    b = float(inputs["panel_breadth_mm"])
    if b > a:
        # a, b 를 바꿔 넣으면 αp 가 작아지거나 음수가 되어 바닥 두께가 비보수적으로 나온다.
        raise ValueError("바닥 판 패널 폭 b 는 길이 a 보다 클 수 없습니다.")

    # 1.2 Chain Locker Dimension
    min_volume = 1.1 * d ** 2 * length / 100000.0                 # S [m3]
    dia_min = c["diameter_min_factor"] * d * 0.001                 # [m]
    dia_max = c["diameter_max_factor"] * d * 0.001
    area = math.pi * dia ** 2 / 4.0                                # A [m2]
    height_min = min_volume / area + c["free_depth_m"]             # h min [m]
    volume = area * height

    # 2.1 Load
    az = c["az"]
    g = c["gravity"]
    p_stat = rho * g * height * 0.001                              # [kPa]
    p_dyn = p_stat * az
    p_wall = c["gamma_stat"] * p_stat + c["gamma_dyn"] * p_dyn
    p_bottom = c["bottom_load_factor"] * weight * (1.0 + az) / area * g

    # 2.2 Scantling
    sigma_allow = c["wall_allowable_ratio"] * c["yield_MPa"]       # [MPa]
    p_wall_mpa = p_wall * 0.001
    radius_mm = dia / 2.0 * 1000.0
    t_wall_net = p_wall_mpa * radius_mm / (sigma_allow + p_wall_mpa)
    t_wall_gross = t_wall_net + c["corrosion_mm"]
    t_wall = max(t_wall_gross, c["min_thickness_mm"])

    alpha_p = 1.2 - b / (2.1 * a)
    t_bot_net = 0.0158 * alpha_p * b * math.sqrt(p_bottom / (c["bending_coefficient_ca"] * c["yield_MPa"]))
    t_bot_gross = t_bot_net + c["corrosion_mm"]
    t_bot = max(t_bot_gross, c["min_thickness_mm"])

    dia_ok = dia_min <= dia <= dia_max
    height_ok = height >= height_min
    volume_ok = volume > min_volume
    checks = [
        {"key": "diameter", "label": "지름 범위", "value": dia, "unit": "m",
         "limit_min": dia_min, "limit_max": dia_max, "ok": dia_ok},
        {"key": "height", "label": "최소 높이", "value": height, "unit": "m",
         "limit_min": height_min, "limit_max": None, "ok": height_ok},
        {"key": "volume", "label": "용적", "value": volume, "unit": "m3",
         "limit_min": min_volume, "limit_max": None, "ok": volume_ok},
    ]

    warnings = []
    if alpha_p > 1.0:
        warnings.append("αp 가 1.0 을 넘습니다(b < 0.42a). 엑셀처럼 상한 없이 계산했습니다.")

    all_ok = dia_ok and height_ok and volume_ok
    return {
        "program": PROGRAM_NAME,
        "inputs": {k: float(inputs[k]) for k in INPUT_KEYS},
        "constants": dict(CONSTANTS),
        "dimension": {
            "min_volume_m3": min_volume,
            "diameter_min_m": dia_min,
            "diameter_max_m": dia_max,
            "bottom_area_m2": area,
            "height_min_m": height_min,
            "volume_m3": volume,
        },
        "load": {
            "az": az,
            "p_stat_kPa": p_stat,
            "p_dyn_kPa": p_dyn,
            "p_wall_kPa": p_wall,
            "p_bottom_kPa": p_bottom,
        },
        "scantling": {
            "sigma_allow_MPa": sigma_allow,
            "t_wall_mm": t_wall,
            "t_wall_by_min": t_wall_gross < c["min_thickness_mm"],
            "alpha_p": alpha_p,
            "t_bottom_mm": t_bot,
            "t_bottom_by_min": t_bot_gross < c["min_thickness_mm"],
        },
        "checks": checks,
        "warnings": warnings,
        # 계산서 생성기(generic 어댑터)가 'verdict' 의 OK/NG 낱말로 판정을 읽는다.
        "verdict": "OK" if all_ok else "NG",
    }


_NON_FINITE_MESSAGE = "입력값이 너무 작거나 커서 계산할 수 없습니다. 단위(mm, m, ton)를 확인하세요."


def _all_finite(value) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_all_finite(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_all_finite(v) for v in value)
    return True


def calculate(inputs: dict) -> dict:
    """계산 결과를 돌려준다. 계산할 수 없는 입력은 ValueError(라우터가 422 로 바꿈).

    상한은 라우터가 막지만 하한은 0 초과뿐이라, 1e-300 같은 값은 바닥 면적이 0 이 되어
    ZeroDivisionError, 1e-160 은 결과에 inf 가 생겨 JSON 응답을 만들지 못한다(둘 다 500).
    작업 폴더를 만들기 전에 여기서 거른다.
    """
    try:
        result = _calculate(inputs)
    except (ZeroDivisionError, OverflowError) as exc:
        raise ValueError(_NON_FINITE_MESSAGE) from exc
    if not _all_finite(result):
        raise ValueError(_NON_FINITE_MESSAGE)
    return result


def _make_work_dir(employee_id: str) -> tuple[str, str]:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_employee_id = (employee_id or "unknown").replace(os.sep, "_")
    work_dir = os.path.abspath(os.path.join(_USER_CONNECTION_DIR, f"{timestamp}_{safe_employee_id}_ChainLocker"))
    os.makedirs(work_dir, exist_ok=True)
    return work_dir, timestamp


def run_chain_locker(inputs: dict, employee_id: str) -> dict:
    """계산하고 입력과 결과 JSON 을 작업 폴더에 남긴 뒤 Analysis 기록을 저장한다."""
    result = calculate(inputs)

    work_dir, timestamp = _make_work_dir(employee_id)
    input_path = os.path.join(work_dir, "input.json")
    output_path = os.path.join(work_dir, "result.json")
    with open(input_path, "w", encoding="utf-8") as f:
        json.dump(result["inputs"], f, ensure_ascii=False, indent=2)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    db = database.SessionLocal()
    try:
        db.add(models.Analysis(
            project_name=f"ChainLocker_{timestamp}",
            program_name=PROGRAM_NAME,
            employee_id=employee_id,
            status="Success",
            input_info=result["inputs"],
            result_info={
                "input_json": input_path,
                "output_json": output_path,
                "verdict": result["verdict"],
                "t_wall_mm": round(result["scantling"]["t_wall_mm"], 3),
                "t_bottom_mm": round(result["scantling"]["t_bottom_mm"], 3),
                "height_min_m": round(result["dimension"]["height_min_m"], 3),
            },
            source="Workbench",
        ))
        db.commit()
    except Exception as db_e:
        logger.error("DB save error: %s", str(db_e))
    finally:
        db.close()

    return result
