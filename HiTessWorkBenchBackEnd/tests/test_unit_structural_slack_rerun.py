"""훅 하나 4가닥에서 압축 슬링이 나오면 그 슬링을 빼고 다시 푸는 백엔드 흐름 검증(2026-11-23).

bridge 의 lift-result 가 summary.slackRerun 을 주면 lift-run 을 --slack-wires 로 다시 부르고
Nastran 과 lift-result 를 한 번 더 돈다. 다시 풀 것이 없으면 한 번으로 끝난다.
bridge 와 Nastran 은 가짜로 바꿔 흐름만 본다(실제 계산은 Nastran_bridge 시험과 손 실측).
"""
import json
import os
import subprocess

from app import database
from app.services import unit_structural_service as svc
from app.services.lifting_programs import LIFTING_PARENT_PROGRAMS, TRUSS_LIFTING_PROGRAM


def _arg(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


class _Parent:
    program_name = next(p for p in sorted(LIFTING_PARENT_PROGRAMS) if p != TRUSS_LIFTING_PROGRAM)
    status = "Success"

    def __init__(self, bdf):
        self.input_info = {"bdf_model": bdf}


class _Session:
    def __init__(self, parent):
        self._parent = parent

    def query(self, *_a):
        return self

    def filter(self, *_a):
        return self

    def first(self):
        return self._parent

    def close(self):
        pass


def _run_task(tmp_path, monkeypatch, results):
    bdf = tmp_path / "m.bdf"
    bdf.write_text("SOL 101\nCEND\nBEGIN BULK\nENDDATA\n", encoding="utf-8")
    stab = tmp_path / "s.json"
    stab.write_text(json.dumps({"stages": []}), encoding="utf-8")
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")

    calls = {"prepare": [], "nastran": 0, "result": 0}
    done = {}

    def fake_run(args, cwd: str = "", **_kw):
        args = [str(a) for a in args]
        if "lift-run" in args:
            calls["prepare"].append(_arg(args, "--slack-wires"))
            out_bdf = os.path.join(cwd, str(_arg(args, "-o")))
            with open(out_bdf, "w", encoding="utf-8") as fh:
                fh.write("SOL 101\n")
            with open(os.path.join(cwd, str(_arg(args, "--meta"))), "w", encoding="utf-8") as fh:
                fh.write("{}")
        elif "lift-result" in args:
            payload = results[min(calls["result"], len(results) - 1)]
            calls["result"] += 1
            with open(os.path.join(cwd, str(_arg(args, "-o"))), "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    def fake_nastran(args, cwd: str = "", **_kw):
        calls["nastran"] += 1
        stem = os.path.splitext(os.path.basename(str(args[1])))[0]
        with open(os.path.join(cwd, stem + ".f06"), "w", encoding="utf-8") as fh:
            fh.write("F06")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(database, "SessionLocal", lambda: _Session(_Parent(str(bdf))))
    monkeypatch.setattr(svc, "get_nastran_bridge_script_path", lambda: str(bridge))
    monkeypatch.setattr(svc, "_resolve_nastran_exe", lambda: "nastran.exe")
    monkeypatch.setattr(svc.subprocess, "run", fake_run)
    monkeypatch.setattr(svc, "run_subprocess_killtree", fake_nastran)
    monkeypatch.setattr(svc, "mark_running", lambda *a, **k: None)
    monkeypatch.setattr(svc, "update_progress", lambda *a, **k: None)
    monkeypatch.setattr(svc, "is_cancel_requested", lambda *_a: False)
    monkeypatch.setattr(svc, "archive_lifting_review", lambda *a, **k: "manifest.json")

    def fake_record(**kw):
        done["result_info"] = kw.get("result_info")
        return {}, None

    def fake_complete(job_id, status, log, *_a, **_k):
        done["status"], done["log"] = status, log

    monkeypatch.setattr(svc, "record_analysis", fake_record)
    monkeypatch.setattr(svc, "mark_complete", fake_complete)
    svc.task_execute_unit_structural("job-1", 1, str(stab), 1.2, 235.0, "E1", "t", "test")
    return calls, done


def _payload(rerun=None, compression=0):
    summary = {"wireCount": 4, "wireCompressionCount": compression}
    if rerun:
        summary["slackRerun"] = {"dropLugNodeIds": rerun, "compressedLugNodeId": rerun[-1], "compressedForceN": -5.0}
    return {"meta": {"hasFatal": False}, "summary": summary, "warnings": []}


def test_slack_rerun_solves_again_without_that_sling(tmp_path, monkeypatch):
    calls, done = _run_task(tmp_path, monkeypatch, [_payload([7], compression=1), _payload()])
    assert done["status"] == "Success", done["log"][-2000:]
    assert calls["prepare"] == [None, "7"]
    assert calls["nastran"] == 2 and calls["result"] == 2
    assert done["result_info"]["slackRerunCount"] == 1
    assert "[슬링 늘어짐] Lug 7" in done["log"]


def test_no_slack_rerun_runs_once(tmp_path, monkeypatch):
    calls, done = _run_task(tmp_path, monkeypatch, [_payload()])
    assert calls["prepare"] == [None]
    assert calls["nastran"] == 1
    assert done["result_info"]["slackRerunCount"] == 0


def test_same_request_twice_does_not_loop(tmp_path, monkeypatch):
    # bridge 가 같은 목록을 다시 주면(이미 뺐는데 또 압축) 멈춘다 — 끝없이 돌지 않는다.
    calls, done = _run_task(tmp_path, monkeypatch, [_payload([7], compression=1)])
    assert calls["prepare"] == [None, "7"]
    assert calls["nastran"] == 2


def test_rerun_count_is_capped(tmp_path, monkeypatch):
    seq = [_payload([1]), _payload([1, 2]), _payload([1, 2, 3]), _payload([1, 2, 3, 4]), _payload([1, 2, 3, 4, 5])]
    calls, done = _run_task(tmp_path, monkeypatch, seq)
    assert len(calls["prepare"]) == svc.MAX_SLACK_RERUNS + 1
    assert done["result_info"]["slackRerunCount"] == svc.MAX_SLACK_RERUNS
    assert done["result_info"]["warnings"][0].startswith(f"슬링을 {svc.MAX_SLACK_RERUNS}번까지 빼고 다시 풀었지만")


def test_converged_rerun_has_no_cap_warning(tmp_path, monkeypatch):
    calls, done = _run_task(tmp_path, monkeypatch, [_payload([7], compression=1), _payload()])
    assert not any("번까지 빼고" in w for w in done["result_info"]["warnings"])
