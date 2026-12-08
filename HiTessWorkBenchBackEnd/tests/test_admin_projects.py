"""관리자 All Projects(`/api/admin/projects*`) — 전체 이력·작업 폴더 파일·LogBook 보내기.

LogBook 서버는 httpx.MockTransport 로 대신한다 — 실제 9095 나 DB 에는 붙지 않는다. 합성 데이터만.
"""
import json
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app import models
from app.routers import analysis as analysis_router
from app.services import admin_projects as svc

SECRET = "test-shared-secret"


@pytest.fixture()
def user_conn(tmp_path, monkeypatch):
    base = tmp_path / "userConnection"
    base.mkdir()
    monkeypatch.setattr(analysis_router, "_USER_CONNECTION_DIR", str(base))
    monkeypatch.setattr(analysis_router, "_ALLOWED_DOWNLOAD_BASE", str(base))
    return base


@pytest.fixture()
def enabled(monkeypatch):
    monkeypatch.setenv("LOGBOOK_INTEGRATION_SECRET", SECRET)
    monkeypatch.setenv("LOGBOOK_INTERNAL_URL", "http://lb.test:9095")


def _work(base, folder, files: dict[str, bytes]):
    root = base / folder
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return root


def _analysis(db, *, eid="EMP001", program="GroupModuleUnit", input_info=None, result_info=None,
              created_at=None, project="9999 권상", status="Success"):
    a = models.Analysis(employee_id=eid, program_name=program, project_name=project, status=status,
                        input_info=input_info or {}, result_info=result_info or {},
                        created_at=created_at or datetime(2026, 10, 1, 9, 0, 0))
    db.add(a)
    db.commit()
    db.refresh(a)
    return a


def _gmu(db, base):
    root = _work(base, "20261001_090000_EMP001_GroupModuleUnit", {
        "9999_m01.bdf": b"SOL 101\nCEND\nBEGIN BULK\nENDDATA\n",
        "step1.json": b"{}",
        "sub/extra.f06": b"F06",
    })
    return _analysis(db, input_info={"bdf_model": str(root / "9999_m01.bdf")},
                     result_info={"step1": str(root / "step1.json")})


# ── 목록 ──────────────────────────────────────────────────────────────────────

def test_list_requires_admin(switchable_client):
    switchable_client.as_user()
    assert switchable_client.get("/api/admin/projects").status_code == 403


def test_list_all_users_and_filters(switchable_client, db_session, user_conn):
    db_session.add(models.User(employee_id="EMP002", name="홍길동", company="HHI", department="구조연구실",
                               is_active=True, is_admin=False, is_developer=False))
    db_session.commit()
    _gmu(db_session, user_conn)
    _analysis(db_session, eid="EMP002", program="TrussAssessment", created_at=datetime(2026, 10, 2))
    _analysis(db_session, eid="EMP002", program="UnitStructuralAnalysis")      # 세부 검토 — 숨김
    db_session.add(models.Analysis(employee_id="EMP001", program_name="GroupModuleUnit", status="Success",
                                   source=analysis_router.SAMPLE_SOURCE_TAG, created_at=datetime(2026, 10, 3)))
    db_session.commit()

    r = switchable_client.get("/api/admin/projects")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    assert [i["employee_id"] for i in body["items"]] == ["EMP002", "EMP001"]
    assert body["items"][0]["userName"] == "홍길동" and body["items"][0]["department"] == "구조연구실"
    assert "UnitStructuralAnalysis" not in body["programs"]

    # 이름·부서로 검색
    assert switchable_client.get("/api/admin/projects", params={"search": "홍길"}).json()["total"] == 1
    assert switchable_client.get("/api/admin/projects", params={"search": "구조연구"}).json()["total"] == 1
    # 사번(대소문자 무시)·App·파일 상태
    assert switchable_client.get("/api/admin/projects", params={"employee_id": "emp001"}).json()["total"] == 1
    assert switchable_client.get("/api/admin/projects", params={"program_name": "TrussAssessment"}).json()["total"] == 1
    # 한 App 의 여러 내부 키('|' 구분) — 화면이 App 한 줄로 합쳐 보낸다
    multi = {"program_names": "TrussAssessment|GroupModuleUnit"}
    assert switchable_client.get("/api/admin/projects", params=multi).json()["total"] == 2
    assert switchable_client.get("/api/admin/projects", params={"program_names": "|TrussAssessment|"}).json()["total"] == 1
    avail = switchable_client.get("/api/admin/projects", params={"file_status": "available"}).json()
    assert [i["program_name"] for i in avail["items"]] == ["GroupModuleUnit"]
    assert switchable_client.get("/api/admin/projects", params={"file_status": "expired"}).json()["total"] == 1


def test_list_filter_sent_to_logbook(switchable_client, db_session, user_conn):
    sent = _analysis(db_session, project="보낸 것", created_at=datetime(2026, 10, 1))
    failed_only = _analysis(db_session, project="실패만", created_at=datetime(2026, 10, 2))
    _analysis(db_session, project="안 보냄", created_at=datetime(2026, 10, 3))
    db_session.add_all([
        models.LogbookExport(analysis_id=sent.id, sent_by="ADMIN", state="staged"),
        models.LogbookExport(analysis_id=sent.id, sent_by="ADMIN", state="blocked"),
        models.LogbookExport(analysis_id=failed_only.id, sent_by="ADMIN", state="failed"),
    ])
    db_session.commit()

    assert switchable_client.get("/api/admin/projects").json()["total"] == 3
    body = switchable_client.get("/api/admin/projects", params={"logbook": "sent"}).json()
    # 실패한 시도만 있는 기록은 '보낸 것' 이 아니다(목록의 'N번 보냄' 표시와 같은 기준)
    assert body["total"] == 1
    assert [i["project_name"] for i in body["items"]] == ["보낸 것"]
    assert body["items"][0]["logbook"]["count"] == 2
    # 다른 필터와 함께 — 파일 상태 필터 경로(파이썬 거르기)에서도 유지
    assert switchable_client.get("/api/admin/projects",
                                 params={"logbook": "sent", "file_status": "available"}).json()["total"] == 0
    # 모르는 값은 무시
    assert switchable_client.get("/api/admin/projects", params={"logbook": "x"}).json()["total"] == 3


# ── 파일 목록 ─────────────────────────────────────────────────────────────────

def test_files_lists_whole_work_folder_with_roles(switchable_client, db_session, user_conn):
    a = _gmu(db_session, user_conn)
    r = switchable_client.get(f"/api/admin/projects/{a.id}/files")
    assert r.status_code == 200, r.text
    body = r.json()
    roles = {f["rel"]: f["role"] for f in body["files"]}
    assert roles == {"9999_m01.bdf": "input", "step1.json": "result", "sub/extra.f06": "other"}
    assert body["folders"] == [{"name": "20261001_090000_EMP001_GroupModuleUnit", "exists": True}]
    assert body["exports"] == [] and body["truncated"] is False


def test_files_include_substep_child_folder_and_nested_paths(switchable_client, db_session, user_conn):
    parent = _gmu(db_session, user_conn)
    child_root = _work(user_conn, "20261001_100000_EMP001_UnitStructural", {"out.op2": b"OP2"})
    _analysis(db_session, program="UnitStructuralAnalysis", created_at=datetime(2026, 10, 1, 10),
              input_info={"parent_analysis_id": parent.id},
              result_info={"nested": {"op2": [str(child_root / "out.op2")]}})
    body = switchable_client.get(f"/api/admin/projects/{parent.id}/files").json()
    assert {f["folder"] for f in body["files"]} == {
        "20261001_090000_EMP001_GroupModuleUnit", "20261001_100000_EMP001_UnitStructural"}
    assert next(f for f in body["files"] if f["rel"] == "out.op2")["role"] == "result"


def test_files_marks_drm(switchable_client, db_session, user_conn):
    root = _work(user_conn, "20261001_090000_EMP001_TrussAssessment", {"a.bdf": b"HHIDRMC" + b"x" * 10})
    a = _analysis(db_session, program="TrussAssessment", input_info={"bdf": str(root / "a.bdf")})
    files = switchable_client.get(f"/api/admin/projects/{a.id}/files").json()["files"]
    assert files[0]["drm"] is True


def test_files_ignores_paths_outside_user_connection(switchable_client, db_session, user_conn, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    a = _analysis(db_session, input_info={"x": str(outside), "y": "../../etc/passwd"})
    body = switchable_client.get(f"/api/admin/projects/{a.id}/files").json()
    assert body["files"] == [] and body["folders"] == []


# ── LogBook 보내기 ────────────────────────────────────────────────────────────

class FakeLogbook:
    def __init__(self, drm_paths=(), finish_status=200, begin_status=201, blocked=None, sender="ADMIN001",
                 begin_detail="sender_not_admin", echo_access=False):
        self.calls = []
        self.echo_access = echo_access   # LogBook 82 를 아는 LogBook 은 begin 응답에 access 를 돌려준다
        self.sender = sender
        self.begin_detail = begin_detail
        self.chunks: dict[str, bytes] = {}
        self.drm_paths = set(drm_paths)
        self.finish_status = finish_status
        self.begin_status = begin_status
        self.blocked = blocked or []
        self.cancelled = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.calls.append((request.method, url.path, q))
        assert request.headers.get("X-HiTESS-Integration") == SECRET
        assert q.get("as") == self.sender
        if request.method == "POST" and url.path == "/api/integration/uploads":
            if self.begin_status != 201:
                return httpx.Response(self.begin_status, json={"detail": self.begin_detail})
            self.begin_body = json.loads(request.content)
            body = {"key": "20261013-1-abcd", "state": "uploading"}
            if self.echo_access:
                body["access"] = self.begin_body.get("access", "normal")
            return httpx.Response(201, json=body)
        if request.method == "PUT" and url.path.endswith("/chunk"):
            path = q["path"]
            if path in self.drm_paths:
                return httpx.Response(422, json={"detail": "drm_encrypted"})
            assert int(q["offset"]) == len(self.chunks.get(path, b""))
            self.chunks[path] = self.chunks.get(path, b"") + request.content
            return httpx.Response(200, json={"size": len(self.chunks[path])})
        if request.method == "POST" and url.path.endswith("/finish"):
            self.finish_body = json.loads(request.content)
            if self.finish_status != 200:
                return httpx.Response(self.finish_status, json={"detail": "storage_unreachable"})
            return httpx.Response(200, json={"key": "20261013-1-abcd", "state": "staged",
                                             "blocked": self.blocked, "deferred": 0})
        if request.method == "DELETE":
            self.cancelled = True
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not_found"})


@pytest.fixture()
def fake_lb(monkeypatch):
    def _install(**kw):
        fake = FakeLogbook(**kw)
        monkeypatch.setattr(svc, "_http_transport", httpx.MockTransport(fake))
        return fake
    return _install


def _paths(client, aid):
    return [f["path"] for f in client.get(f"/api/admin/projects/{aid}/files").json()["files"]]


def test_export_sends_files_and_records(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake = fake_lb()
    a = _gmu(db_session, user_conn)
    paths = _paths(switchable_client, a.id)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook",
                               json={"paths": paths, "note": "좋은 권상 모델"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "staged" and body["file_count"] == 3 and body["key"] == "20261013-1-abcd"
    folder = "20261001_090000_EMP001_GroupModuleUnit"
    assert fake.chunks[f"{folder}/9999_m01.bdf"].startswith(b"SOL 101")
    assert fake.chunks[f"{folder}/sub/extra.f06"] == b"F06"
    assert fake.begin_body["name"] == f"WB #{a.id} · GroupModuleUnit · EMP001"
    assert fake.begin_body["origin"]["owner"] == "EMP001" and fake.begin_body["origin"]["note"] == "좋은 권상 모델"
    assert fake.begin_body["via"] == "all_projects"
    assert {f["rel_path"]: f["size"] for f in fake.finish_body["files"]}[f"{folder}/step1.json"] == 2

    row = db_session.query(models.LogbookExport).one()
    assert row.sent_by == "ADMIN001" and row.batch_key == "20261013-1-abcd" and row.file_count == 3
    listing = switchable_client.get("/api/admin/projects").json()["items"][0]
    assert listing["logbook"]["count"] == 1
    assert switchable_client.get(f"/api/admin/projects/{a.id}/files").json()["exports"][0]["state"] == "staged"


def test_export_large_file_in_chunks(switchable_client, db_session, user_conn, enabled, fake_lb, monkeypatch):
    monkeypatch.setattr(svc, "CHUNK_SIZE", 4)
    fake = fake_lb()
    root = _work(user_conn, "20261001_090000_EMP001_TrussAssessment", {"big.bdf": b"0123456789", "empty.txt": b""})
    a = _analysis(db_session, program="TrussAssessment", input_info={"bdf": str(root / "big.bdf")})
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    folder = "20261001_090000_EMP001_TrussAssessment"
    assert fake.chunks[f"{folder}/big.bdf"] == b"0123456789"
    assert fake.chunks[f"{folder}/empty.txt"] == b""
    assert sorted(f["size"] for f in fake.finish_body["files"]) == [0, 10]


def test_export_drm_file_reported_as_rejected(switchable_client, db_session, user_conn, enabled, fake_lb):
    folder = "20261001_090000_EMP001_GroupModuleUnit"
    fake = fake_lb(drm_paths={f"{folder}/step1.json"})
    a = _gmu(db_session, user_conn)
    body = switchable_client.post(f"/api/admin/projects/{a.id}/logbook",
                                  json={"paths": _paths(switchable_client, a.id)}).json()
    assert body["file_count"] == 2
    assert body["rejected"] == [{"rel_path": f"{folder}/step1.json", "reason": "drm"}]
    assert fake.finish_body["rejected"] == body["rejected"]


def test_export_rejects_path_outside_work_folder(switchable_client, db_session, user_conn, enabled, fake_lb,
                                                 tmp_path):
    fake_lb()
    a = _gmu(db_session, user_conn)
    other = _work(user_conn, "20261001_090000_EMP009_Other", {"x.bdf": b"x"})
    for bad in (str(other / "x.bdf"), str(tmp_path / "nope.txt"),
                str(user_conn / "20261001_090000_EMP001_GroupModuleUnit" / ".." / "20261001_090000_EMP009_Other" / "x.bdf")):
        r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": [bad]})
        assert r.status_code == 422, bad
    assert db_session.query(models.LogbookExport).count() == 0


def test_export_requires_admin(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb()
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    assert switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": ["x"]}).status_code == 403


def test_export_disabled_without_secret(switchable_client, db_session, user_conn, monkeypatch):
    monkeypatch.delenv("LOGBOOK_INTEGRATION_SECRET", raising=False)
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 503 and "꺼져" in r.json()["detail"]
    assert db_session.query(models.LogbookExport).one().state == "failed"


def test_export_logbook_error_cancels_batch(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake = fake_lb(finish_status=503)
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 502 and "공유 폴더" in r.json()["detail"]
    assert fake.cancelled is True
    row = db_session.query(models.LogbookExport).one()
    assert row.state == "failed" and "공유 폴더" in row.error


def test_export_sender_not_admin_message(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb(begin_status=403)
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 502 and "관리자로 확인하지 못했습니다" in r.json()["detail"]


def test_export_unreachable_logbook(switchable_client, db_session, user_conn, enabled, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("refused", request=request)
    monkeypatch.setattr(svc, "_http_transport", httpx.MockTransport(boom))
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 502 and "연결할 수 없습니다" in r.json()["detail"]


def test_export_blocked_duplicates_returned(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb(blocked=[{"name": "9999_m01.bdf", "same_as": "E-0001"}])
    a = _gmu(db_session, user_conn)
    body = switchable_client.post(f"/api/admin/projects/{a.id}/logbook",
                                  json={"paths": _paths(switchable_client, a.id)}).json()
    assert body["blocked"] == [{"name": "9999_m01.bdf", "same_as": "E-0001"}]
    assert db_session.query(models.LogbookExport).one().blocked == body["blocked"]


# ── Hi-TESS Core 1단계: 해석 여권 함께 보내기(LOGBOOK_SEND_PASSPORT) ─────────────────

def test_export_without_passport_key_sends_same_origin(switchable_client, db_session, user_conn, enabled, fake_lb,
                                                       monkeypatch):
    monkeypatch.delenv("LOGBOOK_SEND_PASSPORT", raising=False)
    fake = fake_lb()
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    assert set(fake.begin_body["origin"]) == {"analysis_id", "owner", "program", "project", "created_at", "note"}


def test_export_with_passport_key_adds_verified_artifacts(switchable_client, db_session, user_conn, enabled, fake_lb,
                                                          monkeypatch):
    import hashlib
    monkeypatch.setenv("LOGBOOK_SEND_PASSPORT", "1")
    fake = fake_lb()
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    arts = {x["name"]: x for x in fake.begin_body["origin"]["passport"]["artifacts"]}
    bdf = b"SOL 101\nCEND\nBEGIN BULK\nENDDATA\n"
    assert arts["9999_m01.bdf"]["sha256"] == hashlib.sha256(bdf).hexdigest()
    assert arts["9999_m01.bdf"]["size"] == len(bdf) and arts["9999_m01.bdf"]["role"]


def test_export_passport_failure_still_sends(switchable_client, db_session, user_conn, enabled, fake_lb, monkeypatch):
    from app.services import analysis_passport
    monkeypatch.setenv("LOGBOOK_SEND_PASSPORT", "1")
    monkeypatch.setattr(analysis_passport, "build_analysis_passport",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    fake = fake_lb()
    a = _gmu(db_session, user_conn)
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": _paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    assert "passport" not in fake.begin_body["origin"]


# ── Windows 예약 이름 파일(nul 등) — 145(Python 3.13+)에서 목록 전체가 500 이던 문제 ─────────────

def test_files_skip_windows_reserved_names(switchable_client, db_session, user_conn, monkeypatch):
    a = _gmu(db_session, user_conn)
    real_walk = svc.os.walk

    def walk_with_nul(top, *args, **kwargs):
        for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
            yield dirpath, dirnames, filenames + ["nul", "CON.txt"]

    monkeypatch.setattr(svc.os, "walk", walk_with_nul)
    r = switchable_client.get(f"/api/admin/projects/{a.id}/files")
    assert r.status_code == 200, r.text
    names = {f["rel"].split("/")[-1] for f in r.json()["files"]}
    assert "9999_m01.bdf" in names and "nul" not in names and "CON.txt" not in names


def test_files_one_bad_path_does_not_fail_listing(switchable_client, db_session, user_conn, monkeypatch):
    a = _gmu(db_session, user_conn)
    real_relpath = svc.os.path.relpath

    def relpath(path, start=None):
        if path.endswith("step1.json"):
            raise ValueError("path is on mount")
        return real_relpath(path, start)

    monkeypatch.setattr(svc.os.path, "relpath", relpath)
    r = switchable_client.get(f"/api/admin/projects/{a.id}/files")
    assert r.status_code == 200, r.text
    rels = [f["rel"] for f in r.json()["files"]]
    assert "9999_m01.bdf" in rels and not any(x.endswith("step1.json") for x in rels)


def test_export_gmu_adds_lifting_files_automatically(switchable_client, db_session, user_conn, enabled, fake_lb):
    """LogBook 49 — 권상 해석은 Wire 모델(_lifting.bdf)·권상 위치 JSON 을 고르지 않아도 함께 보낸다."""
    fake = fake_lb()
    parent = _gmu(db_session, user_conn)
    _work(user_conn, "20261001_090000_EMP001_GroupModuleUnit", {"9999_m01_posture.json": b"{}"})
    child_root = _work(user_conn, "20261001_100000_EMP001_UnitStructural", {
        "9999_m01_lifting.bdf": b"SOL 101\nCEND\nTITLE = HiTessWorkBench Lifting Analysis\n",
        "9999_m01_lifting_meta.json": b"{}",
        "9999_m01_lifting.f06": b"F06",
        "lifting_reviews/53f6aaee/03_9999_m01_lifting.bdf": b"review",        # Studio 검토 중간본 — 자동으로 넣지 않는다
        "lifting_reviews/53f6aaee/04_9999_m01_lifting_meta.json": b"{}",
    })
    _analysis(db_session, program="UnitStructuralAnalysis", created_at=datetime(2026, 10, 1, 10),
              input_info={"parent_analysis_id": parent.id},
              result_info={"liftingBdf": str(child_root / "9999_m01_lifting.bdf")})
    model = next(p for p in _paths(switchable_client, parent.id) if p.endswith("9999_m01.bdf"))
    r = switchable_client.post(f"/api/admin/projects/{parent.id}/logbook", json={"paths": [model]})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["auto_added"]) == ["9999_m01_lifting.bdf", "9999_m01_lifting_meta.json", "9999_m01_posture.json"]
    assert set(fake.chunks) == {"20261001_090000_EMP001_GroupModuleUnit/9999_m01.bdf",
                                "20261001_090000_EMP001_GroupModuleUnit/9999_m01_posture.json",
                                "20261001_100000_EMP001_UnitStructural/9999_m01_lifting.bdf",
                                "20261001_100000_EMP001_UnitStructural/9999_m01_lifting_meta.json"}

    # 이미 골랐으면 두 번 넣지 않는다
    fake_lb()
    wire = next(p for p in _paths(switchable_client, parent.id) if p.endswith("_lifting.bdf"))
    r = switchable_client.post(f"/api/admin/projects/{parent.id}/logbook", json={"paths": [model, wire]})
    assert "9999_m01_lifting.bdf" not in r.json()["auto_added"]


def test_export_non_lifting_program_adds_nothing(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb()
    root = _work(user_conn, "20261001_090000_EMP001_TrussAssessment", {"t.bdf": b"x", "x_lifting.bdf": b"y"})
    a = _analysis(db_session, program="TrussAssessment", input_info={"bdf": str(root / "t.bdf")})
    model = next(p for p in _paths(switchable_client, a.id) if p.endswith("t.bdf"))
    r = switchable_client.post(f"/api/admin/projects/{a.id}/logbook", json={"paths": [model]})
    assert r.status_code == 200 and r.json()["auto_added"] == [] and r.json()["file_count"] == 1


def test_files_recommend_lifting_result_set(switchable_client, db_session, user_conn):
    """2026-11-06 — 권상 해석 목록은 Wire 모델 + 구조 해석 결과 세트(결과 JSON·F06·해석에 쓴 모델 JSON)를 권한다."""
    parent = _gmu(db_session, user_conn)
    _work(user_conn, "20261001_090000_EMP001_GroupModuleUnit", {
        "9999_M01.json": b"{}",                              # 원본 모델 JSON — 편집본이 있으면 권하지 않는다
        "9999_M01_edited.json": b"{}",
        "9999_M01_lifting.bdf": b"SOL 101\n",
        "9999_M01_lifting_meta.json": b"{}",
        "9999_M01_posture.json": b"{}",
        "9999_M01_lifting_nastranResult.json": b"{}",
        "9999_m01_lifting.f06": b"F06",                      # Nastran 은 소문자로 쓴다
        "9999_m01_lifting.op2": b"OP2",                      # 읽는 곳이 없어 권하지 않는다
        "lifting_reviews/53f6aaee/9999_M01_lifting_nastranResult.json": b"{}",  # 중간본 — 권하지 않는다
    })
    r = switchable_client.get(f"/api/admin/projects/{parent.id}/files")
    assert r.status_code == 200, r.text
    rec = r.json()["liftingSet"]
    names = lambda paths: sorted(p.replace("\\", "/").rsplit("/", 1)[-1] for p in paths)
    assert names(rec["wire"]) == ["9999_M01_lifting.bdf", "9999_M01_lifting_meta.json", "9999_M01_posture.json"]
    assert names(rec["result"]) == ["9999_M01_edited.json", "9999_M01_lifting_nastranResult.json", "9999_m01_lifting.f06"]
    assert rec["missing"] == []


def test_files_lifting_set_reports_missing_result(switchable_client, db_session, user_conn):
    parent = _gmu(db_session, user_conn)
    _work(user_conn, "20261001_090000_EMP001_GroupModuleUnit", {"9999_m01_lifting.bdf": b"SOL 101\n"})
    rec = switchable_client.get(f"/api/admin/projects/{parent.id}/files").json()["liftingSet"]
    assert rec["result"] == [] and rec["missing"] == ["구조 해석 결과 JSON 없음"]


def test_files_lifting_set_falls_back_to_original_model_json(switchable_client, db_session, user_conn):
    parent = _gmu(db_session, user_conn)
    _work(user_conn, "20261001_090000_EMP001_GroupModuleUnit", {
        "9999_m01.json": b"{}", "9999_m01_lifting_nastranResult.json": b"{}",
    })
    rec = switchable_client.get(f"/api/admin/projects/{parent.id}/files").json()["liftingSet"]
    assert sorted(p.replace("\\", "/").rsplit("/", 1)[-1] for p in rec["result"]) == [
        "9999_m01.json", "9999_m01_lifting_nastranResult.json"]
    assert rec["missing"] == ["9999_m01_lifting_nastranResult.json 의 F06 없음"]


def test_files_non_lifting_program_has_no_lifting_set(switchable_client, db_session, user_conn):
    root = _work(user_conn, "20261001_090000_EMP001_TrussAssessment", {"t.bdf": b"x"})
    a = _analysis(db_session, program="TrussAssessment", input_info={"bdf": str(root / "t.bdf")})
    assert "liftingSet" not in switchable_client.get(f"/api/admin/projects/{a.id}/files").json()


def test_files_lifting_set_warns_model_changed_after_result_and_drm(switchable_client, db_session, user_conn):
    import os as _os
    parent = _gmu(db_session, user_conn)
    root = _work(user_conn, "20261001_090000_EMP001_GroupModuleUnit", {
        "9999_m01_lifting_nastranResult.json": b"{}", "9999_m01_edited.json": b"{}", "9999_m01_lifting.f06": b"F06",
    })
    t = _os.path.getmtime(root / "9999_m01_lifting_nastranResult.json")
    _os.utime(root / "9999_m01_edited.json", (t + 60, t + 60))     # 해석 뒤 편집본만 새로 씀
    rec = switchable_client.get(f"/api/admin/projects/{parent.id}/files").json()["liftingSet"]
    assert any("구조 해석 뒤에 바뀜" in m for m in rec["missing"])

    drm_root = _work(user_conn, "20261002_090000_EMP001_GroupModuleUnit", {
        "8888_m01_lifting.bdf": b"SOL 101\n", "8888_m01_lifting_nastranResult.json": svc.DRM_MAGIC + b"x",
    })
    a = _analysis(db_session, input_info={"bdf_model": str(drm_root / "8888_m01_lifting.bdf")})
    rec = switchable_client.get(f"/api/admin/projects/{a.id}/files").json()["liftingSet"]
    assert rec["missing"] == ["8888_m01_lifting_nastranResult.json 이 DRM 으로 암호화됨"]


# ── 여러 건 보내기 (2026-11-06) ────────────────────────────────────────────────

def _lifting_run(db, base, folder, stem, *, created, result=True, hull=None):
    files = {f"{stem}.bdf": b"SOL 101\nCEND\nBEGIN BULK\nENDDATA\n", f"{stem}_lifting.bdf": b"SOL 101\n",
             f"{stem}_lifting_meta.json": b"{}", f"{stem}_posture.json": b"{}"}
    if result:
        files.update({f"{stem}_lifting_nastranResult.json": b"{}", f"{stem}.json": b"{}", f"{stem.lower()}_lifting.f06": b"F06"})
    root = _work(base, folder, files)
    info = {"bdf_model": str(root / f"{stem}.bdf")}
    if hull:
        info["hull_no"] = hull
    return _analysis(db, input_info=info, created_at=created)


def test_bulk_plan_picks_set_and_marks_older_runs(switchable_client, db_session, user_conn):
    old = _lifting_run(db_session, user_conn, "20261001_090000_EMP001_GroupModuleUnit", "3496_m04", created=datetime(2026, 10, 1))
    new = _lifting_run(db_session, user_conn, "20261002_090000_EMP001_GroupModuleUnit", "3496_m04", created=datetime(2026, 10, 2))
    bare = _lifting_run(db_session, user_conn, "20261003_090000_EMP001_GroupModuleUnit", "M05", created=datetime(2026, 10, 3),
                        result=False, hull="3542")
    truss = _analysis(db_session, program="TrussAssessment")
    r = switchable_client.post("/api/admin/projects/logbook/plan", json={"ids": [old.id, new.id, bare.id, truss.id, 999999]})
    assert r.status_code == 200, r.text
    items = {it["id"]: it for it in r.json()["items"]}
    n = items[new.id]
    assert n["ok"] and n["hasResult"] and "olderRunOf" not in n
    assert sorted(f["path"].replace("\\", "/").rsplit("/", 1)[-1] for f in n["files"]) == sorted([
        "3496_m04.bdf", "3496_m04_lifting.bdf", "3496_m04_lifting_meta.json", "3496_m04_posture.json",
        "3496_m04_lifting_nastranResult.json", "3496_m04_lifting.f06", "3496_m04.json"])
    assert n["title"] == f"3496_m04 권상 · WB #{new.id}"          # 모델 이름이 이미 호선으로 시작하면 덧붙이지 않는다
    assert items[old.id]["olderRunOf"] == new.id
    b = items[bare.id]
    assert b["ok"] and not b["hasResult"] and b["title"] == f"3542 M05 권상 · WB #{bare.id}"
    assert "구조 해석 결과 JSON 없음" in b["warnings"]
    assert items[truss.id]["reason"] == "권상 해석이 아닙니다"
    assert not items[999999]["ok"]


def test_bulk_plan_rejects_expired_and_requires_admin(switchable_client, db_session, user_conn):
    gone = _analysis(db_session, input_info={"bdf_model": str(user_conn / "20260901_090000_EMP001_GroupModuleUnit" / "x.bdf")})
    item = switchable_client.post("/api/admin/projects/logbook/plan", json={"ids": [gone.id]}).json()["items"][0]
    assert item["reason"] == "파일 보관 기간이 지났습니다"
    assert switchable_client.post("/api/admin/projects/logbook/plan", json={"ids": list(range(1, 60))}).status_code == 422


def test_list_filter_unsent(switchable_client, db_session, user_conn):
    sent = _gmu(db_session, user_conn)
    failed = _analysis(db_session, project="실패만")
    fresh = _analysis(db_session, project="안 보냄")
    db_session.add_all([models.LogbookExport(analysis_id=sent.id, sent_by="ADMIN", title="t", state="staged", created_at=datetime.now()),
                        models.LogbookExport(analysis_id=failed.id, sent_by="ADMIN", title="t", state="failed", created_at=datetime.now())])
    db_session.commit()
    ids = {it["id"] for it in switchable_client.get("/api/admin/projects?logbook=unsent&limit=200").json()["items"]}
    assert fresh.id in ids and failed.id in ids and sent.id not in ids


def test_bulk_plan_same_name_other_user_is_not_older_run(switchable_client, db_session, user_conn):
    """다른 사용자·호선이 같은 이름의 BDF(M05.bdf)를 써도 같은 모델의 옛 실행으로 묶지 않는다."""
    a = _lifting_run(db_session, user_conn, "20261004_090000_EMP001_GroupModuleUnit", "M05", created=datetime(2026, 10, 4), hull="3542")
    b_root = _work(user_conn, "20261005_090000_EMP002_GroupModuleUnit", {
        "M05.bdf": b"SOL 101\n", "M05_lifting.bdf": b"SOL 101\n", "M05_lifting_meta.json": b"{}"})
    b = _analysis(db_session, eid="EMP002", input_info={"bdf_model": str(b_root / "M05.bdf"), "hull_no": "3600"},
                  created_at=datetime(2026, 10, 5))
    items = switchable_client.post("/api/admin/projects/logbook/plan", json={"ids": [a.id, b.id]}).json()["items"]
    assert all(it["ok"] and "olderRunOf" not in it for it in items)


def test_bulk_plan_sends_model_without_wire_and_keeps_wire_run(switchable_client, db_session, user_conn):
    """Wire 모델이 없는(구조 해석 전) 기록도 원본 모델만 보낸다. 같은 모델이면 더 최근이어도 Wire 있는 실행을 남긴다."""
    wire = _lifting_run(db_session, user_conn, "20261006_090000_EMP001_GroupModuleUnit", "3600_m01", created=datetime(2026, 10, 6))
    root = _work(user_conn, "20261007_090000_EMP001_GroupModuleUnit", {"3600_m01.bdf": b"SOL 101\n", "step1.json": b"{}"})
    bare = _analysis(db_session, input_info={"bdf_model": str(root / "3600_m01.bdf")}, created_at=datetime(2026, 10, 7))
    items = {it["id"]: it for it in switchable_client.post(
        "/api/admin/projects/logbook/plan", json={"ids": [wire.id, bare.id]}).json()["items"]}
    b = items[bare.id]
    assert b["ok"] and b["hasWire"] is False and b["title"] == f"3600_m01 권상(Wire 없음) · WB #{bare.id}"
    assert [f["path"].replace("\\", "/").rsplit("/", 1)[-1] for f in b["files"]] == ["3600_m01.bdf"]
    assert b["olderRunOf"] == wire.id and "olderRunOf" not in items[wire.id]
    assert items[wire.id]["hasWire"] is True


def test_program_users_distinct_per_program(switchable_client, db_session, user_conn):
    _analysis(db_session, eid="emp001", program="TrussAssessment")
    _analysis(db_session, eid="EMP001", program="TrussAssessment")
    _analysis(db_session, eid="EMP002", program="TrussAssessment")
    _analysis(db_session, eid="EMP003", program="GroupModuleUnit")
    rows = switchable_client.get("/api/admin/projects/program-users").json()["rows"]
    truss = {r["employee_id"]: r["runs"] for r in rows if r["program_name"] == "TrussAssessment"}
    assert truss == {"EMP001": 2, "EMP002": 1}
    assert {r["employee_id"] for r in rows if r["program_name"] == "GroupModuleUnit"} == {"EMP003"}


def test_program_users_requires_admin(switchable_client):
    switchable_client.as_user()
    assert switchable_client.get("/api/admin/projects/program-users").status_code == 403


def test_files_and_bulk_plan_flag_unreviewed_model_builder_bdf(switchable_client, db_session, user_conn):
    """MB 계획서 6단계 — 검토 안 된 Model Builder BDF 는 파일 목록에 mbReview, 여러 건 계획에 경고(막지 않음)."""
    root = _work(user_conn, "20261008_090000_EMP001_GroupModuleUnit", {
        "3700_m01.bdf": b"$ HiTessModelBuilder: HullNo=3700\n$ HiTessModelBuilder: Review=REQUIRED Items=7\nSOL 101\nCEND\n",
        "other.bdf": b"$ HiTessModelBuilder: Review=NONE Items=0\nSOL 101\n",
        "broken.bdf": b"$ HiTessModelBuilder: Review=NONE Items=0 Defects=3\nSOL 101\n",
    })
    a = _analysis(db_session, input_info={"bdf_model": str(root / "3700_m01.bdf")}, created_at=datetime(2026, 10, 8))
    files = {f["rel"]: f for f in switchable_client.get(f"/api/admin/projects/{a.id}/files").json()["files"]}
    assert files["3700_m01.bdf"]["mbReview"] == {"status": "REQUIRED", "items": 7, "defects": 0}
    assert "mbReview" not in files["other.bdf"] and "mbDefects" not in files["other.bdf"]
    # 승인할 것은 없고 결함만 있는 모델(D13) — 결함 칸만
    assert "mbReview" not in files["broken.bdf"] and files["broken.bdf"]["mbDefects"] == 3
    item = switchable_client.post("/api/admin/projects/logbook/plan", json={"ids": [a.id]}).json()["items"][0]
    assert item["ok"]
    assert any("검증 안 된 Model Builder 모델" in w and "7건" in w for w in item["warnings"])


# ── My Projects 내 해석 보내기(LogBook 65, `/api/analysis/{id}/logbook*`) ─────────────────

def _my_paths(client, aid):
    return [f["path"] for f in client.get(f"/api/analysis/{aid}/logbook/files").json()["files"]]


def test_owner_lists_and_sends_own_analysis(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake = fake_lb(sender="EMP001")
    a = _gmu(db_session, user_conn)                       # 주인 EMP001
    switchable_client.as_user()
    listing = switchable_client.get(f"/api/analysis/{a.id}/logbook/files").json()
    assert listing["canSend"] is True and listing["blockedReason"] is None and len(listing["files"]) == 3
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook", json={"paths": _my_paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    assert fake.begin_body["origin"]["owner"] == "EMP001" and fake.begin_body["via"] == "my_projects"
    row = db_session.query(models.LogbookExport).one()
    assert row.sent_by == "EMP001" and row.state == "staged"
    # 관리자 All Projects 에도 같은 이력으로 보인다
    switchable_client.as_admin()
    assert switchable_client.get(f"/api/admin/projects/{a.id}/files").json()["exports"][0]["sent_by"] == "EMP001"


def test_owner_cannot_touch_others_analysis(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb(sender="EMP001")
    other = _analysis(db_session, eid="EMP002")
    switchable_client.as_user()
    assert switchable_client.get(f"/api/analysis/{other.id}/logbook/files").status_code == 403
    assert switchable_client.post(f"/api/analysis/{other.id}/logbook", json={"paths": ["x"]}).status_code == 403
    # 관리자도 이 경로로는 남의 해석을 보내지 않는다(All Projects 에서)
    switchable_client.as_admin()
    assert switchable_client.post(f"/api/analysis/{other.id}/logbook", json={"paths": ["x"]}).status_code == 403
    assert db_session.query(models.LogbookExport).count() == 0


def test_owner_send_success_only(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake_lb(sender="EMP001")
    root = _work(user_conn, "20261001_090000_EMP001_TrussAssessment", {"m.bdf": b"x"})
    a = _analysis(db_session, program="TrussAssessment", status="Failed", input_info={"bdf": str(root / "m.bdf")})
    switchable_client.as_user()
    listing = switchable_client.get(f"/api/analysis/{a.id}/logbook/files").json()
    assert listing["canSend"] is False and "성공한 해석만" in listing["blockedReason"]
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook", json={"paths": [str(root / "m.bdf")]})
    assert r.status_code == 422 and "성공한 해석만" in r.json()["detail"]
    assert db_session.query(models.LogbookExport).count() == 0


def test_owner_send_switch_off(switchable_client, db_session, user_conn, enabled, fake_lb, monkeypatch):
    monkeypatch.setenv("LOGBOOK_OWNER_SEND", "0")
    fake_lb(sender="EMP001")
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    assert switchable_client.get(f"/api/analysis/{a.id}/logbook/files").json()["canSend"] is False
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook", json={"paths": _my_paths(switchable_client, a.id)})
    assert r.status_code == 503


def test_owner_send_old_logbook_message(switchable_client, db_session, user_conn, enabled, fake_lb):
    """옛 LogBook(65 이전)은 비관리자에게 sender_not_admin — '아직 지원하지 않음'으로 알린다."""
    fake_lb(sender="EMP001", begin_status=403)
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook", json={"paths": _my_paths(switchable_client, a.id)})
    assert r.status_code == 502 and "아직 이 기능" in r.json()["detail"]
    assert db_session.query(models.LogbookExport).one().state == "failed"


# ── LogBook 82 '나만 보기' ─────────────────────────────────────────────────────

def test_owner_only_sent_when_logbook_supports_it(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake = fake_lb(sender="EMP001", echo_access=True)
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook",
                               json={"paths": _my_paths(switchable_client, a.id), "owner_only": True})
    assert r.status_code == 200, r.text
    assert fake.begin_body["access"] == "owner_only" and r.json()["access"] == "owner_only"
    assert fake.chunks and not fake.cancelled


def test_owner_only_old_logbook_sends_nothing(switchable_client, db_session, user_conn, enabled, fake_lb):
    """82 를 모르는 LogBook 은 access 를 돌려주지 않는다 — 파일을 하나도 올리지 않고 묶음을 지운다(조용한 공개 방지)."""
    fake = fake_lb(sender="EMP001", echo_access=False)
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook",
                               json={"paths": _my_paths(switchable_client, a.id), "owner_only": True})
    assert r.status_code == 409 and "나만 보기" in r.json()["detail"]
    assert fake.cancelled and not fake.chunks
    assert db_session.query(models.LogbookExport).one().state == "failed"


def test_owner_only_off_sends_no_access_field(switchable_client, db_session, user_conn, enabled, fake_lb):
    fake = fake_lb(sender="EMP001")
    a = _gmu(db_session, user_conn)
    switchable_client.as_user()
    r = switchable_client.post(f"/api/analysis/{a.id}/logbook", json={"paths": _my_paths(switchable_client, a.id)})
    assert r.status_code == 200, r.text
    assert "access" not in fake.begin_body and r.json()["access"] == "default"


def test_history_marks_logbook_sent(switchable_client, db_session, user_conn, enabled, fake_lb):
    """LogBook 82 — My Projects 목록에 'LogBook 보관됨'(logbook_sent_at). 실패한 시도는 표시하지 않는다."""
    fake_lb(sender="EMP001")
    sent = _gmu(db_session, user_conn)
    failed_only = _analysis(db_session)
    db_session.add(models.LogbookExport(analysis_id=failed_only.id, sent_by="EMP001", state="failed"))
    by_admin = _analysis(db_session)      # 관리자가 All Projects 에서 보낸 것 — 본인 보관함에 없으니 표시 안 함
    db_session.add(models.LogbookExport(analysis_id=by_admin.id, sent_by="ADMIN001", state="staged"))
    db_session.commit()
    switchable_client.as_user()
    assert switchable_client.post(f"/api/analysis/{sent.id}/logbook",
                                  json={"paths": _my_paths(switchable_client, sent.id)}).status_code == 200
    items = {it["id"]: it for it in switchable_client.get("/api/analysis/history/EMP001").json()["items"]}
    assert items[sent.id]["logbook_sent_at"]
    assert items[failed_only.id]["logbook_sent_at"] is None
    assert items[by_admin.id]["logbook_sent_at"] is None
