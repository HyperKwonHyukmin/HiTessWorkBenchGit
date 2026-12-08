"""Hi-TESS 통합 사용 통계(LogBook 저장소 계획 84) — WorkBench 사용 합계.

메인 페이지 관리자 화면이 145 안(127.0.0.1)에서 `/api/system/usage-summary` 로 모아 간다.
사번, 이름, IP, 호스트 이름, 프로젝트 이름, 입력과 결과 정보는 내보내지 않는다(숫자만).

- 활성 사용자 = 그날 접속 세션을 시작했거나 해석을 실행한 사람(`access_sessions.started_at`, `analysis.created_at`).
- 제외 규칙은 사용량 리포트(`usage_report_service`)와 같다: 개발자(`is_developer`) 빼기, 샘플 실행(`WorkbenchSample`) 빼기,
  사번 대문자 정규화, 권상 App 세부 검토는 부모 App 한 줄로(`usage_rollup`).
- 부서는 사람이 MIN_DEPT_USERS 명 이상인 곳만 이름을 보이고 나머지는 '그 밖'(한 사람이 드러나지 않게).
- 클라이언트 오류는 `activity_logs`(30일 보관)라 30일까지만 센다.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, load_only

from app import models
from app.services import usage_rollup

MIN_DEPT_USERS = 3
OTHER_DEPT = "그 밖"
FAILED = {"Failed", "Error", "Interrupted"}


def _eid(value) -> str:
    return (value or "").strip().upper()


def _day(ts) -> date | None:
    if ts is None:
        return None
    if isinstance(ts, str):                 # SQLite 의 DATE() 는 글자로 돌려준다
        return date.fromisoformat(ts[:10])
    return ts.date() if isinstance(ts, datetime) else ts


def _prev_month(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    return f"{y - 1}-12" if mo == 1 else f"{y}-{mo - 1:02d}"


def _not_sample():
    # source 가 비어 있는 행도 실제 실행이다(NULL != 'x' 는 SQL 에서 참이 아니라 따로 받는다)
    return or_(models.Analysis.source.is_(None), models.Analysis.source != "WorkbenchSample")


def summary(db: Session, days: int = 90, today: date | None = None) -> dict:
    today = today or date.today()
    start_d = today - timedelta(days=days - 1)
    start = datetime(start_d.year, start_d.month, start_d.day)
    end = datetime(today.year, today.month, today.day) + timedelta(days=1)     # 오늘까지만(미래 시각의 행은 빼고)

    users = {_eid(u.employee_id): u for u in db.query(models.User).all() if u.employee_id}
    devs = {e for e, u in users.items() if u.is_developer}

    # 전체 기간의 활동 날짜(달마다 신규와 재방문을 세려고 기간과 상관없이 모두 읽는다: 날짜와 사번 두 칸만)
    act_days: dict[date, set] = defaultdict(set)
    S, A = models.AccessSession, models.Analysis
    pairs = (db.query(S.employee_id, func.date(S.started_at)).filter(S.started_at < end).distinct().all()
             + db.query(A.employee_id, func.date(A.created_at)).filter(A.created_at < end, _not_sample()).distinct().all())
    for eid, ts in pairs:
        e, d = _eid(eid), _day(ts)
        if e and d and e not in devs:
            act_days[d].add(e)
    first = min(act_days) if act_days else None

    def active_since(n: int) -> int:
        lo = today - timedelta(days=n - 1)
        return len({e for d, es in act_days.items() if lo <= d <= today for e in es})

    month_users: dict[str, set] = defaultdict(set)
    for d, es in act_days.items():
        month_users[d.strftime("%Y-%m")] |= es
    months, seen = [], set()
    for m in sorted(month_users):
        cur, prev = month_users[m], month_users.get(_prev_month(m), set())   # 바로 앞 달(비어 있던 달이면 0)
        months.append({"month": m, "active": len(cur), "new": len(cur - seen), "returned": len(cur & prev), "prev_active": len(prev)})
        seen |= cur

    # 해석 실행(기간 안)
    runs = (db.query(A).options(load_only(A.id, A.employee_id, A.program_name, A.status, A.job_status, A.created_at,
                                          A.started_at, A.finished_at, A.input_info))     # result_info 는 읽지 않는다
            .filter(A.created_at >= start, A.created_at < end, _not_sample()).all())
    runs = [a for a in runs if _eid(a.employee_id) and _eid(a.employee_id) not in devs]
    parents = usage_rollup.load_parent_programs(db, runs)
    day_runs: dict[date, dict] = defaultdict(lambda: {"runs": 0, "failed": 0})
    prog: dict[str, dict] = {}
    for a in runs:
        d = _day(a.created_at)
        failed = (a.status or "") in FAILED or (a.job_status or "") in FAILED
        day_runs[d]["runs"] += 1
        day_runs[d]["failed"] += int(failed)
        name = usage_rollup.rollup_program(a, parents)
        p = prog.setdefault(name, {"program": name, "runs": 0, "failed": 0, "_users": set(), "_secs": []})
        p["runs"] += 1
        p["failed"] += int(failed)
        p["_users"].add(_eid(a.employee_id))
        if a.started_at and a.finished_at:
            secs = (a.finished_at - a.started_at).total_seconds()
            if secs >= 0:
                p["_secs"].append(secs)
    programs = sorted(({"program": p["program"], "runs": p["runs"], "failed": p["failed"], "users": len(p["_users"]),
                        "median_seconds": round(statistics.median(p["_secs"])) if p["_secs"] else None}
                       for p in prog.values()), key=lambda r: (-r["runs"], r["program"]))

    # 접속 세션(기간 안): 세션 수, 활동 시간, 화면별 활동 시간, 앱 버전(사람마다 마지막 세션)
    sess = [s for s in db.query(S).options(load_only(S.employee_id, S.started_at, S.active_seconds, S.page_seconds, S.app_version))
            .filter(S.started_at >= start, S.started_at < end)
            if _eid(s.employee_id) and _eid(s.employee_id) not in devs]
    pages: Counter = Counter()
    last_ver: dict[str, tuple] = {}
    active_secs = []
    for s in sess:
        active_secs.append(int(s.active_seconds or 0))
        for page, sec in (s.page_seconds or {}).items():
            if isinstance(sec, (int, float)):
                pages[str(page)] += int(sec)
        e = _eid(s.employee_id)
        if s.app_version and (e not in last_ver or s.started_at > last_ver[e][0]):
            last_ver[e] = (s.started_at, s.app_version)
    versions = Counter(v for _, v in last_ver.values())

    # 클라이언트 오류(activity_logs 는 30일 보관)
    err_start = max(start, datetime.combine(today - timedelta(days=29), datetime.min.time()))
    errors: Counter = Counter()
    for eid, ts in (db.query(models.ActivityLog.employee_id, models.ActivityLog.created_at)
                    .filter(models.ActivityLog.action_type == "CLIENT_ERROR", models.ActivityLog.created_at >= err_start,
                            models.ActivityLog.created_at < end)):
        if _eid(eid) not in devs and _day(ts):
            errors[_day(ts).isoformat()] += 1

    # 부서(기간 안 활성)
    emps = {e for d, es in act_days.items() if start_d <= d <= today for e in es}
    dept_users: dict[str, set] = defaultdict(set)
    for e in emps:
        u = users.get(e)
        dept_users[((u.department or "").strip() if u else "") or "부서 모름"].add(e)
    run_by_emp = Counter(_eid(a.employee_id) for a in runs)
    departments, other = [], {"users": 0, "runs": 0}
    for name, es in dept_users.items():
        row = {"users": len(es), "runs": sum(run_by_emp[e] for e in es)}
        if row["users"] >= MIN_DEPT_USERS:
            departments.append({"department": name, **row})
        else:
            other["users"] += row["users"]
            other["runs"] += row["runs"]
    departments.sort(key=lambda x: (-x["users"], x["department"]))
    if other["users"]:
        departments.append({"department": OTHER_DEPT, **other})

    series = []
    for i in range(days):
        d = start_d + timedelta(days=i)
        if d in act_days or d in day_runs:
            series.append({"day": d.isoformat(), "active": len(act_days.get(d, ())), **day_runs.get(d, {"runs": 0, "failed": 0})})
    return {
        "app": "workbench", "today": today.isoformat(), "days": days, "since": first.isoformat() if first else None,
        "series": series,
        "active": {"d1": len(act_days.get(today, ())), "d7": active_since(7), "d30": active_since(30)},
        "months": months,
        "programs": programs,
        "sessions": {"count": len(sess), "median_active_minutes": round(statistics.median(active_secs) / 60, 1) if active_secs else None,
                     "active_hours": round(sum(active_secs) / 3600, 1)},
        "pages": [{"page": k, "hours": round(v / 3600, 1)} for k, v in pages.most_common(15)],
        "versions": [{"version": k, "users": v} for k, v in versions.most_common()],
        "client_errors": [{"day": k, "n": v} for k, v in sorted(errors.items())],
        "departments": departments, "min_dept_users": MIN_DEPT_USERS,
    }
