import threading
import time

import app.services.remote_session_service as rss
from app.services.remote_session_service import (
    parse_ip_owner_list,
    parse_query_user_output,
    parse_rdp_client_ip_rows,
    parse_rdp_logon_events,
    parse_terminal_services_events,
)


def test_parse_query_user_output_with_remote_and_console_sessions():
    output = """ USERNAME              SESSIONNAME        ID  STATE   IDLE TIME  LOGON TIME
>kim                  rdp-tcp#3           2  Active          .  2026-07-08 09:12
 lee                  console             1  Active       none  2026-07-08 08:50
 park                                     4  Disc            3  2026-07-07 17:11
"""

    sessions = parse_query_user_output(output)

    assert len(sessions) == 3
    assert sessions[0]["username"] == "kim"
    assert sessions[0]["is_remote"] is True
    assert sessions[0]["is_active"] is True
    assert sessions[0]["session_id"] == 2
    assert sessions[1]["is_remote"] is False
    assert sessions[2]["session_name"] == ""


def test_parse_rdp_logon_events_uses_latest_event_per_user():
    output = """
[
  {"Username":"kim","IpAddress":"10.0.0.15","TimeCreated":"2026-07-08T09:12:00"},
  {"Username":"lee","IpAddress":"-","TimeCreated":"2026-07-08T08:50:00"}
]
"""

    events = parse_rdp_logon_events(output)

    assert events == {
        "kim": {
            "ip_address": "10.0.0.15",
            "ip_logon_time": "2026-07-08T09:12:00",
        }
    }


def test_parse_terminal_services_events_maps_user_to_ip():
    output = '{"Username":"kim","IpAddress":"10.0.0.16","TimeCreated":"2026-07-08T09:13:00"}'

    events = parse_terminal_services_events(output)

    assert events["kim"]["ip_address"] == "10.0.0.16"


def test_parse_rdp_client_ip_rows_deduplicates_active_connections():
    output = """
[
  {"RemoteAddress":"10.0.0.17"},
  {"RemoteAddress":"10.0.0.17"},
  {"RemoteAddress":"127.0.0.1"}
]
"""

    assert parse_rdp_client_ip_rows(output) == ["10.0.0.17"]


def test_parse_ip_owner_list_supports_colon_format():
    text = """
10.133.122.70 : 권혁민 책임
10.133.122.71 : 김윤환 책임
"""

    assert parse_ip_owner_list(text) == {
        "10.133.122.70": "권혁민 책임",
        "10.133.122.71": "김윤환 책임",
    }


def test_run_command_serializes_process_spawn(monkeypatch):
    """동시 CreateProcess access violation 방어 회귀 테스트.

    여러 스레드가 _run_command 를 동시에 호출해도 subprocess.Popen '생성 구간'에는
    한 번에 하나만 진입해야 한다. (Windows 에서 동시 CreateProcess 는 native access
    violation 을 일으켜 uvicorn 이 무-로그로 급사한다 — 2026-07-10 실측 크래시.)
    _SPAWN_LOCK 이 제거되면 이 테스트가 실패한다.
    """
    state = {"cur": 0, "max": 0}
    lock = threading.Lock()

    class _FakePopen:
        def __init__(self, args, **kwargs):
            with lock:
                state["cur"] += 1
                state["max"] = max(state["max"], state["cur"])
            time.sleep(0.01)  # CreateProcess 구간 모사(겹치면 max>1 로 잡힘)
            with lock:
                state["cur"] -= 1
            self.returncode = 0

        def communicate(self, timeout=None):
            time.sleep(0.02)  # 실제 실행은 락 밖 → 병렬로 진행돼야 한다
            return ("out", "")

        def poll(self):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(rss.subprocess, "Popen", _FakePopen)

    def worker():
        rss._run_command(["dummy"], timeout=5)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert state["max"] == 1, (
        f"동시 spawn 발생(max={state['max']}) — _SPAWN_LOCK 직렬화가 깨졌다"
    )


# ── 공용 Windows 계정(cf40admin)으로 들어온 원격 접속자의 이름을 WorkBench 접속 기록으로 찾기 (2026-11-30) ──

def _status(*sessions, clients=()):
    return {"supported": True, "remote_sessions": [dict(s) for s in sessions],
            "active_rdp_clients": [dict(c) for c in clients]}


def test_apply_workbench_names_fills_unlisted_ip(db_session, make_user):
    from datetime import datetime, timedelta
    from app import models

    make_user("A100001", name="김철수")
    make_user("A100002", name="이영희")
    now = datetime.now()
    # 같은 IP 를 두 사람이 쓴 적이 있으면 더 최근 사람
    db_session.add_all([
        models.AccessSession(employee_id="A100001", ip="10.133.120.106", started_at=now - timedelta(days=3),
                             last_seen_at=now - timedelta(days=3)),
        models.AccessSession(employee_id="A100002", ip="10.133.120.106", started_at=now - timedelta(hours=2),
                             last_seen_at=now - timedelta(hours=1)),
    ])
    db_session.commit()

    status = rss.apply_workbench_names(_status(
        {"username": "cf40admin", "display_name": "cf40admin", "ip_address": "10.133.120.106",
         "ip_owner": None, "is_active": True},
        clients=[{"ip_address": "10.133.120.106", "ip_owner": None}],
    ), db_session)

    s = status["remote_sessions"][0]
    assert s["display_name"] == "이영희" and s["ip_owner"] == "이영희" and s["ip_owner_source"] == "workbench"
    assert status["active_rdp_clients"][0]["ip_owner"] == "이영희"


def test_apply_workbench_names_prefers_live_presence_and_keeps_manual_list(db_session, make_user):
    from datetime import datetime, timedelta
    from app import models

    make_user("A100001", name="김철수")
    make_user("A100003", name="박민수")
    now = datetime.now()
    db_session.add_all([
        models.UserPresence(employee_id="A100003", last_ip="10.0.0.9", last_seen=now),
        models.AccessSession(employee_id="A100001", ip="10.0.0.9", started_at=now - timedelta(days=1),
                             last_seen_at=now - timedelta(days=1)),
    ])
    db_session.commit()

    status = rss.apply_workbench_names(_status(
        {"username": "cf40user", "display_name": "cf40user", "ip_address": "10.0.0.9", "ip_owner": None, "is_active": True},
        # 손으로 적은 목록(remote_ip_owners.txt)에 있는 IP 는 그대로 둔다
        {"username": "cf40user", "display_name": "권혁민", "ip_address": "10.0.0.8", "ip_owner": "권혁민", "is_active": True},
        # IP 를 못 찾았거나 기록이 없으면 Windows 계정 이름 그대로
        {"username": "cf40user", "display_name": "cf40user", "ip_address": None, "ip_owner": None, "is_active": False},
        {"username": "cf40user", "display_name": "cf40user", "ip_address": "10.9.9.9", "ip_owner": None, "is_active": True},
    ), db_session)

    names = [s["display_name"] for s in status["remote_sessions"]]
    assert names == ["박민수", "권혁민", "cf40user", "cf40user"]
    assert "ip_owner_source" not in status["remote_sessions"][1]


def test_apply_workbench_names_ignores_old_history_and_db_failure(db_session, make_user):
    from datetime import datetime, timedelta
    from app import models

    make_user("A100001", name="김철수")
    old = datetime.now() - timedelta(days=rss._WORKBENCH_IP_LOOKBACK_DAYS + 5)
    db_session.add(models.AccessSession(employee_id="A100001", ip="10.0.0.5", started_at=old, last_seen_at=old))
    db_session.commit()
    row = {"username": "cf40user", "display_name": "cf40user", "ip_address": "10.0.0.5", "ip_owner": None, "is_active": True}
    assert rss.apply_workbench_names(_status(row), db_session)["remote_sessions"][0]["display_name"] == "cf40user"

    class _Broken:
        def query(self, *a, **k):
            raise RuntimeError("db down")

    status = rss.apply_workbench_names(_status(row), _Broken())
    assert status["remote_sessions"][0]["display_name"] == "cf40user"


def test_stale_presence_row_does_not_beat_newer_history(db_session, make_user):
    # 공용 PC: A 가 로그아웃 없이 닫아 presence 행이 남고, 그 뒤 B 가 같은 PC 에서 쓰고 로그아웃했다 → B
    from datetime import datetime, timedelta
    from app import models

    make_user("A100001", name="김철수")
    make_user("A100002", name="이영희")
    now = datetime.now()
    db_session.add_all([
        models.UserPresence(employee_id="A100001", last_ip="10.0.0.7", last_seen=now - timedelta(hours=6)),
        models.AccessSession(employee_id="A100002", ip="10.0.0.7", started_at=now - timedelta(hours=2),
                             last_seen_at=now - timedelta(hours=1)),
    ])
    db_session.commit()

    assert rss.workbench_names_by_ip(db_session, ["10.0.0.7"]) == {"10.0.0.7": "이영희"}
