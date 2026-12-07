"""표준집 러그 치수 → 형상 → (해석 때) 메시 (2026-11-12, 계획 docs/plans/2026-11-12-lug-param-catalogue-plan.md).

치수 → 형상은 엔진의 lugshell.params 를 import 한다(services/lug_params). 모듈이 없는 PC(서버에 InHouse 복사본이
아직 없을 때)는 건너뛴다. 저장소의 실제 치수 파일(DrawingBook/params)로 시험한다.
"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database
from app.dependencies import require_auth
from app.routers import analysis
from app.services import drawing_book, lug_params

try:
    lug_params.module()
except lug_params.LugParamsUnavailable:  # pragma: no cover — 모듈 없는 PC
    pytest.skip("lugparams 모듈이 없음", allow_module_level=True)


def _client(db_session, employee_id="OWNER01"):
    app = FastAPI()
    app.include_router(analysis.router)

    def override_db():
        yield db_session

    app.dependency_overrides[database.get_db] = override_db
    app.dependency_overrides[require_auth] = lambda: employee_id
    return TestClient(app)


def _page(code):
    return next(i["pdfPage"] for i in drawing_book.load_index()["items"] if i["aliases"][0] == code)


@pytest.mark.parametrize("code,plates,mass", [("D-50", 7, 42.82), ("D-25", 7, 21.8), ("L-25", 1, 16.16)])
def test_catalogue_params_build_same_shape(code, plates, mass):
    pf = lug_params.load_params(code)
    assert pf and pf["source"] in ("auto", "hand")
    design, info = lug_params.build(pf["form"], pf["values"], code, pf.get("review"))
    assert len(design["plates"]) == plates
    assert info["mass_kg"] == pytest.approx(mass, abs=0.1)
    assert info["mass_kg"] == pytest.approx(pf["mass_kg"], abs=0.01)  # 색인 때 잰 질량과 같다


def test_every_convertible_item_has_params():
    items = [i for i in drawing_book.load_index()["items"] if i.get("convertible")]
    assert len(items) == 11
    for i in items:
        assert i.get("params") and lug_params.load_params(i["aliases"][0]) is not None, i["code"]


def test_contradiction_is_reason_not_crash():
    pf = lug_params.load_params("D-50")
    bad = dict(pf["values"], arc_R=400)  # 위 원과 옆 오목 원이 겹침
    with pytest.raises(ValueError, match="치수 모순"):
        lug_params.build(pf["form"], bad)
    with pytest.raises(ValueError, match="비어 있음"):
        lug_params.build(pf["form"], {k: v for k, v in pf["values"].items() if k != "hole_d"})


def test_load_params_rejects_path_tricks():
    assert lug_params.load_params("../book_index") is None
    assert lug_params.load_params("D-50/../x") is None


def test_params_route_returns_geometry(db_session):
    r = _client(db_session).get(f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/params")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["form"] == "d_type_lug" and len(d["design"]["plates"]) == 7
    assert {f["name"] for f in d["fields"]} >= set(d["values"]) - {"material"} | {"material"}


def test_params_route_404_for_item_without_params(db_session):
    page = next(i["pdfPage"] for i in drawing_book.load_index()["items"] if not i.get("params"))
    assert _client(db_session).get(f"/api/analysis/drawing-to-analysis/book/{page}/params").status_code == 404


def test_geometry_route_422_on_contradiction(db_session):
    pf = lug_params.load_params("L-25")
    c = _client(db_session)
    ok = c.post("/api/analysis/drawing-to-analysis/lug-geometry", json={"form": pf["form"], "values": pf["values"]})
    assert ok.status_code == 200 and ok.json()["mass_kg"] == pytest.approx(16.16, abs=0.1)
    bad = c.post("/api/analysis/drawing-to-analysis/lug-geometry",
                 json={"form": pf["form"], "values": dict(pf["values"], hole_d=300)})
    assert bad.status_code == 422 and "치수 모순" in bad.json()["detail"]


def test_run_params_writes_design_and_marks_edits(db_session, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    submitted = []
    monkeypatch.setattr(analysis, "make_work_dir", lambda emp, prog: (str(work), "20261112_150000"))
    monkeypatch.setattr(analysis, "submit_analysis_job", lambda *a, **k: submitted.append(a) or "job-params")
    monkeypatch.setattr(drawing_book, "extract_page_pdf", lambda page, dst: None)
    pf = lug_params.load_params("D-50")
    vals = dict(pf["values"], base_width=700)
    r = _client(db_session).post(f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/run-params",
                                 json={"employee_id": "OWNER01", "values": vals, "mesh_size": 12})
    assert r.status_code == 200, r.text
    design = json.loads((work / "lug_design.json").read_text(encoding="utf-8"))
    assert design["analysis"]["mesh_size"] == 12
    assert any("base_width: 사용자가 치수 수정 660.0 → 700" in x["note"] for x in design["review"])
    assert submitted and submitted[0][-1] == str(work / "lug_design.json")  # design_path 로 넘김


def test_run_params_other_employee_forbidden(db_session):
    pf = lug_params.load_params("D-50")
    r = _client(db_session, "OTHER99").post(f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/run-params",
                                            json={"employee_id": "OWNER01", "values": pf["values"]})
    assert r.status_code == 403


def test_params_route_returns_marks_for_fields(db_session):
    """치수 칸을 누르면 형상에서 강조할 판과 치수선 — 값이 있는 형상 칸마다 있어야 한다."""
    r = _client(db_session).get(f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/params")
    body = r.json()
    marks = body["marks"]
    assert marks["base_width"]["plates"] == ["main"]
    assert marks["base_width"]["lines"] == [[[-330.0, 0.0, 0.0], [330.0, 0.0, 0.0]]]
    assert set(marks["bracket_outer_h"]["plates"]) == {"br_xp_yp", "br_xp_yn", "br_xn_yp", "br_xn_yn"}
    for f in body["fields"]:
        if f["name"] in ("material", "swl_t", "daf"):
            continue
        assert f["name"] in marks, f["name"]


def _run(db_session, tmp_path, monkeypatch, extra):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(analysis, "make_work_dir", lambda emp, prog: (str(work), "20261112_150000"))
    monkeypatch.setattr(analysis, "submit_analysis_job", lambda *a, **k: "job-params")
    monkeypatch.setattr(drawing_book, "extract_page_pdf", lambda page, dst: None)
    pf = lug_params.load_params("D-50")
    r = _client(db_session).post(f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/run-params",
                                 json={"employee_id": "OWNER01", "values": pf["values"], **extra})
    design = json.loads((work / "lug_design.json").read_text(encoding="utf-8")) if r.status_code == 200 else None
    return r, design


def test_run_params_replaces_load_cases(db_session, tmp_path, monkeypatch):
    """하중 및 경계 단계: 케이스 목록 전체를 보낸다 — 각도 수정, 새 케이스, 빠진 케이스가 설계와 확인 항목에 남는다."""
    r, d = _run(db_session, tmp_path, monkeypatch, {"cases": [
        {"id": "LC1_vertical", "alpha_deg": 0, "beta_deg": 0},
        {"id": "LC2_inplane_45", "alpha_deg": 30, "beta_deg": 0},
        {"id": "LC_NEW1", "alpha_deg": 60, "beta_deg": 5},
    ]})
    assert r.status_code == 200, r.text
    ids = [c["id"] for c in d["load_cases"]]
    assert ids == ["LC1_vertical", "LC2_inplane_45", "LC3_user"]
    assert d["load_cases"][1]["alpha_deg"] == 30
    assert d["load_cases"][2]["swl_t"] == 50 and d["load_cases"][2]["beta_deg"] == 5
    note = next(x["note"] for x in d["review"] if x["note"].startswith("load_angles:"))
    assert "추가 LC3_user" in note and "뺌 LC3_inplane_90, LC4_outplane_10" in note and "α 45→30" in note


@pytest.mark.parametrize("cases, msg", [
    ([], "1~8"),
    ([{"id": "x", "alpha_deg": 0, "beta_deg": 90}], "±90"),
    ([{"id": "x", "alpha_deg": 200, "beta_deg": 0}], "범위"),   # 면내는 ±180 까지(T형 뒤집기 러그)
])
def test_run_params_rejects_bad_cases(db_session, tmp_path, monkeypatch, cases, msg):
    r, _ = _run(db_session, tmp_path, monkeypatch, {"cases": cases})
    assert r.status_code == 422 and msg in r.json()["detail"]


def test_run_params_without_cases_keeps_form_defaults(db_session, tmp_path, monkeypatch):
    r, d = _run(db_session, tmp_path, monkeypatch, {})
    assert r.status_code == 200
    assert [c["id"] for c in d["load_cases"]] == ["LC1_vertical", "LC2_inplane_45", "LC3_inplane_90", "LC4_outplane_10"]


def test_run_params_case_force_sets_case_swl(db_session, tmp_path, monkeypatch):
    """케이스별 하중 크기(kN): 엔진이 쓰는 swl_t 로 바꿔 넣고(P = swl_t × g × daf), 다른 케이스는 그대로."""
    r, d = _run(db_session, tmp_path, monkeypatch, {"cases": [
        {"id": "LC1_vertical", "alpha_deg": 0, "beta_deg": 0, "p_kn": 700},
        {"id": "LC2_inplane_45", "alpha_deg": 45, "beta_deg": 0},
        {"id": "LC_NEW1", "alpha_deg": 0, "beta_deg": 5, "p_kn": 300},
    ]})
    assert r.status_code == 200, r.text
    g = d["analysis"].get("g", 9.81)
    p = [c["swl_t"] * g * c["daf"] for c in d["load_cases"]]
    assert p[0] == pytest.approx(700) and p[2] == pytest.approx(300)
    assert d["load_cases"][1]["swl_t"] == 50
    note = next(x["note"] for x in d["review"] if x["note"].startswith("load_angles:"))
    assert "LC1_vertical" in note and "700 kN" in note and "LC3_user" in note and "300 kN" in note


def test_run_params_rejects_bad_force(db_session, tmp_path, monkeypatch):
    r, _ = _run(db_session, tmp_path, monkeypatch, {"cases": [{"id": "LC1_vertical", "alpha_deg": 0, "beta_deg": 0, "p_kn": 0}]})
    assert r.status_code == 422 and "p_kn" in r.json()["detail"]


@pytest.fixture(autouse=True)
def _engine_knows_design(monkeypatch):
    """run-params 는 작업 전에 exe 의 --design 지원을 묻는다(exe 기동 10초) — 시험에서는 지원한다고 둔다."""
    from app.services import drawing_to_analysis_service as svc
    monkeypatch.setattr(svc, "engine_supports_lugshell_design", lambda exe: True)


def test_run_params_untouched_values_from_browser_are_not_edits(db_session, tmp_path, monkeypatch):
    """화면은 파일의 270.0 을 270 으로 보낸다 — 손대지 않았으면 '사용자가 치수 수정' 이 하나도 없어야 한다."""
    pf = lug_params.load_params("D-50")
    as_browser = json.loads(json.dumps({k: (int(v) if isinstance(v, float) and v.is_integer() else v)
                                        for k, v in pf["values"].items()}))
    r, d = _run(db_session, tmp_path, monkeypatch, {"values": as_browser})
    assert r.status_code == 200, r.text
    assert not [x for x in d["review"] if "사용자가 치수 수정" in x["note"]]


def test_run_params_rejects_unknown_material(db_session, tmp_path, monkeypatch):
    pf = lug_params.load_params("D-50")
    r, _ = _run(db_session, tmp_path, monkeypatch, {"values": dict(pf["values"], material="XYZ999")})
    assert r.status_code == 422 and "모르는 재질" in r.json()["detail"]


def test_run_params_409_when_engine_lacks_design(db_session, tmp_path, monkeypatch):
    from app.services import drawing_to_analysis_service as svc
    monkeypatch.setattr(svc, "engine_supports_lugshell_design", lambda exe: False)
    r, _ = _run(db_session, tmp_path, monkeypatch, {})
    assert r.status_code == 409


def test_hand_params_items_build_and_match_drawing_mass():
    """사람이 적은 치수(T형 등, source = hand): 색인에 붙어 있고, 형상이 만들어지며 자중이 도면과 3% 안.
    도면 자중 표기 자체가 어긋난 장(형상은 PDF 벡터와 맞음)은 drawing_mass_note 에 이유를 적고 10% 까지 허용한다(A-20, A-40).
    그보다 큰 장은 치수 파일에 drawing_mass_tol 을 함께 적는다(D-8: 도면 자중이 재료표보다 얇은 16t 값, 2026-12-02)."""
    items = [i for i in drawing_book.load_index()["items"] if i.get("params") and not i.get("convertible")]
    codes = sorted(i["aliases"][0] for i in items)
    assert {"T-5", "T-10", "T-15", "T-20", "T-30", "T-40", "T-50", "A-15", "A-20", "A-30", "A-40", "A-50",
            "B-5", "B-10", "B-15", "B-20", "B-25", "D-2", "D-5", "D-8", "D-16",
            "D-25-25R", "D-35-55R", "D-50-55R", "D-75-55R", "TD-30", "TD-40", "TD-50", "E-5"} <= set(codes)
    for code in codes:
        pf = lug_params.load_params(code)
        assert pf["source"] == "hand", code
        design, info = lug_params.build(pf["form"], pf["values"], code, pf.get("review"))
        rel = pf.get("drawing_mass_tol") or (0.10 if pf.get("drawing_mass_note") else 0.03)
        assert rel <= 0.03 or pf.get("drawing_mass_note"), code  # 허용치를 넓히면 이유도 적는다
        assert info["mass_kg"] == pytest.approx(pf["drawing_mass_kg"], rel=rel), code
        assert info["marks"], code


def test_curved_d_lugs_reuse_base_dimensions():
    """곡가공 러그 D-R 은 '곡가공 외 치수 동일' 이라 기본 D형 치수를 그대로 쓰고 평판 바닥으로 근사한다(사용자 결정 2026-12-02).
    기본 D형 치수 파일을 고치면 D-R 도 같이 고치게 값이 같은지 본다."""
    for code, base in (("D-25-25R", "D-25"), ("D-35-55R", "D-35"), ("D-50-55R", "D-50"), ("D-75-55R", "D-75")):
        pf, bf = lug_params.load_params(code), lug_params.load_params(base)
        assert pf and bf, code
        assert pf["form"] == bf["form"] == "d_type_lug", code
        assert pf["values"] == bf["values"], code
        assert any("평판 바닥으로 근사" in (r.get("note") or "") for r in pf["review"]), code


def test_td_type_load_hole_switch():
    """TD형은 구멍이 둘(머리, 왼쪽). 엔진은 핀 하나라 '하중 거는 구멍' 칸으로 고르고 다른 구멍은 빈 구멍으로 남는다(2026-12-02)."""
    pf = lug_params.load_params("TD-40")
    assert pf
    head, _ = lug_params.build(pf["form"], pf["values"], "TD-40")
    left, _ = lug_params.build(pf["form"], dict(pf["values"], load_hole=2), "TD-40")
    assert head["pin"]["center"] == [580.0, 0, 175.0] and "dbl_pos" in head["pin"]["plates"]
    assert left["pin"]["center"] == [334.0, 0, 135.0] and left["pin"]["plates"] == ["main"]
    main_l = next(p for p in left["plates"] if p["id"] == "main")
    assert main_l["holes"][0]["circle"] == [580.0, 175.0]  # 머리 구멍은 빈 구멍
    assert [c["alpha_deg"] for c in left["load_cases"]] == [0, -45, -90, 0]
    for bad in (3, 1.5):
        with pytest.raises(ValueError):
            lug_params.build(pf["form"], dict(pf["values"], load_hole=bad), "TD-40")


def test_e_type_square_plate():
    """E형(E-5)은 네모 판 한 장, 네 모서리 R. 구멍이 둥근 모서리 밖으로 나가면 이유를 낸다(2026-12-03)."""
    pf = lug_params.load_params("E-5")
    assert pf and pf["form"] == "e_type_lug"
    design, _ = lug_params.build(pf["form"], pf["values"], "E-5")
    main = design["plates"][0]
    assert sum(1 for s in main["outline"]["segments"] if "arc" in s) == 4
    assert design["pin"]["center"] == [80.0, 0, 80.0]
    assert [b["plate"] for b in design["boundary"]] == ["main"]
    for bad in ({"pin_height": 20}, {"corner_R": 80}, {"pin_d": 50}):
        with pytest.raises(ValueError):
            lug_params.build(pf["form"], dict(pf["values"], **bad), "E-5")


def test_a_type_rejects_bracket_gaps():
    """A형도 D형 소형과 같은 브래킷 검사(두께 0 이하, 따낸 원호가 경사 변을 뚫음)를 하고, 핀 지름은 모든 형식에서 0 < 핀 < 구멍(2026-12-03)."""
    pf = lug_params.load_params("A-30")
    assert pf
    v = pf["values"]
    for bad in ({"bracket_t": 0}, {"scallop_R": 189, "scallop_foot": 0, "bracket_top": 0, "bracket_foot": 0},
                {"pin_d": v["hole_d"]}, {"pin_d": 0}):
        with pytest.raises(ValueError):
            lug_params.build(pf["form"], dict(v, **bad), "A-30")


def test_t_type_downward_case_allowed(db_session, tmp_path, monkeypatch):
    """T형은 하중이 아래(α 180)까지 돈다 — 기본 케이스 그대로 해석 요청이 통과한다."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(analysis, "make_work_dir", lambda emp, prog: (str(work), "20261112_160000"))
    monkeypatch.setattr(analysis, "submit_analysis_job", lambda *a, **k: "job-t")
    monkeypatch.setattr(drawing_book, "extract_page_pdf", lambda page, dst: None)
    pf = lug_params.load_params("T-30")
    r = _client(db_session).post(f"/api/analysis/drawing-to-analysis/book/{_page('T-30')}/run-params",
                                 json={"employee_id": "OWNER01", "values": pf["values"], "cases": [
                                     {"id": "LC1_vertical", "alpha_deg": 0, "beta_deg": 0},
                                     {"id": "LC_NEW1", "alpha_deg": 135, "beta_deg": 0}]})
    assert r.status_code == 200, r.text
    d = json.loads((work / "lug_design.json").read_text(encoding="utf-8"))
    assert [c["alpha_deg"] for c in d["load_cases"]] == [0, 135]


def test_b_type_fixes_wall_and_deck():
    """B형(2026-12-02): 본판 바닥(region v ≤ 0) + 벽 쪽 세로 변(region_u u ≤ 0) 고정. B-20 은 끝판이 하나 더 있고 바닥 고정."""
    pf = lug_params.load_params("B-20")
    design, info = lug_params.build(pf["form"], pf["values"], "B-20", pf.get("review"))
    where = {(b["plate"], b["where"]) for b in design["boundary"]}
    assert where == {("main", "region"), ("main", "region_u"), ("end", "region")}
    assert next(b for b in design["boundary"] if b["where"] == "region_u")["u_max"] == 0
    assert [p["id"] for p in design["plates"]] == ["main", "end"]
    pf5 = lug_params.load_params("B-5")
    d5, _ = lug_params.build(pf5["form"], pf5["values"], "B-5", pf5.get("review"))
    assert [p["id"] for p in d5["plates"]] == ["main"]  # B-5~B-15 는 판 한 장
    # B-5A(핀 구멍 Ø61, 핀 57): 확인 항목의 안내대로 고치면 형상이 만들어져야 한다(따낸 자리 둥근 모서리까지 여유 40.7 > 30.5)
    d5a, _ = lug_params.build(pf5["form"], dict(pf5["values"], hole_d=61, pin_d=57), "B-5A", pf5.get("review"))
    assert d5a["pin"]["hole_d"] == 61


@pytest.mark.parametrize("supported,status", [(False, 409), (True, 200)])
def test_run_params_b_type_needs_wall_fix_engine(db_session, tmp_path, monkeypatch, supported, status):
    """옛 엔진(벽 고정 region_u 모름)이면 B형 해석 요청을 바로 409 로 돌려준다 — 145 에서 백엔드가 exe 보다 먼저 반영될 때."""
    from app.services import drawing_to_analysis_service as svc
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(analysis, "make_work_dir", lambda emp, prog: (str(work), "20261202_100000"))
    monkeypatch.setattr(analysis, "submit_analysis_job", lambda *a, **k: "job-b")
    monkeypatch.setattr(drawing_book, "extract_page_pdf", lambda page, dst: None)
    monkeypatch.setattr(svc, "engine_supports_lugshell_design", lambda exe: True)
    monkeypatch.setattr(svc, "engine_supports_wall_fix", lambda exe: supported)
    pf = lug_params.load_params("B-15")
    r = _client(db_session).post(f"/api/analysis/drawing-to-analysis/book/{_page('B-15')}/run-params",
                                 json={"employee_id": "OWNER01", "values": pf["values"], "mesh_size": 10})
    assert r.status_code == status, r.text
    if status == 409:
        assert "B형" in r.json()["detail"]


def test_wall_fix_detection_reads_help_marker(monkeypatch, tmp_path):
    """엔진 지원 판별은 'lugshell --help' 한 번을 읽어 --design 과 region_u 두 표식을 본다."""
    from app.services import drawing_to_analysis_service as svc
    exe = tmp_path / "fake.exe"
    exe.write_bytes(b"x")
    calls = []

    class R:
        stdout = "--design DESIGN  고친 설계 JSON ... 고정 경계 region_u(벽 쪽 세로 변) 지원".encode("utf-8")
        stderr = b""

    monkeypatch.setattr(svc.subprocess, "run", lambda *a, **k: calls.append(a) or R())
    svc._lugshell_help_cache.clear()
    assert svc.engine_supports_lugshell_design(str(exe)) and svc.engine_supports_wall_fix(str(exe))
    assert len(calls) == 1  # 같은 exe 는 한 번만 묻는다
    assert svc.design_needs_new_engine({"boundary": [{"where": "region_u"}]})
    # 판 한 장 + 바닥 고정만(끼울 선 없음) → 새 엔진 필요 / lap 선이 있거나 판이 여럿이면 옛 엔진도 된다
    box = {"start": [0, -20], "segments": [{"line": [100, -20]}, {"line": [100, 80]}, {"line": [0, 80]}, {"line": [0, -20]}]}
    one = {"plates": [{"id": "main", "outline": box}], "boundary": [{"where": "region", "plate": "main", "v_max": -20}]}
    lap = {"plates": [{"id": "main", "outline": box}], "boundary": [{"where": "region", "plate": "main", "v_max": 0}]}
    two = {"plates": [{"id": "main", "outline": box}, {"id": "br", "outline": box}], "boundary": one["boundary"]}
    assert svc.design_needs_new_engine(one)
    assert not svc.design_needs_new_engine(lap)
    assert not svc.design_needs_new_engine(two)
    for code in ("D-2", "D-5", "D-8", "B-5"):
        pf = lug_params.load_params(code)
        assert svc.design_needs_new_engine(lug_params.build(pf["form"], pf["values"], code)[0]), code
    pf = lug_params.load_params("D-16")
    assert not svc.design_needs_new_engine(lug_params.build(pf["form"], pf["values"], "D-16")[0])  # 브래킷이 있어 옛 엔진도 됨


# ---- 판정 안전율 (2026-12-04 사용자 결정: Mild Steel fy / 안전율, 사용자가 바꾸면 허용응력이 바뀜) ----

def test_lug_criteria_from_safety_factor():
    from app.services.drawing_to_analysis_service import criteria_safety_factor, lug_criteria
    c = lug_criteria(1.67)
    assert c["tension"] == pytest.approx(1 / 1.67, rel=1e-5) and c["von_mises"] == c["tension"]
    assert c["shear"] == pytest.approx(c["tension"] / 3 ** 0.5, rel=1e-5) and c["weld"] == c["shear"]
    assert c["bearing"] == pytest.approx(1.5 / 1.67, rel=1e-5)  # 0.9 fy — AISC ASD 와 같은 값
    assert set(c) == {"name", "tension", "von_mises", "shear", "weld", "bearing"}  # 엔진 스키마가 받는 칸만
    assert criteria_safety_factor(c) == pytest.approx(1.67)
    assert criteria_safety_factor({"name": "임시 기본값 (D4 미정)", "tension": 0.6}) is None
    with pytest.raises(ValueError, match="안전율"):
        lug_criteria(0.9)


def test_run_params_puts_safety_factor_criteria(db_session, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(analysis, "make_work_dir", lambda emp, prog: (str(work), "20261204_110000"))
    monkeypatch.setattr(analysis, "submit_analysis_job", lambda *a, **k: "job-sf")
    monkeypatch.setattr(drawing_book, "extract_page_pdf", lambda page, dst: None)
    pf = lug_params.load_params("D-50")
    url = f"/api/analysis/drawing-to-analysis/book/{_page('D-50')}/run-params"
    c = _client(db_session)
    r = c.post(url, json={"employee_id": "OWNER01", "values": pf["values"]})
    assert r.status_code == 200, r.text
    design = json.loads((work / "lug_design.json").read_text(encoding="utf-8"))
    assert design["criteria"]["name"] == "허용응력 fy/안전율 1.67"   # 안 보내면 기본값
    r = c.post(url, json={"employee_id": "OWNER01", "values": pf["values"], "safety_factor": 2})
    assert r.status_code == 200, r.text
    design = json.loads((work / "lug_design.json").read_text(encoding="utf-8"))
    assert design["criteria"]["von_mises"] == pytest.approx(0.5)
    assert c.post(url, json={"employee_id": "OWNER01", "values": pf["values"], "safety_factor": 0.5}).status_code == 422


def test_summary_gives_fe_allowable_only_for_safety_factor_criteria(tmp_path):
    from app.services.drawing_to_analysis_service import lug_criteria, lugshell_summary
    pf = lug_params.load_params("D-50")
    design, _ = lug_params.build(pf["form"], pf["values"], "D-50")
    p = tmp_path / "lug_design.json"
    p.write_text(json.dumps(design), encoding="utf-8")
    assert "criteria" not in lugshell_summary(str(p), None)          # 엔진 임시 기준 → 화면은 '임시 기준'
    p.write_text(json.dumps(dict(design, criteria=lug_criteria(1.5))), encoding="utf-8")
    s = lugshell_summary(str(p), None)["criteria"]
    assert s["safety_factor"] == pytest.approx(1.5) and s["fy"] == 235
    assert s["allow_vm"] == pytest.approx(156.7, abs=0.1)


def test_redo_criteria_change_is_recorded_in_review():
    """다시 만들기에서 판정 기준이 바뀌면(임시 → 안전율, 안전율 변경) review 와 고친 기록에 남는다 — 같으면 남기지 않는다."""
    from app.services.drawing_to_analysis_service import lug_criteria, set_lug_criteria
    d = {"criteria": {"name": "임시 기본값 (D4 미정)", "tension": 0.6}, "review": []}
    ch = set_lug_criteria(d, None)                       # 엔진 임시 기준 → 기본 안전율
    assert ch == {"item": "criteria", "old": "임시 기본값 (D4 미정)", "new": "허용응력 fy/안전율 1.67"}
    assert d["review"][-1]["path"] == "/criteria" and d["review"][-1]["status"] == "user_fixed"
    assert set_lug_criteria(d, None) is None             # 직전 안전율 유지 → 기록 없음
    assert set_lug_criteria(d, 1.67) is None
    ch = set_lug_criteria(d, 2)
    assert ch["new"] == "허용응력 fy/안전율 2" and len(d["review"]) == 1   # 같은 줄을 고쳐 쓴다
    assert d["criteria"] == lug_criteria(2)
