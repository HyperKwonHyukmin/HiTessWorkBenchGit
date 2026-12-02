"""이중관 1단계 'PIPING ISOMETRIC DRAWING (FOR MAKER)' — POST /api/doublepipe/pipe-iso."""
import os
import subprocess

from fastapi.testclient import TestClient

from app.main import app
from app.services import doublepipe_iso_service as iso

CSV = b"name,type,pos\n1,TUBI,X 0mm Y 0mm Z 0mm\n"
records = []  # My Projects(DB) 기록 호출을 모은다


def _setup(tmp_path, monkeypatch, behave):
    exe = tmp_path / "PipeISO.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(iso, "_PIPEISO_EXE", str(exe))
    monkeypatch.setattr(iso, "_USER_CONNECTION_DIR", str(tmp_path / "uc"))
    records.clear()
    monkeypatch.setattr(
        iso, "record_analysis", lambda **kwargs: (records.append(kwargs) or ({"id": 7}, None)), raising=False,
    )
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return behave(cmd)

    monkeypatch.setattr(iso.subprocess, "run", fake_run)
    return calls


def _upload(client, name="8286-A,B(MAX).csv"):
    return client.post(
        "/api/doublepipe/pipe-iso",
        files={"csv_file": (name, CSV, "text/csv")},
        data={"employee_id": "unknown"},
    )


def test_success_returns_result_pdf(admin_client, tmp_path, monkeypatch):
    def behave(cmd):
        _, csv_path, out_dir = cmd
        assert os.path.isfile(csv_path) and open(csv_path, "rb").read() == CSV
        pdf = os.path.join(out_dir, "8286-A,B(MAX)_ISO_20261202_150003_9f7ded.pdf")
        with open(pdf, "wb") as handle:
            handle.write(b"%PDF-1.4 test")
        out = f"PipeISO 1.1.0\n완료\nRESULT: {pdf}\n".encode("utf-8")
        return subprocess.CompletedProcess(cmd, 0, out, b"")

    calls = _setup(tmp_path, monkeypatch, behave)
    res = _upload(admin_client)

    assert res.status_code == 200
    assert res.content == b"%PDF-1.4 test"
    assert "_ISO_" in res.headers["content-disposition"]
    # 두 번째 인자 = 입력 CSV 가 든 userConnection 작업 폴더
    assert os.path.dirname(calls[0][1]) == calls[0][2]
    assert os.path.dirname(calls[0][2]) == str(tmp_path / "uc")


def test_success_is_recorded_for_my_projects(admin_client, tmp_path, monkeypatch):
    def behave(cmd):
        pdf = os.path.join(cmd[2], "a_ISO_20261202_150003_9f7ded.pdf")
        with open(pdf, "wb") as handle:
            handle.write(b"%PDF-1.4")
        return subprocess.CompletedProcess(cmd, 0, f"PipeISO 1.1.0\nRESULT: {pdf}\n".encode("utf-8"), b"")

    _setup(tmp_path, monkeypatch, behave)
    assert _upload(admin_client, name="a.csv").status_code == 200

    assert len(records) == 1
    rec = records[0]
    assert rec["status"] == "Success"
    assert rec["program_name"] == "DoublePipeFuelLine"   # My Projects 의 이중관 상세 화면이 이 이름으로 고른다
    assert rec["input_info"]["workflow_step"] == "pipe_iso"
    assert rec["input_info"]["input_csv"].endswith("a.csv")
    assert rec["result_info"]["workflow_step"] == "pipe_iso"
    assert rec["result_info"]["iso_pdf"].endswith("a_ISO_20261202_150003_9f7ded.pdf")
    assert rec["result_info"]["returncode"] == 0
    assert any(line.startswith("RESULT:") for line in rec["result_info"]["logs"])


def test_failure_is_recorded_as_failed(admin_client, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, lambda cmd: subprocess.CompletedProcess(
        cmd, 2, "[오류] 배관 요소가 없습니다\n".encode("utf-8"), b""))
    assert _upload(admin_client).status_code == 422

    assert [r["status"] for r in records] == ["Failed"]
    assert records[0]["result_info"]["iso_pdf"] is None
    assert "배관 요소가 없습니다" in records[0]["result_info"]["diagnostic"]


def test_drm_wrapped_pdf_is_not_sent_as_success(admin_client, tmp_path, monkeypatch):
    # 145 처럼 백엔드가 DRM 복호화를 못 받으면 HHIDRMC 로 시작하는 암호문이 읽힌다 → 성공으로 보내지 않는다.
    def behave(cmd):
        pdf = os.path.join(cmd[2], "a_ISO_20261202_150003_9f7ded.pdf")
        with open(pdf, "wb") as handle:
            handle.write(b"HHIDRMC\x00garbage")
        return subprocess.CompletedProcess(cmd, 0, f"RESULT: {pdf}\n".encode("utf-8"), b"")

    _setup(tmp_path, monkeypatch, behave)
    res = _upload(admin_client)

    assert res.status_code == 500
    assert "DRM" in res.json()["detail"]
    assert [r["status"] for r in records] == ["Failed"]


def test_stdin_is_piped_so_exe_never_waits_for_key(admin_client, tmp_path, monkeypatch):
    # CREATE_NO_WINDOW 로 띄우면 PipeISO 1.1.0 이 '종료하려면 아무 키나 누르세요' 에서 멈춘다
    # (stdin 을 물려받거나 DEVNULL 이면 멈춤, 파이프면 안 멈춤 — 2026-12-02 실측). 그래서 파이프 + 줄바꿈.
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 1, b"", b"")

    _setup(tmp_path, monkeypatch, lambda cmd: None)
    monkeypatch.setattr(iso.subprocess, "run", fake_run)
    _upload(admin_client)

    assert seen.get("input") == b"\n"
    assert "stdin" not in seen


def test_input_error_is_422_with_engine_message(admin_client, tmp_path, monkeypatch):
    def behave(cmd):
        return subprocess.CompletedProcess(cmd, 2, "[오류] 배관 요소가 없습니다\n".encode("utf-8"), b"")

    _setup(tmp_path, monkeypatch, behave)
    res = _upload(admin_client)

    assert res.status_code == 422
    assert "배관 요소가 없습니다" in res.json()["detail"]


def test_failure_is_500(admin_client, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, lambda cmd: subprocess.CompletedProcess(cmd, 1, b"boom", b""))
    assert _upload(admin_client).status_code == 500


def test_result_outside_work_dir_is_rejected(admin_client, tmp_path, monkeypatch):
    other = tmp_path / "other.pdf"
    other.write_bytes(b"%PDF other")

    def behave(cmd):
        return subprocess.CompletedProcess(cmd, 0, f"RESULT: {other}\n".encode("utf-8"), b"")

    _setup(tmp_path, monkeypatch, behave)
    assert _upload(admin_client).status_code == 500


def test_timeout_is_504(admin_client, tmp_path, monkeypatch):
    def behave(cmd):
        raise subprocess.TimeoutExpired(cmd, 120)

    _setup(tmp_path, monkeypatch, behave)
    assert _upload(admin_client).status_code == 504


def test_exe_start_failure_is_500_with_message(admin_client, tmp_path, monkeypatch):
    def behave(cmd):
        raise PermissionError(13, "Access is denied")

    _setup(tmp_path, monkeypatch, behave)
    res = _upload(admin_client)

    assert res.status_code == 500
    assert "실행하지 못했습니다" in res.json()["detail"]
    work_dirs = list((tmp_path / "uc").iterdir())
    assert (work_dirs[0] / "pipe_iso.log").read_text(encoding="utf-8").startswith("cmd:")


def test_missing_exe_is_503(admin_client, tmp_path, monkeypatch):
    monkeypatch.setattr(iso, "_PIPEISO_EXE", str(tmp_path / "none.exe"))
    assert _upload(admin_client).status_code == 503


def test_requires_login():
    app.dependency_overrides.clear()
    res = TestClient(app).post(
        "/api/doublepipe/pipe-iso",
        files={"csv_file": ("a.csv", CSV, "text/csv")},
    )
    assert res.status_code == 401


def test_success_creates_one_database_record(tmp_path, monkeypatch, db_session):
    # 기록 함수를 바꿔치지 않고 실제 record_analysis 로 DB 행이 생기는지 본다.
    from app import database, models

    exe = tmp_path / "PipeISO.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(iso, "_PIPEISO_EXE", str(exe))
    monkeypatch.setattr(iso, "_USER_CONNECTION_DIR", str(tmp_path / "uc"))
    monkeypatch.setattr(database, "SessionLocal", lambda: db_session)

    def fake_run(cmd, **kwargs):
        pdf = os.path.join(cmd[2], "outer_ISO_20261202_150003_9f7ded.pdf")
        with open(pdf, "wb") as handle:
            handle.write(b"%PDF-1.4")
        return subprocess.CompletedProcess(cmd, 0, f"RESULT: {pdf}\n".encode("utf-8"), b"")

    monkeypatch.setattr(iso.subprocess, "run", fake_run)
    pdf_bytes, name = iso.generate_pipe_iso_pdf(CSV, "outer.csv", "E100")

    assert pdf_bytes == b"%PDF-1.4"
    row = db_session.query(models.Analysis).one()
    assert row.status == "Success"
    assert row.program_name == "DoublePipeFuelLine"
    assert row.employee_id == "E100"
    assert row.project_name.startswith("ISO 도면 (For Maker)_")
    assert row.input_info["workflow_step"] == "pipe_iso"
    assert row.result_info["iso_pdf"].endswith(name)
