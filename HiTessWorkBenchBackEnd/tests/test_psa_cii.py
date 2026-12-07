"""PSA 평가보고서 — CAESAR II 중립 파일(.cii) 읽기와 결과 엑셀 짝짓기 (services/psa_cii.py, /cii-match, /cii-model)."""
import math

import pytest

from app.routers import _intake
from app.services.psa_cii import CiiError, cii_inputs, cii_meta, cii_model, match_ciis, parse_cii, pipe_schedule
from app.services.psa_cii_info import cii_summary, cii_workbook
from app.services.psa_cii_iso import iso_model, iso_render, split_edges, order_edges


def _reals(vals, per_line_counts):
    out, i = [], 0
    for n in per_line_counts:
        out.append("  " + "".join(f"{v:13.6E}" for v in vals[i:i + n]))
        i += n
    return out


def _ints(vals):
    return "  " + "".join(f"{v:13d}" for v in vals)


def make_cii(elements, bends=(), rigids=(), restraints=(), coords=((10, (100.0, 200.0, 300.0)),)):
    """elements = [(f, t, dx, dy, dz, od, ptr15)] — 새 형식(5.0, CAESAR 14) 최소 파일."""
    L = ["#$ VERSION", "      5.00000      14.0000         949", "#$ CONTROL",
         _ints([len(elements), 0, 0, 0, 0, 0]), _ints([len(bends), len(rigids), 0, len(restraints), 0, 0]),
         _ints([0, 0, 0, 0, 0, 1]), _ints([0]), "#$ ELEMENTS"]
    for f, t, dx, dy, dz, od, ptr in elements:
        r = [f, t, dx, dy, dz, od] + [0.0] * 47
        L += _reals(r, [6] * 8 + [5])
        L += ["           0 ", "          10 unassigned", "             -1           -1",
              _ints(ptr[:6]), _ints(ptr[6:12]), _ints(ptr[12:15])]
    L += ["#$ AUX_DATA", "#$ BEND"]
    for b in bends:
        L += _reals(list(b) + [0.0] * (14 - len(b)), [6, 6, 2])
    L += ["#$ RIGID"] + [_reals(list(rg), [2])[0] for rg in rigids]
    L += ["#$ EXPJT", "#$ RESTRANT"]
    for blk in restraints:  # blk = 지지 6칸까지 [(node, type, cnode, (cx, cy, cz))]
        slots = list(blk) + [None] * (6 - len(blk))
        for s in slots:
            if s is None:
                L += _reals([0.0] * 9, [6, 3])
            else:
                node, typ, cnode, cos = s
                L += _reals([node, typ, 1.7512e12, 0.0, 0.1, cnode] + list(cos), [6, 3])
            L += ["           0 ", "           0 "]
    L += ["#$ REDUCERS", "#$ COORDS", f"  {len(coords):13d}"]
    for n, (x, y, z) in coords:
        L.append(f"  {n:13d}{x:13.6E}{y:13.6E}{z:13.6E}")
    return "\r\n".join(L) + "\r\n"


PTR0 = [0] * 15


def _ptr(**kw):
    p = list(PTR0)
    for k, v in kw.items():
        p[{"bend": 0, "rigid": 1, "rest": 3}[k]] = v
    return p


@pytest.fixture()
def sample(tmp_path):
    text = make_cii(
        elements=[(10, 20, 1000.0, 0.0, 0.0, 168.3, _ptr(bend=1, rest=1)),
                  (20, 30, 0.0, 1000.0, 0.0, 168.3, _ptr(rigid=1, rest=2))],
        bends=[(228.6, 0.0, -2.0202, 19.0)],
        rigids=[(386.22, 2.0)],
        restraints=[[(10, 1, 11, (0.0, 0.0, 0.0))], [(30, 3, 31, (0.0, -1.0, 0.0))]],
    )
    p = tmp_path / "3441_TD01 - ORI.CII"
    p.write_bytes(text.encode("latin-1"))  # write_text 는 Windows 에서 \r\n 을 \r\r\n 으로 바꾼다
    return p


def test_parse_coordinates_and_aux(sample):
    m = parse_cii(str(sample))
    assert m["nodes"][10] == [100.0, 200.0, 300.0]
    assert m["nodes"][20] == [1100.0, 200.0, 300.0]
    assert m["nodes"][30] == [1100.0, 1200.0, 300.0]
    assert m["pieces"] == 1 and m["zup"] == 1

    model = cii_model(m, name=sample.name)
    assert model["els"][0]["bendR"] == pytest.approx(228.6)
    assert model["els"][1]["rigid"] == 2
    assert [(r["n"], r["type"]) for r in model["rest"]] == [(10, "ANC"), (30, "Y")]
    assert model["rest"][1]["dir"] == [0.0, -1.0, 0.0]

    meta = cii_meta(m, sample.name)
    assert meta["job"] == "3441_TD01 - ORI"
    assert meta["supports"] == [10, 30]


def test_rejects_drm_and_non_cii(tmp_path):
    drm = tmp_path / "a.cii"
    drm.write_bytes(b"HHIDRMC" + b"\x00" * 64)
    with pytest.raises(CiiError, match="DRM"):
        parse_cii(str(drm))
    txt = tmp_path / "b.cii"
    txt.write_text("hello\n")
    with pytest.raises(CiiError, match="중립 파일"):
        parse_cii(str(txt))


def test_match_rules():
    ciis = [
        {"file": "3441_TD01 - ORI.CII", "job": "3441_TD01 - ORI", "supports": [10, 90, 100]},
        {"file": "NO.1 TANK.CII", "job": "NO.1 TANK", "supports": [1, 2, 3]},
        {"file": "NO.2 TANK - R1.CII", "job": "NO.2 TANK - R1", "supports": [5, 6]},
        {"file": "NO.3 TANK - R1.CII", "job": "NO.3 TANK - R1", "supports": [5, 6]},
    ]
    lines = {
        "TD01": [{"job": "3441_TD01 - ORI", "supports": [10, 90, 100]}],
        "TD06-1": [{"job": "NO.1 TANK - R1", "supports": [1, 2, 3]}],     # 이름이 달라 지지 절점으로
        "TD06-2": [{"job": "NO.2 TANK - R1", "supports": [5, 6]}],        # 절점은 2, 3 이 같지만 이름으로 가린다
        "TD06-9": [{"job": "OTHER", "supports": [5, 6]}],                  # 절점이 둘과 같아 못 고름
        "TD02": [{"job": "TD-02 VAPOUR", "supports": [7]}],               # CII 없음
    }
    m = match_ciis(ciis, lines)
    assert m["TD01"] == {"file": "3441_TD01 - ORI.CII", "by": "job", "candidates": ["3441_TD01 - ORI.CII"]}
    assert m["TD06-1"]["file"] == "NO.1 TANK.CII" and m["TD06-1"]["by"] == "supports"
    assert m["TD06-2"]["file"] == "NO.2 TANK - R1.CII" and m["TD06-2"]["by"] == "job"
    assert m["TD06-9"]["file"] is None and m["TD06-9"]["candidates"] == ["NO.2 TANK - R1.CII", "NO.3 TANK - R1.CII"]
    assert m["TD02"] == {"file": None, "by": None, "candidates": []}


@pytest.fixture()
def client(switchable_client, tmp_path, monkeypatch):
    monkeypatch.setattr(_intake, "USER_CONNECTION_DIR", str(tmp_path / "userConnection"))
    switchable_client.as_user()
    return switchable_client


def test_routes_model_and_match(client, sample):
    ws = client.post("/api/analysis/psa-report/workspace").json()["workspace"]
    files = [("files", (sample.name, sample.read_bytes(), "application/octet-stream"))]
    r = client.post("/api/analysis/psa-report/folder-upload",
                    data={"workspace": ws, "target": "CII", "reset": "false", "paths": [sample.name]}, files=files)
    assert r.status_code == 200, r.text
    # Line 폴더 하나(결과 엑셀 없음)
    r = client.post("/api/analysis/psa-report/folder-upload",
                    data={"workspace": ws, "target": "TD01", "reset": "true", "paths": ["note.txt"]},
                    files=[("files", ("note.txt", b"x", "text/plain"))])
    assert r.status_code == 200

    m = client.get("/api/analysis/psa-report/cii-match", params={"workspace": ws})
    assert m.status_code == 200, m.text
    body = m.json()
    assert body["ciis"][0]["file"] == sample.name and body["ciis"][0]["supports"] == 2
    assert body["lines"] == {"TD01": {"file": None, "by": None, "candidates": [], "job": ""}}
    # CII 폴더는 체크리스트의 Line 이 아니다
    assert "CII" not in client.get("/api/analysis/psa-report/checklist", params={"workspace": ws}).json()["targets"]

    g = client.get("/api/analysis/psa-report/cii-model", params={"workspace": ws, "file": sample.name})
    assert g.status_code == 200, g.text
    assert g.json()["nodes"]["30"] == [1100.0, 1200.0, 300.0]

    info = client.get("/api/analysis/psa-report/cii-info", params={"workspace": ws, "file": sample.name})
    assert info.status_code == 200, info.text
    assert info.json()["elements"] == 2 and info.json()["supportNodes"] == 2
    x = client.get("/api/analysis/psa-report/cii-excel", params={"workspace": ws, "file": sample.name})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert "filename*=UTF-8''" in x.headers["content-disposition"]
    assert client.get("/api/analysis/psa-report/cii-info", params={"workspace": ws, "file": "../x.cii"}).status_code in (400, 404)

    iso = client.get("/api/analysis/psa-report/cii-iso", params={"workspace": ws, "file": sample.name, "line": "TD01"})
    assert iso.status_code == 200, iso.text
    assert iso.json()["line"] == "TD01" and len(iso.json()["pages"]) == 1
    pdf = client.get("/api/analysis/psa-report/cii-iso-pdf", params={"workspace": ws, "file": sample.name, "line": "TD01"})
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-" and "TD01%20ISO.pdf" in pdf.headers["content-disposition"]

    # [전체 ISO PDF]: 하나씩 준비 → 한 PDF 로(책갈피 = Line, 시트), 못 그린 Line 은 빼고 알림
    ready = client.get("/api/analysis/psa-report/cii-iso-ready", params={"workspace": ws, "file": sample.name, "line": "TD02"})
    assert ready.status_code == 200 and ready.json() == {"line": "TD02", "file": sample.name, "sheets": 1}
    b = client.post("/api/analysis/psa-report/cii-iso-bundle", json={"workspace": ws, "items": [
        {"file": sample.name, "line": "TD01"}, {"file": "gone.cii", "line": "TD09"}, {"file": sample.name, "line": "TD02"}]})
    assert b.status_code == 200, b.text
    import json
    import fitz
    from urllib.parse import unquote
    doc = fitz.open(stream=b.content, filetype="pdf")
    assert doc.page_count == 2
    assert [(lv, t) for lv, t, _p in doc.get_toc()] == [(1, "TD01"), (2, "TD01 - ISO"), (1, "TD02"), (2, "TD02 - ISO")]
    assert [s["line"] for s in json.loads(unquote(b.headers["x-iso-skipped"]))] == ["TD09"]
    assert "PSA%20ISO.pdf" in b.headers["content-disposition"]
    assert client.post("/api/analysis/psa-report/cii-iso-bundle", json={"workspace": ws, "items": []}).status_code == 400
    none = client.post("/api/analysis/psa-report/cii-iso-bundle", json={"workspace": ws, "items": [{"file": "gone.cii", "line": "TD09"}]})
    assert none.status_code == 422 and "TD09" in none.json()["detail"]


def test_iso_render_serialized_and_shared(tmp_path, monkeypatch):
    """같은 ISO 요청이 겹치면(StrictMode 두 번 호출, 창 다시 열기) 한 번만 그리고, 다른 Line 은 차례로 그린다.
    겹쳐 그리면 matplotlib 이 GIL 을 다투어 TD01 이 30초에서 124초로 늘었다(2026-11-26 실측)."""
    import threading
    import time
    from app.routers import psa_report as R
    from app.services import psa_cii_iso
    f = tmp_path / "A.CII"
    f.write_text("x")
    monkeypatch.setattr(R, "_cii_path", lambda *a: str(f))
    monkeypatch.setattr(R, "_parse_cii_or_422", lambda p: {})
    R._ISO_CACHE.clear()
    R._ISO_PDF_CACHE.clear()
    state = {"calls": 0, "busy": 0, "max": 0}
    guard = threading.Lock()

    def fake(parsed, line, name):
        with guard:
            state["calls"] += 1
            state["busy"] += 1
            state["max"] = max(state["max"], state["busy"])
        time.sleep(0.2)
        with guard:
            state["busy"] -= 1
        return [{"title": line, "png": ""}], b"%PDF-"

    monkeypatch.setattr(psa_cii_iso, "iso_render", fake)
    out = []
    t0 = time.monotonic()

    def run(ln):
        res = R._iso_rendered("ws", "A.CII", ln, "u", None)
        out.append((res[0], time.monotonic() - t0))

    threads = [threading.Thread(target=run, args=(ln,)) for ln in ("TD01", "TD02", "TD01")]
    try:
        for th in threads:
            th.start()
        for th in threads:
            th.join(5)
        assert sorted(o[0] for o in out) == ["TD01", "TD01", "TD02"]
        assert state["calls"] == 2  # TD01 한 번, TD02 한 번
        assert state["max"] == 1  # 한 번에 하나만
        td01 = [t for ln, t in out if ln == "TD01"]
        assert abs(td01[0] - td01[1]) < 0.1  # 같은 요청은 다른 Line 뒤에 줄 서지 않고 앞 요청과 함께 끝난다
        assert not R._ISO_INFLIGHT
        # PNG 캐시에서 밀려나도 PDF 캐시에 있으면 묶음(need_pages=False)은 다시 그리지 않는다
        R._ISO_CACHE.clear()
        assert R._iso_rendered("ws", "A.CII", "TD02", "u", None, need_pages=False)[2] == ["TD02"]
        assert state["calls"] == 2
    finally:
        R._ISO_CACHE.clear()
        R._ISO_PDF_CACHE.clear()


@pytest.mark.parametrize("bad", ["../x.cii", "a/../../x.cii", "note.txt", "C:/x.cii"])
def test_model_route_rejects_bad_paths(client, bad):
    ws = client.post("/api/analysis/psa-report/workspace").json()["workspace"]
    r = client.get("/api/analysis/psa-report/cii-model", params={"workspace": ws, "file": bad})
    assert r.status_code in (400, 404)


SI_UNITS = ["SI (mm)", "ON", "mm.", "N.", "kg.", "N.m.", "N.m.", "N./sq.mm.", "C", "C", "bars", "N./sq.mm.",
            "kg/cu.m.", "kg/cu.m.", "kg/cu.m.", "N./cm.", "N.m./deg", "N./cm.", "g's", "KPa", "mm.", "mm.", "mm.", "mm."]


def _el(dx, od, wall, ins=80.0, temps=(-163.0, 80.0), pres=10.0, dens=500.0):
    r = [0.0] * 53
    r[2], r[5], r[6], r[7] = dx, od, wall, ins
    r[9:9 + len(temps)] = list(temps)
    r[18], r[31] = pres, dens
    return {"r": r, "ptr": [0] * 15}


def test_summary_and_workbook(sample):
    import io
    from openpyxl import load_workbook
    p = parse_cii(str(sample))
    s = cii_summary(p, sample.name)
    assert (s["elements"], s["nodes"], s["length"], s["pieces"]) == (2, 3, 2000.0, 1)
    assert (s["ends"], s["branches"]) == (2, 0)
    assert s["parts"]["bends"] == 1 and s["parts"]["rigids"] == {"Flange": 1}
    assert s["supports"] == [{"type": "ANC", "count": 1}, {"type": "Y", "count": 1}]
    assert s["sections"][0]["od"] == 168.3 and s["sections"][0]["count"] == 2
    wb = load_workbook(io.BytesIO(cii_workbook(p, sample.name)), read_only=True)
    assert [ws.title for ws in wb.worksheets] == ["요약", "절점", "요소", "단면", "지지", "강제 변위", "집중 하중", "등분포 하중",
                                                 "엘보", "Rigid", "리듀서", "Tee (SIF)", "코드표"]
    assert wb["절점"].max_row == 4 and wb["요소"].max_row == 3 and wb["엘보"].max_row == 2


def test_iso_marks_split_and_render(sample):
    p = parse_cii(str(sample))
    m = iso_model(p)
    # 10 = 앵커(ANC), 30 = Y 지지(수직축 Z 인 모델이라 수평 지지)
    assert m["marks"][10] == {"kinds": ["ANCHOR"], "text": "10 ANC"}
    assert m["marks"][30]["kinds"] == ["LAT"] and m["marks"][30]["text"] == "30 Y"
    assert m["elements"][1]["kind"] == "rigid"  # 20-30 = Flange(Rigid 종류 2)
    # 엘보(10-20, R 228.6, 90°): TO 절점 20 은 원호 끝, BEND 자료의 M 절점 19 는 원호 중간
    assert m["marks"][20]["kinds"] == ["BEND"] and m["marks"][19]["kinds"] == ["BENDM"]
    assert m["nodes"][20] == pytest.approx([1100.0, 428.6, 300.0])
    r = 228.6
    assert m["nodes"][19] == pytest.approx([871.4 + r * math.sin(math.pi / 4), 200.0 + r - r * math.cos(math.pi / 4), 300.0])
    assert m["elements"][0]["extra"] == [19]
    # 표기 노드가 한도를 넘으면 경로를 따라 나눈다(경계 절점은 다음 시트에도 다시 표기 — 이어 보기 쉽게)
    order = order_edges([(1, 2, "pipe"), (2, 3, "pipe"), (3, 4, "pipe")])
    assert [(a, b) for a, b, _ in order] == [(1, 2), (2, 3), (3, 4)]
    chunks = split_edges(order, {1: {}, 2: {}, 3: {}, 4: {}}, max_labels=2)
    assert [sorted(lbl) for _e, lbl in chunks] == [[1, 2], [2, 3], [3, 4]]
    pages, pdf = iso_render(p, "TD01", sample.name, dpi=30)
    assert [pg["title"] for pg in pages] == ["TD01 - ISO"] and pdf[:5] == b"%PDF-"


def test_keyplan_labels_do_not_overlap():
    """key plan 'ISO n' 이름표가 몰린 곳에서도 서로 겹치지 않는다(2026-11-26 사용자 지적: 3441 TD01 key plan 에서 다 겹침)."""
    import numpy as np
    from app.services import psa_cii_iso as I
    fig = I._new_fig()
    ax = fig.add_axes((0.03, 0.12, 0.94, 0.78))
    ax.set_aspect("equal")
    ax.axis("off")
    rng = np.random.default_rng(3)
    # 긴 주 배관 하나 + 가운데 좁은 곳에 짧은 가지 20개가 몰린 모양
    chunk_pls = [[np.array([[0.0, 0.0], [10000.0, 5000.0]])]]
    for _ in range(20):
        a = np.array([5000.0, 2500.0]) + rng.uniform(-300, 300, 2)
        chunk_pls.append([np.array([a, a + rng.uniform(-200, 200, 2)])])
    I._fit(ax, np.array([0.0, 0.0]), np.array([10000.0, 5000.0]), 1200, 0.94 * I.A3[0] / (0.78 * I.A3[1]))
    I._keyplan_labels(ax, fig, chunk_pls, ["#1f77b4"] * len(chunk_pls))
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    boxes = [t.get_bbox_patch().get_window_extent(r) for t in ax.texts]
    assert [t.get_text() for t in ax.texts] == [f"ISO {i + 1}" for i in range(21)]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            assert not boxes[i].overlaps(boxes[j]), (ax.texts[i].get_text(), ax.texts[j].get_text())
    ab = ax.bbox
    assert all(ab.x0 <= b.x0 and b.x1 <= ab.x1 and ab.y0 <= b.y0 and b.y1 <= ab.y1 for b in boxes)


def test_pipe_schedule():
    assert pipe_schedule(406.4, 4.78) == "Sch. 10s"
    assert pipe_schedule(457.0, 9.53) == "Sch. 40s"
    assert pipe_schedule(762.0, 15.8) is None


def test_inputs_from_cii_length_weighted():
    parsed = {"elements": [_el(9000, 406.4, 4.78), _el(1000, 406.4, 12.7, ins=0.0)], "units": SI_UNITS, "materials": [165, 165]}
    out = cii_inputs(parsed)
    assert (out["minTemp"], out["maxTemp"], out["pressure"]) == ("-163", "80", "10")
    assert out["density"] == ["500"] and out["fluid"] == "LNG"
    assert out["insulation"] == "A"  # 단열 90%
    assert out["material"] == "A312 TP316L"
    assert out["wallThickness"] == "Sch. 10s"
    assert any("90%" in n for n in out["notes"])

    # 단위가 다르면 그 항목은 채우지 않는다, 모르는 재질 번호도
    kpa = list(SI_UNITS)
    kpa[10] = "KPa"
    out = cii_inputs({"elements": [_el(1000, 406.4, 4.78, dens=25.0, ins=0.0)], "units": kpa, "materials": [999]})
    assert "pressure" not in out and "material" not in out
    assert out["fluid"] == "NG" and out["insulation"] == "N/A"
    assert any("KPa" in n for n in out["notes"]) and any("999" in n for n in out["notes"])


def _hull_parsed(pairs, unif=None, zup=1):
    """pairs = [(node, x[mm], dx1, dx2, dx3, dx4)] → 지지 Node + CNODE(node+1) 강제 변위. unif = U1~U9 숫자 36개."""
    disp, rest, nodes = [], [], {}
    for node, x, *dx in pairs:
        vals = []
        for i in range(9):
            vals += [dx[i] if i < len(dx) else 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        disp.append([node + 1] + vals)
        rest.append([node, 4.0, 1e12, 0.0, 0.1, node + 1, 0.0, 0.0, 0.0])
        nodes[node] = [x, 0.0, 0.0]
    return {"elements": [_el(1000, 406.4, 4.78)], "units": SI_UNITS, "materials": [165], "restraints": rest, "nodes": nodes,
            "zup": zup, "extras": {"ok": True, "disp": disp, "unif": [unif] if unif else []}}


U_SEA = [0.31, 0, 0, 1, 0, 1.255, 0, 1, 0, 0, 0.579, 1] + [0, 0, 0, 1] * 6


def test_hull_deflection_is_mode_of_supports():
    """md 예시(Node 390, X 88249.7, DX 48.5375 / -44.125) = 0.55 / -0.50. X 가 틀린 Node 하나는 최빈값에 묻힌다."""
    pairs = [(390, 88249.7, 48.5375, -44.125, 25.5924, -41.4774),
             (400, 60000.0, 33.0, -30.0, 17.4, -28.2),
             (500, 5000.0, 33.0, -30.0, 0.0, 0.0),   # 끊긴 조각(X 틀림) → 6.6 / -6.0
             (600, 500.0, 1.0, -1.0, 0.0, 0.0)]     # 1 m 안쪽은 뺀다
    out = cii_inputs(_hull_parsed(pairs, U_SEA))
    assert out["hull"] == {"hog": 0.55, "sag": -0.5, "sun": 0.29, "cold": -0.47, "nodes": 2, "total": 3}
    assert out["accel"] == {"x": 0.31, "y": 1.255, "z": 0.579, "blocks": 1, "total": 1}


def test_hull_deflection_tie_takes_median_and_skips_free_and_no_sun():
    # 같은 수로 갈리면 중앙값 쪽(0.81), Vector 3, 4 가 0 이면 Sun, Cold 없음(Compressor Room), 9999.99 = 자유는 뺀다
    pairs = [(10, 100000.0, 81.0, -87.0), (20, 100000.0, 81.0, -87.0), (30, 100000.0, 83.0, -89.0),
             (40, 100000.0, 83.0, -89.0), (50, 100000.0, 79.0, -85.0), (60, 100000.0, 9999.99, -87.0)]
    out = cii_inputs(_hull_parsed(pairs))
    assert out["hull"]["hog"] == 0.81 and out["hull"]["sag"] == -0.87
    assert "sun" not in out["hull"] and out["hull"]["total"] == 5
    assert "accel" not in out
    assert any("5쌍 중 2쌍" in n for n in out["notes"])


def test_uniform_accel_axis_and_units_checked():
    # TD04 처럼 U3 이 Y 방향이면 채우지 않고 알린다
    td04 = [0.31, 0, 0, 1, 0, 1.255, 0, 1, 0, 0.579, 0, 1] + [0, 0, 0, 1] * 6
    out = cii_inputs(_hull_parsed([(10, 100000.0, 81.0, -87.0)], td04))
    assert "accel" not in out and any("U3 이 Z 가 아니라 Y 방향(0.579 g)" in n for n in out["notes"])
    # 힘/길이(플래그 0) 도 채우지 않는다
    force = [0.31, 0, 0, 0, 0, 1.255, 0, 0, 0, 0, 0.579, 0] + [0, 0, 0, 0] * 6
    out = cii_inputs(_hull_parsed([(10, 100000.0, 81.0, -87.0)], force))
    assert "accel" not in out and any("g 단위가 아님" in n for n in out["notes"])
    # 수직축이 Y 인 모델도 채우지 않는다
    out = cii_inputs(_hull_parsed([(10, 100000.0, 81.0, -87.0)], U_SEA, zup=0))
    assert "accel" not in out
    # 묶음이 여럿이면 가장 많은 값 + 다른 값 알림(3441 COMP)
    p = _hull_parsed([(10, 100000.0, 81.0, -87.0)])
    comp = [0.345, 0, 0, 1, 0, 1.391, 0, 1, 0, 0, 0.429, 1] + [0, 0, 0, 1] * 6
    other = [0.33, 0, 0, 1, 0, 1.33, 0, 1, 0, 0, 0.415, 1] + [0, 0, 0, 1] * 6
    p["extras"]["unif"] = [other, comp, comp]
    out = cii_inputs(p)
    assert out["accel"] == {"x": 0.345, "y": 1.391, "z": 0.429, "blocks": 2, "total": 3}
    assert any("0.33/1.33/0.415" in n for n in out["notes"])


def test_old_format_has_no_hull_or_accel():
    p = _hull_parsed([(10, 100000.0, 81.0, -87.0)], U_SEA)
    p["extras"]["ok"] = False
    out = cii_inputs(p)
    assert "hull" not in out and "accel" not in out


def test_match_skips_malformed_cii_without_500(client, sample):
    """요소 실수가 모자란 CII 하나가 /cii-match 전체를 500 으로 만들지 않는다 — 그 파일만 errors 로(2026-11-30 리뷰)."""
    good = sample.read_bytes()
    text = good.decode("latin-1").split("\r\n")
    i = text.index("#$ ELEMENTS") + 1
    for k in range(i + 1, i + 9):  # 첫 요소의 둘째~아홉째 실수 줄을 비운다(실수 6개만 남음)
        text[k] = "  "
    bad = "\r\n".join(text).encode("latin-1")
    ws = client.post("/api/analysis/psa-report/workspace").json()["workspace"]
    files = [("files", (sample.name, good, "application/octet-stream")), ("files", ("BROKEN.cii", bad, "application/octet-stream"))]
    r = client.post("/api/analysis/psa-report/folder-upload",
                    data={"workspace": ws, "target": "CII", "reset": "false", "paths": [sample.name, "BROKEN.cii"]}, files=files)
    assert r.status_code == 200, r.text
    m = client.get("/api/analysis/psa-report/cii-match", params={"workspace": ws})
    assert m.status_code == 200, m.text
    body = m.json()
    assert [c["file"] for c in body["ciis"]] == [sample.name]
    assert [e["file"] for e in body["errors"]] == ["BROKEN.cii"]


def test_cors_exposes_iso_skipped_header():
    """교차 출처 화면(file://, 5173)이 [전체 ISO PDF] 의 빠진 Line 목록을 읽게 X-Iso-Skipped 를 노출한다."""
    from app.main import app
    from starlette.middleware.cors import CORSMiddleware
    cors = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert cors and "X-Iso-Skipped" in cors[0].kwargs["expose_headers"]
