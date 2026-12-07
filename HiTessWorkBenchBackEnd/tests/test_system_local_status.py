"""계획 81 — 서버 콘솔용 /api/system/local-status: 이 PC 에서 온 요청만, 건수만."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.routers import system


def _req(host):
    return SimpleNamespace(client=SimpleNamespace(host=host) if host else None)


def test_counts_running_and_pending_only(monkeypatch):
    jobs = [{"status": "Running", "employee_id": "A1"}, {"status": "Pending"}, {"status": "Pending"},
            {"status": "Success"}]
    monkeypatch.setattr(system.job_status_store, "get_all_values", lambda: jobs)

    assert system.get_local_status(_req("127.0.0.1")) == {"running": 1, "pending": 2}
    assert system.get_local_status(_req("::1")) == {"running": 1, "pending": 2}


@pytest.mark.parametrize("host", ["10.14.42.200", "10.14.42.145", "", "testclient"])
def test_other_hosts_are_refused(host):
    with pytest.raises(HTTPException) as err:
        system.get_local_status(_req(host))
    assert err.value.status_code == 403


def test_route_needs_no_login_but_refuses_remote():
    app = FastAPI()
    app.include_router(system.router)
    # 로그인 의존성을 덮지 않았는데 401 이 아니라 403(주소로 거름)
    response = TestClient(app).get("/api/system/local-status")
    assert response.status_code == 403
