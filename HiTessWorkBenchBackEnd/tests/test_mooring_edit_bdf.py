"""편집 intent → 편집 반영 solvable BDF 검증.

duplicateElement(보강) / duplicateElement+newPropertyId / changeElementProperty(참조 단면 복사)
가 _build_solvable_edited_bdf 의 deck 에 EID·PID 로 정확히 반영되는지, EID 충돌이 없는지 확인.
현재 _build_solvable_edited_bdf / apply_edit_json 편집 경로는 별도 커버리지가 없어 순증 테스트.
"""
import re
from pathlib import Path

import pytest
from app.services import mooring_row_edit as mrs

# analysis import 가 WorkBenchSubModule/Nastran_bridge 를 sys.path 에 추가 → 그 뒤 nastran_bridge import.
from app.routers import analysis as _an

try:
    import nastran_bridge as _nb
    _NB = True
except Exception:  # pragma: no cover - nastran_bridge 미가용 환경
    _NB = False

pytestmark = pytest.mark.skipif(not _NB, reason="nastran_bridge 모듈 미가용")


def _card(*fields):
    """8-col 고정 small-field 카드 한 줄 생성(각 필드 좌측정렬 8칸)."""
    return "".join(str(f).ljust(8)[:8] for f in fields)


def _write_minimal_bdf(path: Path) -> None:
    """SOL101 solvable deck: GRID 2개, PBEAML 10·20, 같은 노드쌍 CBEAM 2개(PID10), FORCE/SPC."""
    lines = [
        "SOL 101",
        "CEND",
        "SPC = 1",
        "LOAD = 1",
        "SUBCASE 1",
        "  LABEL = unit",
        "BEGIN BULK",
        _card("MAT1", 100, 210000.0, "", 0.3),
        _card("PBEAML", 10, 100, "", "BAR", 50.0, 30.0),
        _card("PBEAML", 20, 100, "", "BAR", 80.0, 40.0),
        _card("GRID", 1, "", 0.0, 0.0, 0.0),
        _card("GRID", 2, "", 1000.0, 0.0, 0.0),
        _card("CBEAM", 1, 10, 1, 2, 0.0, 0.0, 1.0),
        _card("CBEAM", 2, 10, 1, 2, 0.0, 0.0, 1.0),
        _card("FORCE", 1, 2, 0, 1000.0, 1.0, 0.0, 0.0),
        _card("SPC", 1, 1, 123456, 0.0),
        "ENDDATA",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fields(ln):
    return re.split(r"[,\s]+", ln.strip())


def _pid(ln):
    return ln[16:24].strip()


def _eid(ln):
    return ln[8:16].strip()


def test_fixed_real_normalizes_rotation_roundoff_to_zero():
    """모델 회전에서 생긴 1e-16급 잔차는 CBEAM orientation에 지수 표기로 남기지 않는다."""
    assert _nb.fixed_real(-7.03e-17) == "     0.0"
    line = _nb.bdf_line_fixed(
        "CBEAM", 2513, 7, 1699, 1700, -0.81862, -7.03e-17, 0.57434, "BGG",
    )
    assert line == "CBEAM       2513       7    1699    1700-0.81862     0.0 0.57434     BGG"


def test_change_property_and_duplicate_with_new_pid(tmp_path):
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)

    base = _nb.convert_bdf(bdf_path)
    elems = [e for e in base["elements"] if e.get("type") == "CBEAM"]
    assert len(elems) == 2, f"CBEAM 2개 기대, got {len(elems)}"
    e1 = elems[0]
    assert e1["propertyId"] == 10

    intents = [
        {"kind": "changeElementProperty", "params": {"elementId": e1["id"], "newPropertyId": 20}},
        {"kind": "duplicateElement", "params": {"sourceElementId": e1["id"], "newPropertyId": 20}},
    ]
    edited, summary = _nb.apply_edit_json(base, {"schemaVersion": "1.0", "intents": intents})
    assert summary["applied"] == 2
    assert e1["id"] in summary.get("changedProperties", [])
    clone_id = summary["addedElements"][0]
    assert clone_id != e1["id"]

    orig = bdf_path.read_text(encoding="utf-8")
    deck = _an._build_solvable_edited_bdf(orig, edited)
    lines = deck.splitlines()

    surv = [ln for ln in lines if ln[:8].strip().upper() == "CBEAM" and _eid(ln) == str(e1["id"])]
    clone = [ln for ln in lines if ln[:8].strip().upper() == "CBEAM" and _eid(ln) == str(clone_id)]
    assert len(surv) == 1 and _pid(surv[0]) == "20", f"생존 PID 패치 실패: {surv}"
    assert len(clone) == 1 and _pid(clone[0]) == "20", f"clone PID 패치 실패: {clone}"

    # EID 유일성(중복 없음)
    eids = [_eid(ln) for ln in lines if ln[:8].strip().upper() == "CBEAM"]
    assert len(eids) == len(set(eids)), f"중복 EID: {eids}"

    # solvable 필수 요소 보존
    assert any(l.strip().upper().startswith("SUBCASE") for l in lines)
    assert any(l[:8].strip().upper() in ("FORCE", "SPC") for l in lines)
    assert lines[-1].strip().upper() == "ENDDATA"


def test_invalid_new_pid_is_skipped(tmp_path):
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    e1 = next(e for e in base["elements"] if e.get("type") == "CBEAM")

    edited, summary = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "changeElementProperty",
                            "params": {"elementId": e1["id"], "newPropertyId": 99999999}}]},
    )
    assert summary["applied"] == 0
    assert summary["skipped"] >= 1
    # 미존재 PID → 변경되지 않아야 함
    assert next(e for e in edited["elements"] if e["id"] == e1["id"])["propertyId"] == 10


def test_duplicate_no_pid_keeps_source_and_unique_eid(tmp_path):
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    e1 = next(e for e in base["elements"] if e.get("type") == "CBEAM")

    edited, summary = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "duplicateElement", "params": {"sourceElementId": e1["id"]}}]},
    )
    clone_id = summary["addedElements"][0]
    clone = next(e for e in edited["elements"] if e["id"] == clone_id)
    assert clone["propertyId"] == 10           # newPropertyId 없으면 source PID 유지
    assert clone["reinforceOf"] == e1["id"]
    assert clone_id != e1["id"]


def test_connect_clears_dependent_spc(tmp_path):
    """노드 연결(addRigid + clearSpcNodes) 시 종속 노드의 SPC 가 spcs/deck 양쪽에서 제거된다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    # 최소 deck 의 SPC 는 노드 1 에 걸림 → 노드 1 을 종속으로 연결하며 SPC 삭제
    assert any(_nb.as_int(s.get("nodeId")) == 1 for s in base.get("spcs", []))

    edited, summary = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "addRigid",
                            "params": {"independentNode": 2, "dependentNodes": [1],
                                       "cm": "123456", "clearSpcNodes": [1]}}]},
    )
    assert summary["applied"] == 1
    assert 1 in (edited.get("clearedSpcNodes") or [])
    assert all(_nb.as_int(s.get("nodeId")) != 1 for s in edited.get("spcs", []))  # JSON 제거

    orig = bdf_path.read_text(encoding="utf-8")
    deck = _an._build_solvable_edited_bdf(orig, edited)
    lines = deck.splitlines()
    # deck: 노드 1 의 SPC 카드(G1=cols16:24) 제거 + RBE2 생성
    spc_node1 = [ln for ln in lines if ln[:8].strip().upper() == "SPC" and ln[16:24].strip() == "1"]
    assert not spc_node1, f"종속노드 SPC 미삭제: {spc_node1}"
    # RBE2 는 재생성 시 자유필드(콤마) 형식 — 카드명만 확인
    assert any(ln.strip().upper().startswith("RBE2") for ln in lines), "RBE2 미생성"


def test_connect_clears_both_node_spcs(tmp_path):
    """노드 연결 시 clearSpcNodes 의 두 노드(독립+종속) SPC 가 모두 제거된다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    lines = [
        "SOL 101", "CEND", "SPC = 1", "LOAD = 1", "SUBCASE 1", "  LABEL = unit", "BEGIN BULK",
        _card("MAT1", 100, 210000.0, "", 0.3),
        _card("PBEAML", 10, 100, "", "BAR", 50.0, 30.0),
        _card("GRID", 1, "", 0.0, 0.0, 0.0),
        _card("GRID", 2, "", 1000.0, 0.0, 0.0),
        _card("CBEAM", 1, 10, 1, 2, 0.0, 0.0, 1.0),
        _card("FORCE", 1, 2, 0, 1000.0, 1.0, 0.0, 0.0),
        _card("SPC", 1, 1, 123456, 0.0),
        _card("SPC", 1, 2, 123456, 0.0),
        "ENDDATA",
    ]
    bdf_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = _nb.convert_bdf(bdf_path)
    assert {1, 2} <= {_nb.as_int(s.get("nodeId")) for s in base.get("spcs", [])}

    edited, summary = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "addRigid",
                            "params": {"independentNode": 1, "dependentNodes": [2],
                                       "cm": "123456", "clearSpcNodes": [1, 2]}}]},
    )
    assert summary["applied"] == 1
    assert set(edited.get("clearedSpcNodes") or []) >= {1, 2}
    assert not edited.get("spcs"), f"두 노드 SPC 모두 제거 기대, 남음: {edited.get('spcs')}"

    deck = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited)
    spc_cards = [ln for ln in deck.splitlines() if ln[:8].strip().upper() == "SPC"]
    assert not spc_cards, f"deck SPC 카드 잔존: {spc_cards}"


def test_connect_centroid_creates_node_and_rbe2(tmp_path):
    """3개+ 노드 연결: 종속노드 중심에 새 GRID 생성→독립, N개 종속 RBE2 + 종속 SPC 삭제 + deck 신규 GRID 출력."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    lines = [
        "SOL 101", "CEND", "SPC = 1", "LOAD = 1", "SUBCASE 1", "  LABEL = unit", "BEGIN BULK",
        _card("MAT1", 100, 210000.0, "", 0.3),
        _card("PBEAML", 10, 100, "", "BAR", 50.0, 30.0),
        _card("GRID", 1, "", 0.0, 0.0, 0.0),
        _card("GRID", 2, "", 100.0, 0.0, 0.0),
        _card("GRID", 3, "", 100.0, 100.0, 0.0),
        _card("GRID", 4, "", 0.0, 100.0, 0.0),
        _card("CBEAM", 1, 10, 1, 2, 0.0, 0.0, 1.0),
        _card("SPC", 1, 1, 123456, 0.0),
        _card("SPC", 1, 3, 123456, 0.0),
        "ENDDATA",
    ]
    bdf_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = _nb.convert_bdf(bdf_path)
    n_before = len(base["nodes"])

    edited, summary = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "addRigid",
                            "params": {"createIndependentAtCentroid": True,
                                       "dependentNodes": [1, 2, 3, 4],
                                       "cm": "123456", "clearSpcNodes": [1, 2, 3, 4]}}]},
    )
    assert summary["applied"] == 1
    assert len(edited["nodes"]) == n_before + 1          # 새 노드 1개
    new_node = max(edited["nodes"], key=lambda n: _nb.as_int(n["id"]))
    new_id = _nb.as_int(new_node["id"])
    assert abs(float(new_node["x"]) - 50.0) < 1e-6       # 중심 = (50,50,0)
    assert abs(float(new_node["y"]) - 50.0) < 1e-6
    rig = edited["rigids"][-1]
    assert _nb.as_int(rig["independentNode"]) == new_id
    assert {_nb.as_int(d) for d in rig["dependentNodes"]} == {1, 2, 3, 4}
    assert not edited.get("spcs")                         # 종속 4개 SPC 모두 제거(1,3 에 있던 것)

    deck = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited)
    out = deck.splitlines()
    new_grid = [ln for ln in out if ln.strip().upper().startswith("GRID") and str(new_id) in _fields(ln)]
    assert new_grid, f"신규 중심 GRID {new_id} 미출력"
    assert any(ln.strip().upper().startswith("RBE2") for ln in out), "RBE2 미생성"
    assert not [ln for ln in out if ln[:8].strip().upper() == "SPC"], "SPC 카드 잔존"


def test_connect_keeps_one_rbe_per_node(tmp_path):
    """이미 다른 RBE 의 종속노드인 노드를 또 종속으로 묶어도 결과에서 한 노드는 RBE2 하나에만 속한다.

    엔진 정책 변경(nastran_bridge dedupe_rigids_one_per_node, 2026-10): 예전에는 SystemExit 로 멈췄고,
    지금은 뒤쪽 RBE 에서 겹친 종속을 떼어 낸다(m-set 중복 FATAL 방지는 같다)."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    edited, _ = _nb.apply_edit_json(
        base, {"schemaVersion": "1.0",
               "intents": [{"kind": "addRigid", "params": {"independentNode": 2, "dependentNodes": [1]}}]},
    )
    again, _ = _nb.apply_edit_json(
        edited, {"schemaVersion": "1.0",
                 "intents": [{"kind": "addRigid", "params": {"independentNode": 2, "dependentNodes": [1]}}]},
    )
    owners = [r for r in again["rigids"] if 1 in (r.get("dependentNodes") or []) or r.get("independentNode") == 1]
    assert len(owners) == 1


# ── 부재 나누기 · 새 부재 (2026-11-12, 현업 요청 5번) ──────────────────────────────
def _beam(lines, eid):
    found = [ln for ln in lines if ln[:8].strip().upper() == "CBEAM" and _eid(ln) == str(eid)]
    assert len(found) == 1, f"CBEAM {eid}: {found}"
    return found[0]


def test_split_and_add_reach_solvable_deck(tmp_path):
    """나눈 원래 부재는 끝 노드(GB)가 새 노드로 바뀌고, 조각과 새 부재가 deck 에 실제로 나온다(예전엔 새 요소를 건너뜀)."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    e1 = [e for e in base["elements"] if e.get("type") == "CBEAM"][0]
    base["nodes"].append({"id": 3, "x": 500.0, "y": 0.0, "z": 400.0})   # 새 부재가 닿을 노드(원래 deck 에 없음)
    intents = [
        {"kind": "splitElement", "params": {"elementId": e1["id"], "newNodeId": 50, "newElementId": 60, "ratio": 0.5}},
        {"kind": "addElement", "params": {"elementId": 61, "startNode": 50, "endNode": 3, "refElementId": e1["id"]}},
    ]
    edited, _ = _nb.apply_edit_json(base, {"schemaVersion": "1.0", "intents": intents})
    lines = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited).splitlines()

    orig = _beam(lines, e1["id"])
    assert orig[24:32].strip() == "1" and orig[32:40].strip() == "50"          # GA 1, GB = 새 노드
    piece = _beam(lines, 60)
    assert piece[24:32].strip() == "50" and piece[32:40].strip() == "2" and _pid(piece) == "10"
    added = _beam(lines, 61)
    assert added[24:32].strip() == "50" and added[32:40].strip() == "3"
    # 새 부재(500,0,0)→(500,0,400) 는 수직이라 참조 방향 (0,0,1) 을 쓸 수 없다 → (1,0,0)
    assert [float(added[40 + 8 * k:48 + 8 * k]) for k in range(3)] == [1.0, 0.0, 0.0]
    assert any(ln.startswith("GRID") and ln[8:16].strip() == "50" for ln in lines)


def test_new_element_without_source_stops_instead_of_dropping(tmp_path):
    """출처를 모르는 새 요소를 조용히 빼면 화면의 부재가 해석에서 빠진다 — 멈춰야 한다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    base["elements"].append({"id": 77, "type": "CBEAM", "startNode": 1, "endNode": 2, "propertyId": 10})
    # ValueError — SystemExit 는 서버 미들웨어를 지나 이유 없는 500 이 된다(커밋 전 리뷰)
    with pytest.raises(ValueError, match="출처"):
        _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), base)


def test_new_member_grades_follow_source_or_choice(tmp_path):
    import json
    from app.services.mooring_row_edit import new_member_grade_overrides
    (tmp_path / "MEMBER_MATERIAL.json").write_text(json.dumps({"elements": {
        "1": {"grade": "AH", "plateGrade": "A"}}}), encoding="utf-8")
    edited = {"elements": [
        {"id": 1}, {"id": 60, "splitOf": 1}, {"id": 70, "splitOf": 60},     # 나눈 조각을 또 나눔
        {"id": 61, "addedFrom": 1}, {"id": 62, "addedFrom": 1},
    ]}
    intents = [{"kind": "addElement", "params": {"elementId": 62, "grades": ["DH", "DH"]}}]
    got = new_member_grade_overrides(edited, {1}, intents, str(tmp_path))
    assert got == {"60": ["AH", "A"], "70": ["AH", "A"], "61": ["AH", "A"], "62": ["DH", "DH"]}


def test_reinforce_clones_are_left_to_engine(tmp_path):
    """참조 복사 클론은 grades.json 에 넣지 않는다 — 엔진이 원본의 '지금' 등급(행 편집 뒤)을 물려준다.
    편집 전 등급을 박으면 행 등급을 A 로 바꿔도 클론만 AH 로 판정됐다(커밋 전 리뷰 '막아야 함')."""
    import json
    from app.services.mooring_row_edit import new_member_grade_overrides
    (tmp_path / "MEMBER_MATERIAL.json").write_text(json.dumps({"elements": {
        "1": {"grade": "AH", "plateGrade": "A"}}}), encoding="utf-8")
    edited = {"elements": [
        {"id": 1}, {"id": 80, "reinforceOf": 1, "propertyId": 99},
        {"id": 62, "addedFrom": 1}, {"id": 81, "reinforceOf": 62, "addedFrom": 1},   # 새 부재를 다시 복사
    ]}
    intents = [{"kind": "addElement", "params": {"elementId": 62, "grades": ["EH", "EH"]}}]
    got = new_member_grade_overrides(edited, {1}, intents, str(tmp_path))
    assert got == {"62": ["EH", "EH"]}


def test_old_bridge_refuses_split_instead_of_dropping(monkeypatch, tmp_path):
    """옛 bridge 는 splitElement 를 건너뛰고 '성공' 한다 — 해석 전에 멈춰야 한다(커밋 전 리뷰 '막아야 함')."""
    monkeypatch.delattr(_nb, "split_element_from_params")
    with pytest.raises(ValueError, match="bridge 교체 필요"):
        _an._apply_mooring_edits({"elements": [], "nodes": []},
                                 [{"kind": "splitElement", "params": {"elementId": 1}}], str(tmp_path))


def test_new_member_survives_deleted_intermediate_piece(tmp_path):
    """조각을 참조로 새 부재를 넣은 뒤 그 조각이 지워져도(그룹 삭제) 원래 부재 번호로 BDF 블록을 찾는다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    e1 = [e for e in base["elements"] if e.get("type") == "CBEAM"][0]
    base["nodes"].append({"id": 3, "x": 500.0, "y": 300.0, "z": 0.0})
    intents = [
        {"kind": "splitElement", "params": {"elementId": e1["id"], "newNodeId": 50, "newElementId": 60, "ratio": 0.5}},
        {"kind": "addElement", "params": {"elementId": 61, "startNode": 50, "endNode": 3, "refElementId": 60}},
    ]
    edited, _ = _nb.apply_edit_json(base, {"schemaVersion": "1.0", "intents": intents})
    assert next(e for e in edited["elements"] if e["id"] == 61)["originElementId"] == e1["id"]
    edited["elements"] = [e for e in edited["elements"] if e["id"] != 60]      # 중간 조각이 사라진 경우
    lines = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited).splitlines()
    added = _beam(lines, 61)
    assert added[24:32].strip() == "50" and added[32:40].strip() == "3"


def test_delete_element_reaches_solvable_deck(tmp_path):
    """부재 삭제(2026-12-09): 지운 요소와 고아 노드는 해석 deck 에서 빠지고 남은 하중과 구속은 그대로다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    edited, _ = _nb.apply_edit_json(base, {"schemaVersion": "1.0", "intents": [
        {"id": "d", "kind": "deleteElement", "params": {"elementIds": [2]}}]})
    deck = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited)
    beams = [ln for ln in deck.splitlines() if ln.startswith("CBEAM")]
    assert [_eid(ln) for ln in beams] == ["1"]
    assert any(ln.startswith("FORCE") for ln in deck.splitlines())


def test_deck_stops_when_edit_removes_loaded_node(tmp_path):
    """하중 노드가 편집으로 없어지면 하중을 조용히 빼지 않고 멈춘다(그룹 삭제에도 해당)."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    edited = dict(base, nodes=[n for n in base["nodes"] if n["id"] != 2],
                  elements=[e for e in base["elements"] if 2 not in (e.get("startNode"), e.get("endNode"))])
    with pytest.raises(_an.EditRemovesLoadError, match="N2"):
        _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited)


def test_new_section_member_reaches_deck_as_new_pbeaml(tmp_path, monkeypatch):
    """새 단면 부재(2026-12-09): _apply_mooring_edits 가 새 PBEAML 을 만들고 해석 deck 에 그 카드와 CBEAM 이 나간다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    lines = [
        "SOL 101", "CEND", "SPC = 1", "LOAD = 1", "SUBCASE 1", "  LABEL = unit", "BEGIN BULK",
        _card("MAT1", 100, 210000.0, "", 0.3),
        _card("PBEAML", 10, 100, "", "I"), _card("", 263.0, 90.0, 850.0, 8.0, 13.0, 13.0),
        _card("GRID", 1, "", 0.0, 0.0, 0.0), _card("GRID", 2, "", 1000.0, 0.0, 0.0), _card("GRID", 3, "", 1000.0, 1000.0, 0.0),
        _card("CBEAM", 1, 10, 1, 2, 0.0, 0.0, 1.0),
        _card("FORCE", 1, 2, 0, 1000.0, 1.0, 0.0, 0.0), _card("SPC", 1, 1, 123456, 0.0), "ENDDATA",
    ]
    bdf_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    base = _nb.convert_bdf(bdf_path)
    assert any(p.get("kind") == "I" and len(p.get("dims") or []) == 6 for p in base["properties"]), base["properties"]
    monkeypatch.setattr(mrs, "corrosion_mm", lambda _d: 0.0)
    edited, _, grades = _an._apply_mooring_edits(base, [{"id": 1, "kind": "addElement", "params": {
        "elementId": 50, "startNode": 2, "endNode": 3, "refElementId": 1, "grades": ["AH"],
        "newSection": {"kind": "TBAR", "cells": {"2": "300", "3": "11", "4": "100", "5": "16"}}}}], str(tmp_path))
    new = next(e for e in edited["elements"] if e["id"] == 50)
    assert new["propertyId"] != 10
    deck = _an._build_solvable_edited_bdf(bdf_path.read_text(encoding="utf-8"), edited)
    out = deck.splitlines()
    k = next(i for i, ln in enumerate(out) if ln.startswith("PBEAML") and ln[8:16].strip() == str(new["propertyId"]))
    assert [float(v) for v in _fields(out[k + 1])[:6]] == [313.0, 100.0, 850.0, 11.0, 16.0, 13.0]
    assert any(ln.startswith("CBEAM") and _eid(ln) == "50" and _pid(ln) == str(new["propertyId"]) for ln in out)
    assert grades.get("50") == ["AH"]
    assert new["sectionKind"] == "TBAR"   # 보고서 Scope 가 '새 단면 부재'로 밝히게(엔진 ReadUserMembers)
    assert "sectionKind" not in next(e for e in edited["elements"] if e["id"] == 1)


def test_edit_history_records_deleted_elements_for_report(tmp_path):
    """부재 삭제(2026-12-09): 편집 모델 맨 위 deletedElements 에 지운 부재가 남아 보고서 Scope 가 밝힌다."""
    bdf_path = tmp_path / "STAGE_07_FinalValidation.bdf"
    _write_minimal_bdf(bdf_path)
    base = _nb.convert_bdf(bdf_path)
    edited, summary, _ = _an._apply_mooring_edits(base, [
        {"id": "d", "kind": "deleteElement", "params": {"elementIds": [2]}}], str(tmp_path))
    assert edited["deletedElements"] == [2]
    assert summary["deletedElements"] == [2]
    plain, _, _ = _an._apply_mooring_edits(_nb.convert_bdf(bdf_path), [], str(tmp_path))
    assert "deletedElements" not in plain


def test_edit_history_keeps_only_base_members_as_deleted():
    """같은 편집에서 넣고 지운 새 부재(입력 CSV 에 없던 번호)는 보고서 '지운 부재'에 넣지 않는다(커밋 전 리뷰)."""
    edited = {"elements": [{"id": 1}]}
    _an._record_edit_history(edited, [], {"deletedElements": [2, 900004]}, base_ids={1, 2})
    assert edited["deletedElements"] == [2]
    only_new = {"elements": [{"id": 1}]}
    _an._record_edit_history(only_new, [], {"deletedElements": [900004]}, base_ids={1, 2})
    assert "deletedElements" not in only_new
