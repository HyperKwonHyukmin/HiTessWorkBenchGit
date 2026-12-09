"""이중관 PSA 3D 결과 뷰어(PipeViewer3D) — 백엔드 생성 경로."""
import os
import sys

import pytest

from app.routers import doublepipe
from app.services import doublepipe_viewer_service as svc

# 어댑터 대신 쓰는 가짜 진입점: 같은 폴더 mode.txt 로 동작을 고르고, 실행 횟수를 runs.txt 에 남긴다.
FAKE_ENTRY = r'''
import argparse, pathlib, sys
here = pathlib.Path(__file__).parent
ap = argparse.ArgumentParser()
for k in ("--viewer-dir", "--engine-dir", "--csv", "--results", "--out"):
    ap.add_argument(k)
a = ap.parse_args()
with open(here / "runs.txt", "a", encoding="utf-8") as fh:
    fh.write(pathlib.Path(a.csv).name + "\n")
mode = (here / "mode.txt").read_text().strip()
if mode == "fail2":
    print("[오류] 결과 폴더에 .inp 파일이 없습니다 (노드 좌표 필요).")
    sys.exit(2)
out = pathlib.Path(a.out)
out.parent.mkdir(parents=True, exist_ok=True)
if mode == "garbage":
    out.write_bytes(b"HHIDRMC" + b"\x00" * 64)
else:
    out.write_text("<!DOCTYPE html><html><body>뷰어</body></html>", encoding="utf-8")
print("[경고] 해석 모델과 CSV 형상의 위치 일치율이 낮습니다 (20%).")
print("RESULT: " + str(out))
'''


@pytest.fixture
def viewer_env(tmp_path, monkeypatch):
    conn = tmp_path / "userConnection"
    job = conn / "20261209_090000_ADMIN001_DoublePipeFuelLine"
    job.mkdir(parents=True)
    (job / "pipe_Y-15000.csv").write_text("x")
    (job / "pipe_Y-15000.inp").write_text("*NODE\n")
    (job / "L17_SUS_W+P1_iter02.dat").write_text("dat")
    (job / "L17_SUS_W+P1_stress.txt").write_text("1 1 0 0 0 1 1 10 100 10")
    tool = tmp_path / "tool"
    viewer = tool / "PipeViewer3D"
    (viewer / "assets").mkdir(parents=True)
    (viewer / "pipe3d_viewer.py").write_text("# viewer")
    entry = tool / "pipeviewer_entry.py"
    entry.write_text(FAKE_ENTRY, encoding="utf-8")
    (tool / "mode.txt").write_text("ok")
    monkeypatch.setattr(doublepipe, "_USER_CONNECTION_DIR", str(conn))
    monkeypatch.setattr(svc, "_VIEWER_DIR", str(viewer))
    monkeypatch.setattr(svc, "_ENTRY", str(entry))
    monkeypatch.setattr(svc, "_ENGINE_DIR", str(tool / "engine"))
    monkeypatch.setattr(svc, "_resolve_python", lambda: sys.executable)
    return {"job": job, "tool": tool, "viewer": viewer}


def _runs(env):
    path = env["tool"] / "runs.txt"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


def test_find_viewer_csv_prefers_csv_with_inp(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    (tmp_path / "b_Y-15000.csv").write_text("x")
    (tmp_path / "a.inp").write_text("x")
    assert svc.find_viewer_csv(str(tmp_path)) == "a.csv"
    os.remove(tmp_path / "a.inp")
    assert svc.find_viewer_csv(str(tmp_path)) == "b_Y-15000.csv"


def test_find_viewer_csv_ambiguous_returns_none(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    (tmp_path / "b.csv").write_text("x")
    assert svc.find_viewer_csv(str(tmp_path)) is None


def test_route_builds_then_reuses(admin_client, viewer_env):
    path = str(viewer_env["job"] / "Report for PSA.xlsx")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": path})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["html"].startswith("<!DOCTYPE html>")
    assert body["csv"] == "pipe_Y-15000.csv"
    assert body["jobName"] == viewer_env["job"].name
    assert body["warnings"] == ["해석 모델과 CSV 형상의 위치 일치율이 낮습니다 (20%)."]
    assert body["cached"] is False

    again = admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()
    assert again["cached"] is True
    assert again["warnings"] == body["warnings"]
    assert _runs(viewer_env) == ["pipe_Y-15000.csv"]


def test_viewer_update_rebuilds(admin_client, viewer_env):
    path = str(viewer_env["job"])
    admin_client.post("/api/doublepipe/psa-viewer", json={"path": path})
    (viewer_env["viewer"] / "assets" / "viewer.js").write_text("// 새 판")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": path})
    assert res.json()["cached"] is False
    assert len(_runs(viewer_env)) == 2


def test_newer_results_rebuild(admin_client, viewer_env):
    path = str(viewer_env["job"])
    admin_client.post("/api/doublepipe/psa-viewer", json={"path": path})
    dat = viewer_env["job"] / "L17_SUS_W+P1_iter02.dat"
    future = os.path.getmtime(dat) + 60
    os.utime(dat, (future, future))
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is False


def test_input_changes_rebuild(admin_client, viewer_env):
    """결과 파일 시각만 보지 않는다 — 입력 CSV, 보고서, LC 파일 삭제도 다시 만든다."""
    path = str(viewer_env["job"])
    job = viewer_env["job"]
    admin_client.post("/api/doublepipe/psa-viewer", json={"path": path})
    (job / "pipe_Y-15000.csv").write_text("xy")
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is False
    (job / "Report for PSA.xlsx").write_bytes(b"PK")
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is False
    (job / "L18_OCC_W+P1+U1_iter02.dat").write_text("dat")
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is False
    os.remove(job / "L18_OCC_W+P1+U1_iter02.dat")
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is False
    assert admin_client.post("/api/doublepipe/psa-viewer", json={"path": path}).json()["cached"] is True
    assert len(_runs(viewer_env)) == 5


def test_rejects_outside_path(admin_client, viewer_env, tmp_path):
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": str(tmp_path / "other" / "x.xlsx")})
    assert res.status_code == 400


def test_404_without_results(admin_client, viewer_env):
    os.remove(viewer_env["job"] / "L17_SUS_W+P1_iter02.dat")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": str(viewer_env["job"])})
    assert res.status_code == 404
    assert ".dat" in res.json()["detail"]
    assert _runs(viewer_env) == []


def test_viewer_input_error_is_422_with_reason(admin_client, viewer_env):
    (viewer_env["tool"] / "mode.txt").write_text("fail2")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": str(viewer_env["job"])})
    assert res.status_code == 422
    assert ".inp 파일이 없습니다" in res.json()["detail"]


def test_non_html_output_is_500(admin_client, viewer_env):
    (viewer_env["tool"] / "mode.txt").write_text("garbage")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": str(viewer_env["job"])})
    assert res.status_code == 500
    assert "DRM" in res.json()["detail"]


def test_missing_viewer_is_503(admin_client, viewer_env):
    os.remove(viewer_env["viewer"] / "pipe3d_viewer.py")
    res = admin_client.post("/api/doublepipe/psa-viewer", json={"path": str(viewer_env["job"])})
    assert res.status_code == 503
