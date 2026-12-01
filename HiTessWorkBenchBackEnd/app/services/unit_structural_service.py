"""Unit 구조 해석 서비스 (Wire 포함 BDF + Nastran 실행 + F06 결과 매핑).

자세 안정성(Stability) 평가가 PASS 된 GroupModuleUnit parent record 를 기준으로
같은 폴더에 wire 포함 lifting BDF 와 Studio 매핑용 nastranResult.json 을 생성한다.

산출 파일 (parent BDF 와 같은 디렉터리):
  - <bdfStem>_stability.json              : Studio 가 업로드한 stability JSON (이미 router 에서 저장됨)
  - <bdfStem>_lifting.bdf                 : nastran_bridge lift-run 산출 BDF
  - <bdfStem>_lifting_meta.json           : ID 충돌 회피 결과/wire 매핑 추적용 메타
  - <bdfStem>_lifting.f06                 : Nastran F06 출력
  - <bdfStem>_lifting_nastranResult.json  : Studio 색맵핑/호버용 결과 정제 JSON

DB 에는 별도의 Analysis record (program_name="UnitStructuralAnalysis") 로 저장하고
input_info.parent_analysis_id 로 GroupModuleUnit 원본을 참조한다.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional

from .f06_location import describe_problem_nodes
from .lifting_programs import LIFTING_PARENT_PROGRAMS, TRUSS_LIFTING_PROGRAM
from .. import database, models
from .exit_codes import (
    abnormal_exit_message, crash_tolerated_note, is_abnormal_exit, outputs_complete_after_crash,
)
from .analysis_runner import (
    CANCELLED_MESSAGE,
    JobCancelledError,
    build_nastran_bridge_command,
    get_nastran_bridge_script_path,
    is_cancel_requested,
    mark_complete,
    mark_running,
    record_analysis,
    run_subprocess_killtree,
    update_progress,
)

logger = logging.getLogger(__name__)
from .lifting_review_archive import archive_lifting_review

# 사내 표준 Nastran 경로 (없으면 환경변수 NASTRAN_EXE 로 override)
_DEFAULT_NASTRAN_EXE = r"C:\MSC.Software\MSC_Nastran\20131\bin\nastran.exe"
# 늘어진 슬링을 빼고 다시 푸는 최대 횟수(bridge 는 남는 슬링이 3가닥 미만이 되면 더 빼지 않는다).
MAX_SLACK_RERUNS = 3


# 소모듈 Case (Truss Lifting Studio, 2026-11-18) — 한 부모 BDF 아래 소모듈 여러 개를 따로 해석한다.
# Studio 가 Case 마다 `<bdfStem>__<caseId>_edited.json / _posture.json` 을 올리고, 자세안정성이
# `<bdfStem>__<caseId>_stability.json` 을 만든다. 해석 산출물도 그 이름(`<bdfStem>__<caseId>_lifting.*`)으로 써서
# Case 끼리 덮어쓰거나 지우지 않게 한다. Case 표식이 없는 이름(MU, Side Passage, 옛 Truss Studio)은 예전 그대로다.
_CASE_ID_RE = re.compile(r"^[A-Za-z0-9]{1,40}$")
_STABILITY_SUFFIX = "_stability.json"


def resolve_work_stem(bdf_path: str, stability_json_path: Optional[str]) -> tuple[str, Optional[str]]:
    """해석 산출물 이름의 머리(stem)와 Case id → (stem, caseId | None).

    stability 파일 이름이 `<bdfStem>__<caseId>_stability.json` 이면 (`<bdfStem>__<caseId>`, caseId),
    그 밖에는 (`<bdfStem>`, None).
    """
    bdf_stem = os.path.splitext(os.path.basename(bdf_path))[0]
    name = os.path.basename(stability_json_path or "")
    if name.lower().endswith(_STABILITY_SUFFIX):
        base = name[: -len(_STABILITY_SUFFIX)]
        prefix = f"{bdf_stem}__"
        if base.startswith(prefix) and _CASE_ID_RE.match(base[len(prefix):]):
            return base, base[len(prefix):]
    return bdf_stem, None


def read_case_name(edited_json: str) -> Optional[str]:
    """Case 편집 모델 JSON 의 소모듈 이름(meta.trussModule.name). 읽지 못하면 None."""
    try:
        with open(edited_json, "r", encoding="utf-8") as fh:
            meta = (json.load(fh) or {}).get("meta") or {}
        name = (meta.get("trussModule") or {}).get("name")
        return str(name)[:80] if name else None
    except (OSError, ValueError, AttributeError):
        return None


def _resolve_nastran_exe() -> Optional[str]:
    env = os.environ.get("NASTRAN_EXE", "").strip().strip('"')
    if env and os.path.exists(env):
        return env
    if os.path.exists(_DEFAULT_NASTRAN_EXE):
        return _DEFAULT_NASTRAN_EXE
    return None


def bridge_env() -> Dict[str, str]:
    """nastran_bridge 자식 프로세스 환경 — 출력을 UTF-8 로 둔다.

    파이프로 띄운 Windows Python 의 표준 출력은 cp949 라, 브리지가 '—' 같은 cp949 에 없는 글자를 print 하면
    결과 파일을 다 쓴 뒤에도 UnicodeEncodeError 로 종료 코드 1 을 낸다(2026-11-10 145 실례). _decode_completed 는 UTF-8 을 먼저 읽는다.
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def load_lift_result(proc: subprocess.CompletedProcess, result_json: str, log: str, not_before: float):
    """lift-result 결과 JSON 을 읽는다 → (payload, note).

    브리지가 결과 JSON 을 다 쓴 뒤 출력 단계에서 죽은 경우(종료 코드 ≠ 0)에도, 이번 실행이 쓴(not_before 이후) 온전한 JSON 이면 그대로 쓴다 —
    종료 코드만 보고 끝내면 F06 FATAL 원인·위치 후보 절점 안내가 빠지고 'exit code 1' 만 남는다. note 는 그때 엔진 로그에 남길 한 줄.
    """
    failed = proc.returncode != 0
    exists = os.path.exists(result_json)
    if failed and not (exists and os.path.getmtime(result_json) >= not_before - 1):
        raise RuntimeError(f"lift-result exit code {proc.returncode}. 로그:\n{log.strip()[-4000:]}")
    if not exists:
        raise RuntimeError(f"nastranResult JSON 이 생성되지 않았습니다: {result_json}")
    try:
        with open(result_json, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError) as exc:
        if failed:
            raise RuntimeError(f"lift-result exit code {proc.returncode}. 로그:\n{log.strip()[-4000:]}") from exc
        raise
    note = (f"[Warning] lift-result exit code {proc.returncode} — 결과 JSON 은 이번 실행에서 써져 그대로 사용"
            if failed else "")
    return payload, note


def _decode_completed(proc: subprocess.CompletedProcess) -> str:
    # MSC Nastran 한글 오류 메시지가 cp949 로 출력되는 케이스를 보존하기 위해
    # utf-8 → cp949 → euc-kr fallback. 기존 호출자 시그니처/의미는 동일.
    from ._subproc_decode import safe_decode
    out = safe_decode(proc.stdout)
    err = safe_decode(proc.stderr)
    if err.strip():
        out += "\n[stderr] " + err.strip()
    return out


# Nastran FATAL 코드 → 사용자가 바로 알아볼 원인. 없는 코드는 메시지 원문만 보여준다.
_FATAL_HINTS = {
    "9994": "BDF 카드 형식 오류",
    "300": "BDF 카드 필드 값 오류",
    "307": "BDF 카드 필드 값 오류",
    # 9050: 2026-10-27 부터 권상 BDF 에 PARAM BAILOUT 을 넣지 않아, 연결이 끊긴 모델이 허수 결과 대신 이 오류로 드러난다.
    "9050": "연결이 끊긴 부분 또는 구속 부족(Mechanism) — Studio Model Check 에서 분리 그룹·자유단 확인",
    # 실측(MSC 2013): 2101 = 'ILLEGALLY DEFINED IN SETS UM US' (RBE 종속 자유도에 SPC), 5289 = 종속 중복.
    "2101": "RBE 종속 절점에 구속(SPC)이 함께 걸림",
    "5289": "한 절점이 여러 RBE2 의 종속 절점",
}


def describe_f06_fatal(result_payload: Dict[str, Any]) -> str:
    """lift-result 가 모은 F06 FATAL 목록을 Studio 에 띄울 한 줄 사유로 만든다.

    예: 'Nastran 해석 오류 — FATAL 9994 ×7, 300 ×6 (BDF 카드 형식 오류). 첫 메시지: …'
    Studio·WorkBench 는 job.message 를 '실행 실패' 옆에 그대로 보여 주므로, 여기서 원인을 말해야 한다.
    """
    fatals = result_payload.get("fatalMessages") or []
    if not fatals:
        return "Nastran 해석 오류 — F06 에 FATAL 이 있어 결과를 매핑하지 못했습니다."
    # 첫 오류가 뒤따르는 연쇄 오류(6498 등)보다 원인에 가깝다 — 나온 순서대로 앞의 몇 개만 보인다.
    codes: list = []
    for item in fatals:
        code = str(item.get("code") or "").strip()
        if code and code not in codes:
            codes.append(code)
    code_text = " · ".join(codes[:4]) + (" 등" if len(codes) > 4 else "")
    hints = []
    for code in codes:
        hint = _FATAL_HINTS.get(code)
        if hint and hint not in hints:
            hints.append(hint)
    first = " ".join(str(fatals[0].get("message") or "").split())
    if len(first) > 240:
        first = first[:240] + "…"
    hint_text = f" ({' · '.join(hints)})" if hints else ""
    return f"Nastran 해석 오류 — FATAL {len(fatals)}건(코드 {code_text}){hint_text}. 첫 메시지: {first}"


def build_lifting_bdf(
    bdf_path: str,
    stability_json_path: str,
    safety_factor: float,
    lifting_bdf: str,
    lifting_meta: str,
    edited_bdf: str,
    job_id: Optional[str] = None,
    work_stem: Optional[str] = None,
    slack_lug_ids: Optional[List[int]] = None,
) -> str:
    """Studio 편집(_edited.json) 적용 → lift-run --prepare-only 로 Wire 포함 BDF 를 만든다.

    구조 해석 실행(task_execute_unit_structural)과 Analysis 탭의 'Wire 포함 BDF 다운로드'가
    **이 함수 하나를 공유한다** — 다운로드한 BDF 가 해석에 들어가는 BDF 와 같은 입력·같은
    라이터로 만들어지게 하려는 것이다. 출력 경로(lifting_bdf/meta/edited_bdf)만 호출자가 정한다.

    work_stem = 소모듈 Case 의 이름 머리(resolve_work_stem). 주면 그 Case 의 편집 모델(`<work_stem>_edited.json`)을 쓰고,
    없으면 원본 BDF 로 넘어가지 않고 실패한다(Case 는 늘 소모듈 모델이 있어야 한다 — 글로벌 전체로 조용히 풀지 않게).

    반환: 엔진 로그 문자열. 실패하면 RuntimeError/FileNotFoundError.
    """
    bdf_dir = os.path.dirname(os.path.abspath(bdf_path))
    base_stem = os.path.splitext(os.path.basename(bdf_path))[0]
    bdf_stem = work_stem or base_stem
    engine_output = ""

    # Studio 가 업로드한 편집 적용 결과 (이미 편집이 반영된 완전한 모델 JSON).
    # 존재하면 이 모델로부터 만든 BDF 를 lift-run 입력으로 쓴다. 편집이 없으면 원본 BDF 그대로.
    edited_json = os.path.join(bdf_dir, f"{bdf_stem}_edited.json")
    # 입력 BDF 는 cwd(=bdf_dir) 기준 상대경로로 넘긴다(기존 실행과 같은 인자 모양).
    lift_input_bdf = os.path.relpath(os.path.abspath(bdf_path), bdf_dir)
    if bdf_stem != base_stem and not os.path.exists(edited_json):
        raise FileNotFoundError(
            f"소모듈 모델을 찾을 수 없습니다: {os.path.basename(edited_json)} — Studio 에서 자세안정성 평가를 다시 실행하세요."
        )
    if os.path.exists(edited_json):
        if job_id:
            update_progress(job_id, 10, "Studio 편집 적용 BDF 생성 중...")
        apply_args = build_nastran_bridge_command(
            os.path.basename(edited_json),
            "-o", os.path.relpath(os.path.abspath(edited_bdf), bdf_dir),
        )
        logger.info("[UnitStructural] apply-edit cmd: %s (cwd=%s)", " ".join(apply_args), bdf_dir)
        # 사용자가 이미 취소를 요청했으면 다음 단계를 시작하지 않는다.
        if job_id and is_cancel_requested(job_id):
            raise JobCancelledError(CANCELLED_MESSAGE)
        apply_started = time.time()
        apply_proc = subprocess.run(
            apply_args, cwd=bdf_dir, env=bridge_env(),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        engine_output += "\n[apply-edit]\n" + _decode_completed(apply_proc)
        # 종료 순간 DRM 에 끊겨도 편집 BDF 를 이번에 끝까지 썼으면 그대로 쓴다(exit_codes.outputs_complete_after_crash).
        if apply_proc.returncode != 0 and outputs_complete_after_crash(
                apply_proc.returncode, [os.path.join(bdf_dir, edited_bdf)], apply_started):
            engine_output += _crash_tolerated_note(apply_proc.returncode, "편집 BDF 생성")
        elif apply_proc.returncode != 0:
            # Windows 예외로 죽었으면(예: DRM 이 파이썬을 끊음) 편집 내용 탓이 아니다 — 원인을 바꿔 말한다.
            if is_abnormal_exit(apply_proc.returncode):
                raise RuntimeError(
                    f"Studio 편집 적용 실패 (exit={apply_proc.returncode}). "
                    + abnormal_exit_message(apply_proc.returncode, "편집 BDF 를 만드는 프로그램")
                )
            raise RuntimeError(
                f"Studio 편집 적용 실패 (exit={apply_proc.returncode}). "
                f"_edited.json 을 BDF 로 변환할 수 없습니다."
            )
        if not os.path.exists(edited_bdf):
            raise FileNotFoundError(f"편집 적용 BDF 가 생성되지 않았습니다: {edited_bdf}")
        lift_input_bdf = os.path.relpath(os.path.abspath(edited_bdf), bdf_dir)
        logger.info("[UnitStructural] Studio 편집 반영된 BDF 를 lift-run 입력으로 사용: %s", edited_bdf)
    else:
        logger.info("[UnitStructural] _edited.json 없음 — 원본 BDF 를 lift-run 입력으로 사용: %s", bdf_path)

    # lift-run --prepare-only — Wire 포함 BDF + meta 빌드
    if job_id:
        update_progress(job_id, 15, "Wire 포함 BDF 생성 중...")
    prepare_args = build_nastran_bridge_command(
        "lift-run", lift_input_bdf,
        "--stability", stability_json_path,
        "-o", lifting_bdf,
        "--meta", lifting_meta,
        "--safety-factor", str(safety_factor),
        "--prepare-only",
        # 앞 해석에서 늘어진 것으로 본 슬링(lug 노드) — 훅 하나 overCog 만 bridge 가 받는다.
        *(["--slack-wires", ",".join(str(v) for v in slack_lug_ids)] if slack_lug_ids else []),
    )
    logger.info("[UnitStructural] prepare cmd: %s (cwd=%s)", " ".join(prepare_args), bdf_dir)
    # subprocess.run 은 블로킹이라 중도 중단이 불가능해 '띄우기 전'이 유일한 차단점이다.
    if job_id and is_cancel_requested(job_id):
        raise JobCancelledError(CANCELLED_MESSAGE)
    prepare_started = time.time()
    prepare = subprocess.run(
        prepare_args, cwd=bdf_dir, env=bridge_env(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300,
    )
    prepare_log = _decode_completed(prepare)
    engine_output += prepare_log
    if prepare.returncode != 0 and outputs_complete_after_crash(
            prepare.returncode, [os.path.join(bdf_dir, lifting_bdf), os.path.join(bdf_dir, lifting_meta)], prepare_started):
        engine_output += _crash_tolerated_note(prepare.returncode, "Wire 포함 BDF 생성")
    elif prepare.returncode != 0:
        if is_abnormal_exit(prepare.returncode):
            raise RuntimeError(
                f"Wire 포함 BDF 생성 실패 (exit={prepare.returncode}). "
                + abnormal_exit_message(prepare.returncode, "Wire 포함 BDF 를 만드는 프로그램")
            )
        raise RuntimeError(
            f"lift-run prepare exit code {prepare.returncode}. 로그:\n{prepare_log.strip()[-4000:]}"
        )
    if not os.path.exists(lifting_bdf) or not os.path.exists(lifting_meta):
        raise RuntimeError("lifting BDF/meta 가 생성되지 않았습니다.")
    return engine_output


def _crash_tolerated_note(returncode: int, what: str) -> str:
    """비정상 종료를 넘긴 사실을 엔진 로그에 남긴다(조용히 넘기지 않는다)."""
    note = crash_tolerated_note(returncode, what)
    logger.warning("[UnitStructural] %s", note)
    return f"\n[경고] {note}\n"


def find_lifting_op2(lifting_bdf: Optional[str]) -> Optional[str]:
    """lifting BDF 를 Nastran 이 풀어 남긴 OP2 경로. 없으면 None.

    Nastran 은 출력 파일명을 소문자로 쓴다(`..._lifting.op2`). Windows 는 대소문자를 가리지
    않지만 서버 이전 등에 대비해 같은 폴더를 대소문자 무시로 한 번 더 찾는다.
    """
    if not lifting_bdf:
        return None
    candidate = os.path.splitext(lifting_bdf)[0] + ".op2"
    if os.path.isfile(candidate):
        return candidate
    folder = os.path.dirname(candidate)
    want = os.path.basename(candidate).lower()
    try:
        for name in os.listdir(folder):
            if name.lower() == want:
                return os.path.join(folder, name)
    except OSError:
        pass
    return None


def task_execute_unit_structural(
    job_id: str,
    parent_analysis_id: int,
    stability_json_path: str,
    safety_factor: float,
    allowable_mpa: float,
    employee_id: str,
    timestamp: str,
    source: str,
):
    """Wire 포함 BDF 빌드 → Nastran SOL 101 → F06 결과 정제까지 실행."""
    mark_running(job_id, "초기화 중...", progress=5)

    status_msg = "Success"
    engine_output = ""
    result_data: Dict[str, Any] = {}
    # 실패 시 job.message 로 나갈 사유. Studio 는 이 문구를 '실행 실패' 옆에 보여 준다.
    failure_reason = "Unit 구조 해석 실패"

    bridge_script = get_nastran_bridge_script_path()

    try:
        if not os.path.exists(bridge_script):
            raise FileNotFoundError(f"nastran_bridge.py 파일을 찾을 수 없습니다: {bridge_script}")

        # 1. Parent (GroupModuleUnit) 조회 — BDF 경로 확보 (조회만 별도 세션 사용)
        parent_db = database.SessionLocal()
        try:
            parent = parent_db.query(models.Analysis).filter(
                models.Analysis.id == parent_analysis_id
            ).first()
            if parent is None:
                raise RuntimeError(f"Parent Analysis (id={parent_analysis_id}) 를 찾을 수 없습니다.")
            if parent.program_name not in LIFTING_PARENT_PROGRAMS:
                raise RuntimeError(
                    f"Parent program_name 이 지원 대상이 아닙니다 (got '{parent.program_name}')."
                )
            if parent.status != "Success":
                raise RuntimeError(f"Parent BDF 검증이 성공 상태가 아닙니다 (status={parent.status}).")
            bdf_path = (parent.input_info or {}).get("bdf_model")
            # 보고서 표지·파일명이 "Module Unit" / "Side Passage" 중 무엇을 쓸지는 부모만 안다
            # (자식 레코드는 양쪽 모두 program_name="UnitStructuralAnalysis" 로 같다).
            project_kind = parent.program_name
        finally:
            parent_db.close()

        if not bdf_path or not os.path.exists(bdf_path):
            raise FileNotFoundError(f"Parent BDF 파일을 찾을 수 없습니다: {bdf_path}")
        if not os.path.exists(stability_json_path):
            raise FileNotFoundError(f"stability JSON 을 찾을 수 없습니다: {stability_json_path}")

        bdf_dir      = os.path.dirname(os.path.abspath(bdf_path))
        # 소모듈 Case 면 산출물 이름 머리가 `<bdfStem>__<caseId>` 다(resolve_work_stem) — Case 끼리 덮어쓰지 않는다.
        bdf_stem, case_id = resolve_work_stem(bdf_path, stability_json_path)

        lifting_bdf  = os.path.join(bdf_dir, f"{bdf_stem}_lifting.bdf")
        lifting_meta = os.path.join(bdf_dir, f"{bdf_stem}_lifting_meta.json")
        lifting_f06  = os.path.join(bdf_dir, f"{bdf_stem}_lifting.f06")
        result_json  = os.path.join(bdf_dir, f"{bdf_stem}_lifting_nastranResult.json")

        # Studio 가 업로드한 편집 적용 결과 (이미 편집이 반영된 완전한 모델 JSON).
        # 존재하면 lift-run 의 입력으로 이 모델로부터 생성한 _edited.bdf 를 사용한다.
        edited_json = os.path.join(bdf_dir, f"{bdf_stem}_edited.json")
        edited_bdf  = os.path.join(bdf_dir, f"{bdf_stem}_edited.bdf")

        # 기존 산출물 정리 (덮어쓰기 보장 + Nastran 재실행 시 이전 DB/스크래치 잔존 방지).
        # {stem}_lifting.* 로 이전 실행의 .bdf/.f06/.op2/.log/.f04/.DBALL/.MASTER/.plt 등을 모두 지운다
        # (반복 해석 시 남은 op2/DB 가 stale 결과로 서빙되거나 solver 가 기존 DB 로 실패하는 것 방지).
        # glob 이 못 잡는 _lifting_meta.json / _lifting_nastranResult.json / _edited.bdf 는 명시 삭제.
        def _clear_stale_outputs() -> None:
            stale_paths = list(glob.glob(
                os.path.join(glob.escape(bdf_dir), f"{glob.escape(bdf_stem)}_lifting.*")
            ))
            for stale in (*stale_paths, lifting_meta, result_json, edited_bdf):
                if os.path.exists(stale):
                    try: os.remove(stale)
                    except OSError: pass

        _clear_stale_outputs()

        # 훅 하나 4가닥에서 압축이 나온 슬링은 실제로는 늘어진다 — lift-result 가 summary.slackRerun 으로
        # 뺄 lug 를 알려 주면 그 슬링을 빼고 처음부터(BDF, Nastran, 결과) 다시 푼다(2026-11-23).
        slack_lug_ids: list[int] = []
        slack_passes = 0
        slack_unconverged = False
        while True:
            # 1.5~2. Studio 편집 적용(있으면) → lift-run --prepare-only 로 Wire 포함 BDF + meta 빌드.
            #         Analysis 탭 'Wire 포함 BDF 다운로드' 와 같은 함수다(build_lifting_bdf).
            engine_output += build_lifting_bdf(
                bdf_path, stability_json_path, safety_factor,
                lifting_bdf, lifting_meta, edited_bdf, job_id=job_id,
                **({"work_stem": bdf_stem} if case_id else {}),
                slack_lug_ids=slack_lug_ids or None,
            )

            # 3. Nastran SOL 101 실행
            nastran_exe = _resolve_nastran_exe()
            if not nastran_exe:
                raise RuntimeError(
                    f"Nastran 실행 파일을 찾을 수 없습니다 — 기본 경로 {_DEFAULT_NASTRAN_EXE} 또는 환경변수 NASTRAN_EXE 를 지정하세요."
                )

            update_progress(job_id, 40, "Nastran 실행 중...")
            # scr=yes(스크래치 DB 사용 후 정리)·old=no(기존 DB 버전범프/거부 방지)·batch=no —
            # ModelFlow 경로(_run_nastran_on_bdf)와 동일한 표준 호출. 같은 폴더 반복 실행 시
            # 이전 .DBALL/.MASTER 로 인한 실패·버전범프를 막는다(F7, 2026-07-07).
            nastran_args = [nastran_exe, lifting_bdf, "scr=yes", "old=no", "batch=no"]
            logger.info("[UnitStructural] nastran cmd: %s (cwd=%s)", " ".join(nastran_args), bdf_dir)
            # 다시 풀 때 앞 회차 F06 이 지워지지 않고 남으면(백신, DRM 이 잡고 있음) 이번 meta 와 섞인다 —
            # 이번 회차에 새로 쓰인 F06 인지 아래에서 수정 시각으로 확인한다.
            nastran_started = time.time()
            # nastran.exe 는 solver 를 손자 프로세스로 띄우므로 timeout 시 트리 kill 이 필요하다.
            run = run_subprocess_killtree(
                nastran_args, cwd=bdf_dir,
                timeout=1800,  # SOL 101 + 모델 크기 고려해 30분 여유
                job_id=job_id,  # 취소 시 nastran 트리를 공용 API 가 회수할 수 있게 등록
            )
            engine_output += "\n" + _decode_completed(run)
            # Nastran 의 비정상 종료(returncode != 0) 는 F06 가 존재해도 결과 신뢰성이 없을 수 있다.
            # FATAL 9050(Mechanism) 등의 케이스가 returncode != 0 으로 끝나면서 빈 결과가 그대로
            # 다음 단계(lift-result) 까지 흘러가는 것을 방지한다. 실제 fatal 분류는 lift-result 의
            # f06.hasFatal 에서 다시 한 번 확정하므로 여기서는 경고만 누적하고 진행한다.
            if run.returncode != 0:
                engine_output += (
                    f"\n[Warning] Nastran exit code {run.returncode} — "
                    f"F06 결과 신뢰도가 낮을 수 있습니다 (FATAL/메커니즘 가능성)."
                )
            if not os.path.exists(lifting_f06):
                raise RuntimeError(f"Nastran F06 파일이 생성되지 않았습니다: {lifting_f06}")
            if os.path.getmtime(lifting_f06) < nastran_started - 2:
                raise RuntimeError(f"Nastran 이 이번 해석의 F06 을 쓰지 않았습니다(앞 해석의 파일이 남음): {lifting_f06}")

            # 4. lift-result — F06 → Studio 매핑 JSON
            update_progress(job_id, 80, "F06 결과 매핑 중...")
            result_args = build_nastran_bridge_command(
                "lift-result", lifting_meta,
                "--f06", lifting_f06,
                "-o", result_json,
                "--allowable-mpa", str(allowable_mpa),
            )
            logger.info("[UnitStructural] result cmd: %s (cwd=%s)", " ".join(result_args), bdf_dir)
            # 사용자가 이미 취소를 요청했으면 다음 단계를 시작하지 않는다.
            # (subprocess.run 은 블로킹이라 중도 중단이 불가능해 '띄우기 전'이 유일한 차단점이다.)
            if is_cancel_requested(job_id):
                raise JobCancelledError(CANCELLED_MESSAGE)
            result_started = time.time()
            rmap = subprocess.run(
                result_args, cwd=bdf_dir, env=bridge_env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300,
            )
            rmap_log = _decode_completed(rmap)
            engine_output += "\n" + rmap_log
            result_payload, result_note = load_lift_result(rmap, result_json, rmap_log, result_started)
            if result_note:
                engine_output += "\n" + result_note

            rerun = (result_payload.get("summary") or {}).get("slackRerun") or {}
            next_slack = sorted({int(v) for v in rerun.get("dropLugNodeIds") or []})
            if (not result_payload.get("meta", {}).get("hasFatal")
                    and next_slack and next_slack != slack_lug_ids):
                if slack_passes >= MAX_SLACK_RERUNS:
                    # 횟수를 다 썼는데 아직 뺄 슬링이 남았다 — 끝난 것처럼 보이지 않게 아래에서 경고한다.
                    slack_unconverged = True
                    break
                slack_passes += 1
                slack_lug_ids = next_slack
                engine_output += (
                    f"\n[슬링 늘어짐] Lug {rerun.get('compressedLugNodeId')} 슬링이 압축"
                    f"({rerun.get('compressedForceN')} N) — 빼고 다시 해석합니다 ({slack_passes}회째)"
                )
                update_progress(job_id, 85, f"늘어진 슬링을 빼고 다시 해석합니다 ({slack_passes}회째)...")
                if is_cancel_requested(job_id):
                    raise JobCancelledError(CANCELLED_MESSAGE)
                _clear_stale_outputs()
                continue
            break

        if slack_unconverged:
            slack_note = (
                f"슬링을 {MAX_SLACK_RERUNS}번까지 빼고 다시 풀었지만 압축 슬링이 남았습니다. "
                "이 결과는 실제 자세와 다를 수 있습니다. 권상점 배치를 확인하세요."
            )
            result_payload.setdefault("warnings", []).insert(0, slack_note)
            engine_output += "\n[Warning] " + slack_note
            try:
                with open(result_json, "w", encoding="utf-8") as fh:
                    json.dump(result_payload, fh, ensure_ascii=False)
            except OSError as slack_error:
                raise RuntimeError(f"결과 JSON 에 슬링 경고를 쓰지 못했습니다: {slack_error}")

        # 소모듈 Case 표식 — Studio 와 WorkBench 가 '어느 소모듈의 결과인가' 를 결과 JSON 에서 읽는다.
        # Studio 는 이 표식이 없으면(옛 서버) 결과를 버린다: 옛 서버는 Case 이름을 모르고 글로벌 모델로 풀기 때문이다.
        case_block = None
        if case_id:
            case_block = {"id": case_id, "name": read_case_name(edited_json)}
            result_payload["case"] = case_block
            try:
                with open(result_json, "w", encoding="utf-8") as fh:
                    json.dump(result_payload, fh, ensure_ascii=False)
            except OSError as case_error:
                raise RuntimeError(f"결과 JSON 에 소모듈 표식을 쓰지 못했습니다: {case_error}")

        if result_payload.get("meta", {}).get("hasFatal"):
            failure_reason = describe_f06_fatal(result_payload) + describe_problem_nodes(lifting_f06)
            engine_output += f"\n[Error] {failure_reason}"
            status_msg = "Failed"

        # Truss 소모듈 권상 — 같은 F06 으로 소모듈 평가 exe 를 돌려 결과 JSON 에 trussAssessment 로 싣는다(2026-11-17).
        # 평가가 실패해도 구조 해석은 그대로 두고 경고로 알린다(평가가 빠진 채 '완료' 로 보이지 않게).
        truss_block = None
        if project_kind == TRUSS_LIFTING_PROGRAM and status_msg != "Failed":
            update_progress(job_id, 90, "Truss 소모듈 평가 중...")
            from .truss_module_assessment import run_truss_module_assessment, attach_to_result
            assessment = run_truss_module_assessment(lifting_bdf, lifting_f06, "lifting")
            truss_block = attach_to_result(result_json, result_payload, assessment)
            if assessment.get("ok"):
                engine_output += "\n[Truss 평가] 완료 — " + str(assessment.get("summaryJson"))
            else:
                engine_output += "\n[Warning] Truss 평가 실패: " + str(assessment.get("error"))
                result_payload.setdefault("warnings", []).append(f"Truss 소모듈 평가를 하지 못했습니다: {assessment.get('error')}")

        result_summary = result_payload.get("summary") or {}
        result_data = {
            "parentAnalysisId": parent_analysis_id,
            "projectKind":       project_kind,
            "bdf":               bdf_path,
            "stabilityJson":     stability_json_path,
            "liftingBdf":        lifting_bdf,
            "liftingMetaJson":   lifting_meta,
            "f06":               lifting_f06,
            # 이 BDF 를 풀어 나온 OP2 — Studio Analysis/Save 탭의 OP2 다운로드가 쓴다.
            "liftingOp2":        find_lifting_op2(lifting_bdf),
            "nastranResultJson": result_json,
            "safetyFactor":      safety_factor,
            "allowableMPa":      allowable_mpa,
            "summary":           result_summary,
            "warnings":          result_payload.get("warnings", []),
            # 늘어진 슬링을 빼고 다시 푼 횟수(훅 하나 overCog 만, 0 이면 한 번에 끝남).
            "slackRerunCount":   slack_passes,
        }
        if case_block is not None:
            result_data["caseId"] = case_block["id"]
            result_data["caseName"] = case_block["name"]
        # 자세안정성 판정과 평가 모드 — Advisory 모드로 fail 인 채 진행했으면 WorkBench 판정·보고서가 알린다(2026-11-18).
        from .stability_gate import read_stability_gate
        stability_gate = read_stability_gate(stability_json_path)
        if stability_gate is not None:
            result_data["stabilityGate"] = stability_gate
        if truss_block is not None:
            result_data["trussAssessment"] = {k: truss_block.get(k) for k in ("ok", "error", "summary")}
        try:
            result_data["reviewManifestJson"] = archive_lifting_review(bdf_dir, job_id, {
                "sourceBdf": bdf_path, "editedModel": edited_json,
                "stability": stability_json_path, "liftingBdf": lifting_bdf,
                "liftingMeta": lifting_meta, "f06": lifting_f06, "result": result_json,
                "bridgeScript": bridge_script,
            }, {"parentAnalysisId": parent_analysis_id, "safetyFactor": safety_factor,
                "allowableMPa": allowable_mpa, "solverReturnCode": run.returncode,
                "solverExecutable": nastran_exe, "engineScript": bridge_script,
                "status": status_msg})
        except Exception as archive_error:
            logger.warning("권상 실행 기록 보관 실패: %s", archive_error)
            result_data["warnings"] = [*result_data["warnings"], "실행 기록 보관 실패 — 입력과 결과 파일을 별도로 보관하세요."]
            engine_output += f"\n[Warning] 실행 기록 보관 실패: {archive_error}"
        # F06 fatal 등으로 이미 status=Failed 인 경우 "[OK] 완료" 요약을 찍지 않는다(모순 방지).
        # 실패여도 디버깅용 수치는 남기되, 성공을 뜻하는 [OK] 문구는 붙이지 않는다.
        _summary_line = (
            f"Members {result_summary.get('memberElementCount', 0)} "
            f"(exceeds {result_summary.get('memberExceedCount', 0)}) / "
            f"Wires {result_summary.get('wireCount', 0)} "
            f"(compression {result_summary.get('wireCompressionCount', 0)})"
        )
        if status_msg == "Failed":
            engine_output += f"\n[결과 요약] {_summary_line} (F06 fatal — 결과 신뢰도 낮음)"
        else:
            engine_output += f"\n[OK] Unit 구조 해석 완료 — {_summary_line}"

    except subprocess.TimeoutExpired as te:
        status_msg = "Failed"
        failure_reason = f"시간 초과: {te}"
        engine_output += f"\n[Error] 시간 초과: {te}"
    except Exception as e:
        status_msg = "Failed"
        logger.error("UnitStructural 오류: %s", str(e), exc_info=True)
        engine_output += f"\n[Error] {str(e)}"
        # 엔진 로그를 통째로 붙인 예외(lift-run prepare exit …)는 첫 줄만 사유로 쓴다 — 전문은 engine_log 에 있다.
        if not isinstance(e, JobCancelledError):
            failure_reason = (str(e).strip().splitlines() or ["Unit 구조 해석 실패"])[0][:300]

    # 실패 원인(엔진 stdout/stderr)을 DB result_info 에 영속화한다(서버 재시작 후에도 추적 가능).
    if status_msg == "Failed":
        result_data["engineLog"] = engine_output[-8000:]

    update_progress(job_id, 95, "데이터베이스 저장 중...")

    project_data, db_err = record_analysis(
        job_id=job_id,
        project_name=f"UnitStructural_{timestamp}",
        program_name="UnitStructuralAnalysis",
        employee_id=employee_id,
        status=status_msg,
        input_info={
            "parent_analysis_id": parent_analysis_id,
            "safety_factor": safety_factor,
            "allowable_mpa": allowable_mpa,
            **({"case_id": result_data["caseId"], "case_name": result_data.get("caseName")} if result_data.get("caseId") else {}),
        },
        # F06 fatal 등으로 status=Failed 라도 result_data 가 채워졌으면 그대로 기록 (기존 동작 보존)
        result_info=result_data if result_data else None,
        source=source,
    )
    if db_err is not None:
        status_msg = "Failed"
        engine_output += f"\nDB Error: {db_err}"

    mark_complete(
        job_id, status_msg, engine_output, project_data,
        success_message="Unit 구조 해석 완료",
        failure_message=failure_reason,
    )
