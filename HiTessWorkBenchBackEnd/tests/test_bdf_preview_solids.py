"""All Projects BDF 3D 미리보기 — 솔리드 요소 겉면(2026-12-10, LogBook 4ca2df7, 7ab75ee 사본 반영).

예전 사본은 CTETRA, CHEXA 등을 미지원으로 버려서 솔리드만 든 BDF 는 '요소 없음'(422)이었다.
시험은 LogBook backend/tests/test_bdf_solids.py 중 WorkBench 사본에 있는 부분만 옮겼다
(LogBook 전용 groups, fingerprint, 판 비교, 비슷한 모델 찾기는 WorkBench 에 없음).
"""
from app.services.bdf_preview.deck import DeckReader
from app.services.bdf_preview.lbm import read_lbm, write_lbm
from app.services.bdf_preview.model import build_model
from app.services.bdf_preview.service import build_preview


def _model(text: str):
    r = DeckReader(lambda rel: text.encode("utf-8"))
    return build_model(r.read("m.bdf"), sol=r.sol, warnings=r.warnings)


CUBE = "".join(f"GRID,{i + 1},,{x}.,{y}.,{z}.\n" for i, (x, y, z) in enumerate(
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]))

TET10 = ("GRID,1,,0.,0.,0.\nGRID,2,,1.,0.,0.\nGRID,3,,0.,1.,0.\nGRID,4,,0.,0.,1.\n"
         + "".join(f"GRID,{i},,0.5,0.5,0.5\n" for i in range(5, 11))
         + "GRID,11,,2.,2.,2.\nCTETRA,1,7,1,2,3,4,5,6\n,7,8,9,10\n")


def test_two_tetras_share_inner_face():
    # 사면체 둘이 면(1,2,3)을 나눈다 → 겉면 4 + 4 - 2 = 6
    m = _model("GRID,1,,0.,0.,0.\nGRID,2,,1.,0.,0.\nGRID,3,,0.,1.,0.\nGRID,4,,0.,0.,1.\nGRID,5,,0.,0.,-1.\n"
               "CTETRA,10,7,1,2,3,4\nCTETRA,11,7,1,3,2,5\nPSOLID,7,1\nMAT1,1,206000.,,0.3\n")
    assert len(m.tris) == 6 and not m.quads
    assert {e.eid for e in m.tris} == {10, 11} and {e.card for e in m.tris} == {"CTETRA"}
    assert tuple(sorted((1, 2, 3))) not in {tuple(sorted(e.nodes)) for e in m.tris}
    assert m.counts()["CTETRA"] == 2 and not m.unsupported
    header, blocks = read_lbm(write_lbm(m))
    assert "CTETRA" in header["cards"]["tri"] and header["counts"]["CTETRA"] == 2
    assert len(blocks["tris"]) == 6


def test_tetra10_uses_corners_only():
    m = _model(TET10)
    assert len(m.tris) == 4
    assert {n for e in m.tris for n in e.nodes} == {1, 2, 3, 4}


def test_hexa_skips_face_covered_by_shell():
    # 육면체 겉면 6개 중 밑면(1,2,3,4)은 CQUAD4 가 이미 덮는다 → 솔리드 겉면 5 + 쉘 1
    m = _model(CUBE + "CHEXA,1,1,1,2,3,4,5,6\n,7,8\nCQUAD4,100,2,1,2,3,4\n")
    assert [e.card for e in m.quads].count("CHEXA") == 5
    assert [e.card for e in m.quads].count("CQUAD4") == 1


def test_penta_and_pyram_faces():
    m = _model(CUBE + "CPENTA,1,1,1,2,3,5,6,7\n")
    assert sorted(len(e.nodes) for e in (*m.tris, *m.quads)) == [3, 3, 4, 4, 4]
    m = _model(CUBE + "CPYRAM,2,1,1,2,3,4,7\n")
    assert len(m.tris) == 4 and len(m.quads) == 1


def test_solid_with_missing_node_is_dropped():
    m = _model("GRID,1,,0.,0.,0.\nGRID,2,,1.,0.,0.\nGRID,3,,0.,1.,0.\nCTETRA,1,1,1,2,3,99\n")
    assert m.element_total() == 0 and "CTETRA" not in m.counts()


def test_lbm_solid_nodes_for_node_check():
    # 절점 점검이 겉면에 안 나오는 중간 절점을 '고립'으로 잡지 않게 솔리드 연결 수를 싣는다
    header, blocks = read_lbm(write_lbm(_model(TET10)))
    assert blocks["solid_nodes"].tolist() == [[i, 1] for i in range(10)]


def test_preview_accepts_solid_only_bdf(tmp_path):
    # 예전에는 '요소 없음'으로 끝나던 입력 — 실제 진입점으로 확인
    (tmp_path / "solid.bdf").write_text(
        "BEGIN BULK\nGRID,1,,0.,0.,0.\nGRID,2,,1.,0.,0.\nGRID,3,,0.,1.,0.\nGRID,4,,0.,0.,1.\n"
        "CTETRA,10,7,1,2,3,4\nPSOLID,7,1\nMAT1,1,206000.,,0.3\nENDDATA\n", encoding="utf-8")
    out = build_preview(str(tmp_path), "solid.bdf")
    assert out["counts"]["CTETRA"] == 1
    assert out["lbm"]
