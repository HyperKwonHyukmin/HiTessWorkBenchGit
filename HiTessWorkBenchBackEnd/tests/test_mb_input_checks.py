"""Model Builder 알려진 입력 문제 검사(app/services/mb_input_checks.py) 시험.

전체 회귀 213묶음과의 대조(떠 있는 그룹 수, 1 m 넘음 22/13묶음 일치)는 2026-12-04 에 따로 했다.
여기서는 규칙의 경계만 작은 가짜 모델로 본다.
"""
import json

from app.services import mb_input_checks as C


def _model(groups, rigids=(), **extra):
    """groups: [(category, [(x, y, z), ...] 선 위 점들)] — 첫 그룹이 본체가 되도록 요소를 가장 많이 준다."""
    nodes, elements, conn = [], [], []
    nid = eid = 0
    for cat, pts in groups:
        g_n, g_e = [], []
        for x, y, z in pts:
            nid += 1
            nodes.append({"id": nid, "x": x, "y": y, "z": z})
            g_n.append(nid)
        for a, b in zip(g_n, g_n[1:]):
            eid += 1
            elements.append({"id": eid, "category": cat, "startNode": a, "endNode": b,
                             "propertyId": 1, "sourceName": f"{cat}-row"})
            g_e.append(eid)
        conn.append({"elementCount": len(g_e), "elementIds": g_e, "nodeIds": g_n})
    m = {"nodes": nodes, "elements": elements, "properties": [{"id": 1, "kind": "TUBE", "dims": [50]}],
         "rigids": list(rigids), "connectivity": {"groups": conn}}
    m.update(extra)
    return m


MAIN = ("Structure", [(i * 1000.0, 0.0, 0.0) for i in range(11)])   # 10 m 구조 본체(요소 10개)


def _ubolt(ind, dep):
    return {"remark": "UBOLT", "independentNode": ind, "dependentNodes": [dep]}


def _rules(issues):
    return {i["rule"]: i["count"] for i in issues}


def test_one_group_has_no_issue():
    assert C.check_model(_model([MAIN])) == []


def test_structure_far_from_main():
    m = _model([MAIN, ("Structure", [(5000.0, 2000.0, 0.0), (6000.0, 2000.0, 0.0)])])
    issues = C.check_model(m)
    assert _rules(issues) == {"stru_far": 1}
    s = issues[0]["samples"][0]
    assert s["gapMm"] == 2000 and s["source"] == "Structure-row"
    assert issues[0]["problem"] == "떠 있음:구조:>1000"


def test_structure_within_1m_is_not_input_issue():
    m = _model([MAIN, ("Structure", [(5000.0, 800.0, 0.0), (6000.0, 800.0, 0.0)])])
    assert C.check_model(m) == []


def test_pipe_near_without_ubolt():
    # 본체에 U-bolt 가 하나 있는 모델(전체 0개가 아님)에서 떠 있는 배관에는 U-bolt 가 없다
    m = _model([MAIN, ("Pipe", [(0.0, 200.0, 0.0), (1000.0, 200.0, 0.0)])], rigids=[_ubolt(1, 2)])
    assert _rules(C.check_model(m)) == {"pipe_no_ubolt": 1}


def test_pipe_with_ubolt_is_not_flagged():
    m = _model([MAIN, ("Pipe", [(0.0, 200.0, 0.0), (1000.0, 200.0, 0.0)])], rigids=[_ubolt(12, 13)])
    assert C.check_model(m) == []


def test_pipe_far_goes_to_far_rule_only():
    m = _model([MAIN, ("Pipe", [(0.0, 3000.0, 0.0), (1000.0, 3000.0, 0.0)])], rigids=[_ubolt(1, 2)])
    assert _rules(C.check_model(m)) == {"pipe_far": 1}


def test_no_ubolt_in_whole_model():
    m = _model([MAIN, ("Pipe", [(0.0, 200.0, 0.0), (1000.0, 200.0, 0.0)])])
    issues = C.check_model(m)
    assert _rules(issues) == {"no_ubolt_at_all": 1}


def test_no_ubolt_but_pipe_attached_otherwise():
    # U-bolt 가 0개여도 배관이 본체 그룹 안이면(다른 방법으로 붙음) 안내하지 않는다
    pipe_in_main = ("Structure", MAIN[1])
    m = _model([pipe_in_main])
    m["elements"][0]["category"] = "Pipe"
    assert C.check_model(m) == []


def test_engine_dropped_ubolt_suppresses_ubolt_notice():
    m = _model([MAIN, ("Pipe", [(0.0, 200.0, 0.0), (1000.0, 200.0, 0.0)]),
                ("Structure", [(5000.0, 2000.0, 0.0), (6000.0, 2000.0, 0.0)])],
               removedUnsupportedUbolts=[{"sourceName": "x"}])
    assert _rules(C.check_model(m)) == {"stru_far": 1}


def test_check_final_model_handles_missing_and_broken(tmp_path):
    assert C.check_final_model(None) is None
    assert C.check_final_model(str(tmp_path / "none.json")) is None
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert C.check_final_model(str(bad)) is None
    good = tmp_path / "good.json"
    good.write_text(json.dumps(_model([MAIN])), encoding="utf-8")
    assert C.check_final_model(str(good)) == []


def test_modelflow_success_attaches_input_issues(tmp_path):
    """실행이 성공하면 최종 모델 JSON 을 검사해 결과 기록과 작업 상태에 known_input_issues 를 싣는다."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.services import hitess_modelflow_service as service

    output = tmp_path / "20261204_120000"
    output.mkdir()
    (output / "00_InputAudit.json").write_text("{}", encoding="utf-8")
    (output / "00_StageSummary.json").write_text("{}", encoding="utf-8")
    (output / "model.bdf").write_text("BEGIN BULK\nENDDATA\n", encoding="utf-8")
    far = _model([MAIN, ("Structure", [(5000.0, 2000.0, 0.0), (6000.0, 2000.0, 0.0)])])
    (output / "model.json").write_text(json.dumps(far), encoding="utf-8")
    result = SimpleNamespace(returncode=0, stdout=f"출력 폴더: {output}\n".encode("utf-8"), stderr=b"")
    exe = tmp_path / "engine.exe"
    exe.touch()
    with patch.object(service, "mark_running"), patch.object(service, "update_progress"), \
            patch.object(service, "archive_run_inputs"), \
            patch.object(service, "is_cancel_requested", return_value=False), \
            patch.object(service.subprocess, "run", return_value=result), \
            patch.object(service, "record_analysis", return_value=(None, None)) as record, \
            patch.object(service, "mark_complete") as complete:
        service.task_execute_modelflow("job", "stru.csv", None, None, str(tmp_path),
                                       str(exe), "tester", "timestamp", "test")
    assert complete.call_args.args[1] == "Success"
    issues = complete.call_args.kwargs["extra"]["known_input_issues"]
    assert [i["rule"] for i in issues] == ["stru_far"]
    assert record.call_args.kwargs["result_info"]["known_input_issues"] == issues


def test_far_rule_uses_unrounded_gap():
    # 1000.4 mm 는 반올림하면 1000 이지만 '1 m 넘음'이다(회귀 regress 와 같은 판정)
    m = _model([MAIN, ("Structure", [(5000.0, 1000.4, 0.0), (6000.0, 1000.4, 0.0)])])
    assert _rules(C.check_model(m)) == {"stru_far": 1}


def test_no_ubolt_model_far_pipe_is_not_listed_twice():
    m = _model([MAIN, ("Pipe", [(0.0, 3000.0, 0.0), (1000.0, 3000.0, 0.0)]),
                ("Pipe", [(0.0, 200.0, 0.0), (1000.0, 200.0, 0.0)])])
    issues = C.check_model(m)
    assert _rules(issues) == {"no_ubolt_at_all": 1, "pipe_far": 1}


def test_too_large_model_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "_MAX_CELLS", 1)
    p = tmp_path / "m.json"
    p.write_text(json.dumps(_model([MAIN, ("Structure", [(5000.0, 2000.0, 0.0), (6000.0, 2000.0, 0.0)])])), encoding="utf-8")
    assert C.check_final_model(str(p)) is None
