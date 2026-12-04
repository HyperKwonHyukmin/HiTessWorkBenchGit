"""Chain Locker Assessment — 엑셀 Simplified 시트(3380 기본값) 결과와 같아야 한다."""
import pytest
from pydantic import ValidationError

from app.routers import chain_locker
from app.services import chain_locker_service as svc

BASE = {
    "chain_diameter_mm": 111, "chain_length_m": 385, "chain_weight_ton": 110,
    "density_kg_m3": 7850, "locker_diameter_m": 3.2, "locker_height_m": 10,
    "panel_length_mm": 825, "panel_breadth_mm": 785,
}


def test_matches_excel_simplified_sheet():
    r = svc.calculate(BASE)
    dim, load, sc = r["dimension"], r["load"], r["scantling"]
    # 엑셀 계산값(openpyxl data_only 로 읽은 캐시 값)
    assert dim["min_volume_m3"] == pytest.approx(52.179435, abs=1e-6)
    assert dim["diameter_min_m"] == pytest.approx(2.886, abs=1e-9)
    assert dim["diameter_max_m"] == pytest.approx(3.552, abs=1e-9)
    assert dim["bottom_area_m2"] == pytest.approx(8.042477193189871, abs=1e-9)
    assert dim["height_min_m"] == pytest.approx(7.987980474993946, abs=1e-9)
    assert load["p_stat_kPa"] == pytest.approx(770.085, abs=1e-9)
    assert load["p_dyn_kPa"] == pytest.approx(770.085, abs=1e-9)
    assert load["p_wall_kPa"] == pytest.approx(1771.1955000000003, abs=1e-9)
    assert load["p_bottom_kPa"] == pytest.approx(536.7003096577008, abs=1e-9)
    assert sc["alpha_p"] == pytest.approx(0.7468975468975468, abs=1e-12)
    assert sc["t_wall_mm"] == pytest.approx(15.287836612703757, abs=1e-9)
    assert sc["t_bottom_mm"] == pytest.approx(17.65217788820081, abs=1e-9)
    assert [c["ok"] for c in r["checks"]] == [True, True, True]
    assert r["verdict"] == "OK"
    assert r["warnings"] == []


def test_diameter_out_of_range_fails():
    assert svc.calculate({**BASE, "locker_diameter_m": 2.8})["verdict"] == "NG"
    assert svc.calculate({**BASE, "locker_diameter_m": 3.6})["verdict"] == "NG"
    # 경계값(26d, 32d)은 엑셀처럼 통과
    assert svc.calculate({**BASE, "locker_diameter_m": 2.886})["checks"][0]["ok"]
    assert svc.calculate({**BASE, "locker_diameter_m": 3.552})["checks"][0]["ok"]


def test_height_below_minimum_fails():
    r = svc.calculate({**BASE, "locker_height_m": 7.9})
    assert r["checks"][1]["ok"] is False
    assert r["verdict"] == "NG"


def test_minimum_thickness_governs_light_case():
    r = svc.calculate({**BASE, "density_kg_m3": 100, "chain_weight_ton": 1, "panel_breadth_mm": 400})
    assert r["scantling"]["t_wall_mm"] == 5.0 and r["scantling"]["t_wall_by_min"]
    assert r["scantling"]["t_bottom_mm"] == 5.0 and r["scantling"]["t_bottom_by_min"]


def test_alpha_cap_warning():
    assert any("αp" in w for w in svc.calculate({**BASE, "panel_breadth_mm": 300})["warnings"])


def test_swapped_panel_sides_rejected():
    # a, b 를 바꿔 넣으면 αp 가 음수가 되어 바닥 두께가 5 mm 로 잘못 나오던 결함(리뷰 지적)
    with pytest.raises(ValueError):
        svc.calculate({**BASE, "panel_length_mm": 300, "panel_breadth_mm": 785})
    with pytest.raises(ValidationError):
        chain_locker.ChainLockerRequest(**{**BASE, "panel_length_mm": 300, "panel_breadth_mm": 785})
    # 정사각 패널(b = a)은 허용
    chain_locker.ChainLockerRequest(**{**BASE, "panel_breadth_mm": 825})


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 1e200])
def test_infinite_or_huge_input_rejected(value):
    with pytest.raises(ValidationError):
        chain_locker.ChainLockerRequest(**{**BASE, "chain_diameter_mm": value})


def test_constants_recorded_in_result():
    assert svc.calculate(BASE)["constants"] == svc.CONSTANTS


@pytest.mark.parametrize("key", list(BASE))
def test_non_positive_input_rejected(key):
    with pytest.raises(ValidationError):
        chain_locker.ChainLockerRequest(**{**BASE, key: 0})


def test_router_passes_inputs_without_employee_id(monkeypatch):
    seen = {}

    def fake_run(inputs, employee_id):
        seen.update(inputs=inputs, employee_id=employee_id)
        return {"ok": True}

    monkeypatch.setattr(chain_locker, "run_chain_locker", fake_run)
    monkeypatch.setattr(chain_locker, "authenticated_employee_id", lambda claimed, current: current)
    chain_locker.calculate(chain_locker.ChainLockerRequest(**BASE, employee_id="X"), current_user="A123456")
    assert seen["employee_id"] == "A123456"
    assert set(seen["inputs"]) == set(BASE)


@pytest.mark.parametrize("value", [1e-160, 1e-300])
def test_tiny_diameter_rejected_before_work_dir(value, monkeypatch):
    # 너무 작은 지름은 면적 0(ZeroDivisionError) 또는 inf 결과로 500 이 되던 입력이다.
    made = []
    monkeypatch.setattr(svc, "_make_work_dir", lambda emp: made.append(emp) or ("x", "t"))
    with pytest.raises(ValueError, match="너무 작거나 커서"):
        svc.run_chain_locker({**BASE, "locker_diameter_m": value}, "A000000")
    assert made == []


def test_router_turns_value_error_into_422(monkeypatch):
    from fastapi import HTTPException

    def boom(inputs, employee_id):
        raise ValueError("계산 불가")

    monkeypatch.setattr(chain_locker, "run_chain_locker", boom)
    monkeypatch.setattr(chain_locker, "authenticated_employee_id", lambda claimed, current: current)
    body = chain_locker.ChainLockerRequest(**BASE)
    with pytest.raises(HTTPException) as info:
        chain_locker.calculate(body, current_user="A000000")
    assert info.value.status_code == 422 and info.value.detail == "계산 불가"
