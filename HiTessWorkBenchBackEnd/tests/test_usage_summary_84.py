"""LogBook 저장소 계획 84 — Hi-TESS 통합 사용 통계의 WorkBench 합계(/api/system/usage-summary)."""
import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import models
from app.routers import system
from app.services.usage_summary_service import summary


def _user(db, eid, dept, dev=False):
    db.add(models.User(employee_id=eid, name=f"이름{eid}", company="HHI", department=dept, is_active=True, is_developer=dev))


def _run(db, eid, day, program="TrussAssessment", status="Success", secs=60, source="Workbench"):
    start = datetime(day.year, day.month, day.day, 10, 0, 0)
    db.add(models.Analysis(employee_id=eid, program_name=program, status=status, job_status=status, source=source,
                           created_at=start, started_at=start, finished_at=start.replace(minute=secs // 60),
                           input_info={"project": "비밀"}, result_info={}))


def _sess(db, eid, day, version="1.8.5", active=600, pages=None):
    db.add(models.AccessSession(employee_id=eid, started_at=datetime(day.year, day.month, day.day, 9), last_seen_at=datetime(day.year, day.month, day.day, 10),
                                app_version=version, active_seconds=active, online_seconds=active, ip="10.0.0.1", hostname="PC-비밀",
                                page_seconds=pages or {"Dashboard": 300}))


def test_summary_counts_and_hides_people(db_session):
    db = db_session
    for i in range(3):
        _user(db, f"A{i}", "구조시스템연구실")
    _user(db, "B0", "선장설계부")
    _user(db, "DEV", "구조시스템연구실", dev=True)
    today = date(2026, 12, 8)
    for i in range(3):
        _sess(db, f"a{i}", today)                       # 소문자 사번도 같은 사람
        _run(db, f"A{i}", today)
    _run(db, "A0", today, status="Failed")
    _run(db, "A0", today, source="WorkbenchSample")     # 샘플은 빼고
    _run(db, "DEV", today)                              # 개발자도 뺀다
    _sess(db, "DEV", today)
    _sess(db, "B0", date(2026, 12, 1), version="1.8.4")
    _sess(db, "A0", date(2026, 11, 20))
    db.add(models.ActivityLog(employee_id="A1", action_type="CLIENT_ERROR", created_at=datetime(2026, 12, 7, 9)))
    db.commit()

    s = summary(db, 90, today=today)
    assert s["active"] == {"d1": 3, "d7": 3, "d30": 4}
    assert s["since"] == "2026-11-20"
    truss = next(p for p in s["programs"] if p["program"] == "TrussAssessment")
    assert truss["runs"] == 4 and truss["failed"] == 1 and truss["users"] == 3 and truss["median_seconds"] == 60
    day = next(r for r in s["series"] if r["day"] == "2026-12-08")
    assert day == {"day": "2026-12-08", "active": 3, "runs": 4, "failed": 1}
    dec = next(m for m in s["months"] if m["month"] == "2026-12")
    assert dec == {"month": "2026-12", "active": 4, "new": 3, "returned": 1, "prev_active": 1}
    depts = {d["department"]: d for d in s["departments"]}
    assert depts["구조시스템연구실"]["users"] == 3 and "선장설계부" not in depts and depts["그 밖"]["users"] == 1
    assert {v["version"]: v["users"] for v in s["versions"]} == {"1.8.5": 3, "1.8.4": 1}
    assert s["client_errors"] == [{"day": "2026-12-07", "n": 1}]
    assert s["sessions"]["count"] == 5
    text = json.dumps(s, ensure_ascii=False)
    for secret in ("A0", "이름A0", "10.0.0.1", "PC-비밀", "비밀\"", "DEV"):
        assert secret not in text


def test_gap_month_future_and_null_source(db_session):
    db = db_session
    _user(db, "A0", "연구실")
    _sess(db, "A0", date(2026, 10, 5))
    _sess(db, "A0", date(2026, 12, 2))                  # 11월은 비어 있다 → 12월 재방문은 0
    _sess(db, "A0", date(2026, 12, 20))                 # 오늘 뒤의 행은 세지 않는다
    _run(db, "A0", date(2026, 12, 2), source=None)      # source 가 비어도 실행이다
    db.add(models.Analysis(employee_id="", program_name="X", status="Success", created_at=datetime(2026, 12, 2, 9)))
    db.commit()
    s = summary(db, 90, today=date(2026, 12, 8))
    dec = next(m for m in s["months"] if m["month"] == "2026-12")
    assert dec == {"month": "2026-12", "active": 1, "new": 0, "returned": 0, "prev_active": 0}
    assert s["sessions"]["count"] == 2 and [p["program"] for p in s["programs"]] == ["TrussAssessment"]


def _req(host):
    return SimpleNamespace(client=SimpleNamespace(host=host) if host else None)


@pytest.mark.parametrize("host", ["10.14.42.200", "10.14.42.145", "", "testclient"])
def test_usage_summary_refuses_other_hosts(host, db_session):
    with pytest.raises(HTTPException) as err:
        system.get_usage_summary(_req(host), 90, db_session)
    assert err.value.status_code == 403


def test_usage_summary_from_this_pc(db_session):
    body = system.get_usage_summary(_req("127.0.0.1"), 30, db_session)
    assert body["app"] == "workbench" and body["days"] == 30 and body["series"] == []
    with pytest.raises(HTTPException) as err:
        system.get_usage_summary(_req("127.0.0.1"), 0, db_session)
    assert err.value.status_code == 422
