"""새 단면으로 부재 추가(2026-12-09 MF 현업 요청) — 치수 계산, 단면 등록, 행 편집과 삭제의 겹침.

Studio 사본(utils/sectionSketch.js newSectionDims)의 시험과 같은 값을 쓴다.
"""
import pytest

from app.services import mooring_row_edit as mre

# 엔진이 만든 앵글 단면(3498 PID_14): H 갑판 포함 263, 면재 90, 유효폭 850, 웹 8, 면재 13, 갑판 13
REF_I = {"id": 14, "card": "PBEAML", "kind": "I", "materialId": 1, "dims": [263.0, 90.0, 850.0, 8.0, 13.0, 13.0]}
REF_T = {"id": 20, "card": "PBEAML", "kind": "T", "materialId": 1, "dims": [600.0, 213.0, 13.0, 10.0]}


def test_angle_dims_take_width_and_deck_from_reference_and_subtract_corrosion():
    dims = mre.new_section_dims("ANGLE", {"2": "250", "3": "10", "4": "90", "5": "15"}, REF_I, corrosion=1.5)
    assert dims == [263.0, 90.0, 850.0, 8.5, 13.5, 13.0]


def test_flatbar_dims():
    assert mre.new_section_dims("FLATBAR", {2: 200, 3: 12}, REF_T) == [600.0, 213.0, 13.0, 12.0]


def test_wrong_shape_or_bad_cells_refused():
    with pytest.raises(ValueError, match="모양"):
        mre.new_section_dims("FLATBAR", {"2": "200", "3": "12"}, REF_I)
    with pytest.raises(ValueError, match="숫자"):
        mre.new_section_dims("TBAR", {"2": "250", "3": "x", "4": "90", "5": "15"}, REF_I)
    with pytest.raises(ValueError, match="PLATE"):
        mre.new_section_dims("PLATE", {}, REF_I)
    with pytest.raises(ValueError, match="0 이하"):
        mre.new_section_dims("TBAR", {"2": "250", "3": "1", "4": "90", "5": "15"}, REF_I, corrosion=2)


def test_apply_new_sections_adds_one_property_and_reuses_same_dims(tmp_path):
    data = {"elements": [{"id": 1, "propertyId": 14}], "properties": [dict(REF_I)]}
    cells = {"2": "300", "3": "11", "4": "100", "5": "16"}
    intents = [
        {"kind": "splitElement", "params": {"elementId": 1, "newElementId": 5, "newNodeId": 50}},
        {"kind": "addElement", "params": {"elementId": 7, "refElementId": 5, "newSection": {"kind": "TBAR", "cells": cells}}},
        {"kind": "addElement", "params": {"elementId": 8, "refElementId": 7, "newSection": {"kind": "TBAR", "cells": cells}}},
    ]
    out = mre.apply_new_sections(data, intents, str(tmp_path))
    assert out[1]["params"]["propertyId"] == 15 and out[2]["params"]["propertyId"] == 15
    assert [p["id"] for p in data["properties"]] == [14, 15]
    assert data["properties"][1]["dims"] == [313.0, 100.0, 850.0, 11.0, 16.0, 13.0]
    assert "propertyId" not in intents[1]["params"], "받은 intents 는 바꾸지 않는다"


def test_row_edit_skipped_when_all_row_members_deleted(tmp_path, monkeypatch):
    """행 편집한 행의 부재를 같은 편집에서 모두 지웠으면 그 행 편집은 건너뛴다(예전에는 400)."""
    monkeypatch.setattr(mre, "read_csv_rows", lambda _d: {12: {"kind": "TBAR", "cells": ["TBAR"] + [""] * 10, "sizeCells": [], "gradeCells": []}})
    monkeypatch.setattr(mre, "_elements_by_line", lambda _d: {12: [5, 6]})
    monkeypatch.setattr(mre, "corrosion_mm", lambda _d: 0.0)
    edited = {"elements": [{"id": 7, "propertyId": 14}], "properties": [dict(REF_I)]}
    intent = {"kind": mre.INTENT_KIND, "params": {"csvLine": 12, "cells": {}}}
    out = mre.apply_row_edits(edited, [intent], str(tmp_path), removed_ids={5, 6})
    assert out["rows"] == 0 and out["deletedRows"] == 1
    with pytest.raises(ValueError, match="남아 있지 않습니다"):
        mre.apply_row_edits(edited, [intent], str(tmp_path), removed_ids={5})


def test_row_edit_follows_split_piece_when_original_member_deleted(tmp_path, monkeypatch):
    """원래 부재를 나눈 뒤 원래 쪽만 지우면 남은 조각이 행 편집을 따라간다(커밋 전 리뷰 12-09).

    예전에는 행의 원래 부재가 모두 지워졌다고 보고 건너뛰어, 조각이 옛 등급으로 조용히 판정됐다.
    참조로 만든 새 부재(addedFrom)와 단면을 바꾼 조각은 따라가지 않는다.
    """
    cells = ["TBAR"] + [""] * 5 + ["A"] + [""] * 4
    monkeypatch.setattr(mre, "read_csv_rows", lambda _d: {12: {"kind": "TBAR", "cells": cells, "sizeCells": [], "gradeCells": [{"cell": 6}]}})
    monkeypatch.setattr(mre, "_elements_by_line", lambda _d: {12: [5]})
    monkeypatch.setattr(mre, "corrosion_mm", lambda _d: 0.0)
    edited = {"elements": [
        {"id": 900001, "propertyId": 14, "splitOf": 5, "originElementId": 5},
        {"id": 900002, "propertyId": 14, "splitOf": 900001, "originElementId": 5},
        {"id": 900003, "propertyId": 14, "addedFrom": 5, "originElementId": 5},
        {"id": 900004, "propertyId": 99, "splitOf": 5, "originElementId": 5},
    ], "properties": [dict(REF_I), {"id": 99, "card": "PBEAML", "kind": "T", "dims": [1, 1, 1, 1]}]}
    intent = {"kind": mre.INTENT_KIND, "params": {"csvLine": 12, "cells": {"6": "AH"}}}
    out = mre.apply_row_edits(edited, [intent], str(tmp_path), removed_ids={5}, removed_pids={5: 14})
    assert out["rows"] == 1 and out["deletedRows"] == 0
    assert sorted(out["gradeOverrides"]) == ["900001", "900002"]
