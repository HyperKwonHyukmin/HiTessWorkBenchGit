"""계획 81 — 서버 콘솔과 관리 프로그램 사이의 파일 약속(serverguard/control.py), 뮤텍스(singleton.py).

LogBook 저장소 backend/tests/test_serverguard_control.py 와 같은 내용(두 저장소의 control.py 가 같아야 해서).
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serverguard import control  # noqa: E402
from serverguard.singleton import NamedMutex  # noqa: E402

INST = "1234-1700000000"


def test_status_roundtrip_and_age(tmp_path):
    assert control.read_status(tmp_path) is None
    assert control.write_status(tmp_path, {"server": "logbook"}, now=1000.0)
    st = control.read_status(tmp_path)
    assert st["server"] == "logbook" and st["protocol"] == control.PROTOCOL
    assert control.status_age(st, now=1012.5) == 12.5
    assert control.status_age(None) is None
    # 임시 파일이 남지 않는다
    assert [p.name for p in (tmp_path / "control").iterdir()] == ["status.json"]


def test_broken_status_reads_as_none(tmp_path):
    (tmp_path / "control").mkdir()
    (tmp_path / "control" / "status.json").write_text("{깨짐", encoding="utf-8")
    assert control.read_status(tmp_path) is None


def test_request_run_and_finish(tmp_path):
    rid = control.put_request(tmp_path, "restart", INST, now=100.0, target="api")
    taken = control.take_requests(tmp_path, INST, now=101.0)
    assert len(taken) == 1
    req, verdict = taken[0]
    assert verdict == control.RUN and req["id"] == rid and req["args"] == {"target": "api"}
    # 선점된 요청은 다시 꺼내지 않는다
    assert control.take_requests(tmp_path, INST, now=101.0) == []
    assert Path(req["_path"]).exists()
    control.finish(req)
    assert list((tmp_path / "control").glob("*.json")) == []


def test_requests_come_out_oldest_first(tmp_path):
    a = control.put_request(tmp_path, "stop_all", INST, now=100.0)
    b = control.put_request(tmp_path, "start_all", INST, now=100.5)
    ids = [r["id"] for r, _ in control.take_requests(tmp_path, INST, now=101.0)]
    assert ids == [a, b]


@pytest.mark.parametrize("instance, at, action, verdict", [
    ("9999-1", 100.0, "update", control.OTHER_INSTANCE),            # 이전 관리 프로그램에 보낸 요청
    (INST, 100.0 - control.REQUEST_MAX_AGE_SEC - 1, "update", control.EXPIRED),
    (INST, 100.0, "format_disk", control.UNKNOWN_ACTION),
])
def test_requests_not_run_are_discarded(tmp_path, instance, at, action, verdict):
    control.put_request(tmp_path, action, instance, now=at)
    [(req, got)] = control.take_requests(tmp_path, INST, now=100.0)
    assert got == verdict
    assert list((tmp_path / "control").glob("*.json")) == []     # 바로 지운다


def test_broken_request_is_discarded(tmp_path):
    (tmp_path / "control").mkdir()
    (tmp_path / "control" / "req-0000000000001-abc.json").write_text("x", encoding="utf-8")
    [(req, verdict)] = control.take_requests(tmp_path, INST, now=1.0)
    assert verdict == control.BROKEN
    assert list((tmp_path / "control").glob("*.json")) == []


def test_abandon_taken_does_not_rerun(tmp_path):
    control.put_request(tmp_path, "update", INST, now=100.0)
    control.take_requests(tmp_path, INST, now=100.0)          # 선점한 채 관리 프로그램이 죽었다
    left = control.abandon_taken(tmp_path)
    assert [r["action"] for r in left] == ["update"]
    assert control.take_requests(tmp_path, INST, now=100.0) == []


def test_instance_id_changes_with_start_time():
    assert control.instance_id(10, 1.9) == "10-1"
    assert control.instance_id(10, 1.9) != control.instance_id(10, 2.0)


def test_is_manager_of_tells_servers_apart(tmp_path):
    """145 에서 WorkBench 와 LogBook 관리 프로그램은 둘 다 server_manager.py — 이름만 보면 헷갈린다."""
    lb = tmp_path / "Logbook" / "backend"
    wb = tmp_path / "WorkBench" / "HiTessWorkBenchBackEnd"
    lb_script = lb / "server_manager.py"
    py = "python.exe"
    assert control.is_manager_of([py, "server_manager.py"], str(lb), lb_script) is True       # bat 처럼 상대 경로
    assert control.is_manager_of([py, "server_manager.py"], str(wb), lb_script) is False
    assert control.is_manager_of([py, str(lb_script), "--hidden"], None, lb_script) is True   # 콘솔처럼 절대 경로
    assert control.is_manager_of([py, "server_manager.py"], None, lb_script) is None          # cwd 모름
    assert control.is_manager_of([py, "-m", "app.serve"], str(lb), lb_script) is False
    assert control.is_manager_of(None, str(lb), lb_script) is None


def test_replace_retries_then_gives_up(tmp_path, monkeypatch):
    calls = []

    def flaky(src, dst):
        calls.append(1)
        raise PermissionError("읽는 쪽이 열고 있음")

    monkeypatch.setattr(control.os, "replace", flaky)
    assert control._replace_with_retry(tmp_path / "a", tmp_path / "b", sleep=lambda s: None) is False
    assert len(calls) == control.REPLACE_RETRIES
    assert control.write_status(tmp_path, {"x": 1}) is False
    assert not any(p.suffix == ".tmp" for p in (tmp_path / "control").iterdir())   # 임시 파일 정리


def test_named_mutex_blocks_second_holder():
    name = "HiTESS-test-" + json.dumps(id(object()))
    first = NamedMutex(name)
    assert first.acquire() is True
    assert NamedMutex(name).acquire() is False
