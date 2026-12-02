"""이중관 배관 CSV -> 제작사용 ISO 도면 PDF (PipeISO.exe).

호출 규약은 InHouseProgram/DoublePipe/PipeISO/PipeISO_개발자_연동_가이드.md 를 따른다.
- 인자: PipeISO.exe "<CSV 절대경로>" "<저장 폴더>"
- 저장 폴더는 가이드 기본값(C:\\KYH\\PIPE_ISO) 대신 요청마다 만든 userConnection 작업 폴더를 넘긴다
  (사용자 결정 2026-12-02). 그래서 결과를 다른 곳에서 옮겨 올 필요가 없고 공용 폴더에 파일이 쌓이지 않는다.
- 종료 코드 0 = 성공(stdout 마지막 RESULT: 줄이 PDF 경로), 2 = 입력 CSV 오류, 1 = 생성 실패.
- PDF 는 read() 한 바이트로 돌려준다(회사 DRM 이 디스크 파일을 감싸도 본문 길이가 맞게).
"""
import logging
import os
import subprocess
import uuid
from datetime import datetime

from fastapi import HTTPException

from .analysis_runner import record_analysis
from .workspace import create_analysis_workspace

logger = logging.getLogger(__name__)

_SERVICES_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(os.path.dirname(_SERVICES_DIR))
_USER_CONNECTION_DIR = os.path.join(_BACKEND_DIR, "userConnection")
# 배포물은 PipeISO 폴더 통째(PipeISO.exe + _internal). exe 만 있으면 실행되지 않는다.
_PIPEISO_EXE = os.path.join(_BACKEND_DIR, "InHouseProgram", "DoublePipe", "PipeISO", "PipeISO.exe")
_PIPEISO_TIMEOUT = int(os.environ.get("DOUBLEPIPE_PIPEISO_TIMEOUT", "120"))  # 가이드 권장 120초
_PROGRAM_NAME = "DoublePipeISO"            # 작업 폴더 이름용
# My Projects 의 이중관 상세 화면은 이 이름으로 고른다(utils/doublePipeProject.js PROGRAM_NAMES).
_RECORD_PROGRAM_NAME = "DoublePipeFuelLine"
_LOG_NAME = "pipe_iso.log"

_SUBPROC_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _same_path(a: str, b: str) -> bool:
    """대소문자와 연결 경로(junction) 차이를 무시하고 같은 폴더인지 본다."""
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _write_log(work_dir: str, cmd: list, returncode, out: str, err: str) -> None:
    """실패 원인 추적용 실행 기록. 기록 실패가 결과를 막지 않게 한다."""
    try:
        with open(os.path.join(work_dir, _LOG_NAME), "w", encoding="utf-8") as handle:
            handle.write(f"cmd: {cmd}\nexit: {returncode}\n\n[stdout]\n{out}\n[stderr]\n{err}\n")
    except OSError:
        logger.warning("PipeISO 실행 기록 저장 실패: %s", work_dir, exc_info=True)


def _record(job: dict) -> None:
    """My Projects 기록. DB 오류가 도면 결과를 막지 않게 로그만 남긴다."""
    duration_sec = None
    try:
        duration_sec = max(0, int((datetime.fromisoformat(job["finishedAt"])
                                   - datetime.fromisoformat(job["startedAt"])).total_seconds()))
    except (KeyError, TypeError, ValueError):
        pass
    input_info = {
        "schema_version": 3,
        "workflow_step": "pipe_iso",
        "input_mode": "pipe_iso",
        "input_csv": job["inputCsvPath"],
        "input_filename": os.path.basename(job["inputCsvPath"]),
    }
    result_info = {
        "schema_version": 3,
        "workflow_step": "pipe_iso",
        "work_dir": job["workDir"],
        "status": job["status"],
        "started_at": job["startedAt"],
        "finished_at": job["finishedAt"],
        "duration_sec": duration_sec,
        "returncode": job["returncode"],
        "iso_pdf": job["pdfPath"],
        "result_filename": os.path.basename(job["pdfPath"]) if job["pdfPath"] else None,
        "diagnostic": job["diagnostic"],
        "logs": list(job["logs"]),
    }
    try:
        _project, db_error = record_analysis(
            job_id=job["jobId"],
            project_name=job["projectName"],
            program_name=_RECORD_PROGRAM_NAME,
            employee_id=job["employeeId"],
            status=job["status"],
            input_info=input_info,
            result_info=result_info,
            source="Workbench",
        )
        if db_error:
            logger.error("PipeISO My Projects 기록 실패: %s", db_error)
    except Exception as exc:  # noqa: BLE001
        logger.error("PipeISO My Projects 기록 실패: %s", exc, exc_info=True)


def generate_pipe_iso_pdf(csv_bytes: bytes, csv_name: str, employee_id: str) -> tuple[bytes, str]:
    """업로드한 배관 CSV 로 ISO 도면 PDF 를 만들어 (bytes, 파일명) 을 돌려준다.

    성공과 실패 모두 My Projects 에 기록한다(exe 가 없어 시작도 못 한 503 은 기록하지 않는다).
    """
    if not os.path.isfile(_PIPEISO_EXE):
        raise HTTPException(status_code=503, detail="PipeISO.exe 를 찾을 수 없습니다. 서버 관리자에게 문의하세요.")

    work_dir, timestamp = create_analysis_workspace(_USER_CONNECTION_DIR, employee_id or "unknown", _PROGRAM_NAME)
    safe_name = os.path.basename(csv_name or "") or "pipe_input.csv"
    if not safe_name.lower().endswith(".csv"):
        safe_name += ".csv"
    csv_path = os.path.join(work_dir, safe_name)
    with open(csv_path, "wb") as handle:
        handle.write(csv_bytes)

    job = {
        "jobId": uuid.uuid4().hex[:12],
        "projectName": f"ISO 도면 (For Maker)_{timestamp}",
        "employeeId": employee_id or "unknown",
        "status": "Failed",
        "inputCsvPath": csv_path,
        "workDir": work_dir,
        "startedAt": datetime.now().isoformat(timespec="seconds"),
        "finishedAt": None,
        "returncode": None,
        "pdfPath": None,
        "diagnostic": None,
        "logs": [],
    }
    pdf_bytes = b""
    try:
        job["pdfPath"] = _run_pipe_iso(csv_path, work_dir, job)
        with open(job["pdfPath"], "rb") as handle:  # read() → DRM 화이트리스트면 복호화된 바이트
            pdf_bytes = handle.read()
        if not pdf_bytes.startswith(b"%PDF"):
            # 회사 DRM 이 감싼 채(HHIDRMC)로 읽히면 열리지 않는 파일을 '성공'으로 내려보내게 된다.
            logger.error("PipeISO PDF 가 평문이 아님(앞 8바이트 %r): %s", pdf_bytes[:8], job["pdfPath"])
            raise HTTPException(
                status_code=500,
                detail="ISO 도면 PDF 를 읽지 못했습니다(서버 DRM 에 막혔을 수 있음). 담당자에게 문의하세요.",
            )
        job["status"] = "Success"
    except HTTPException as exc:
        job["diagnostic"] = str(exc.detail)
        raise
    finally:
        job["finishedAt"] = datetime.now().isoformat(timespec="seconds")
        _record(job)

    return pdf_bytes, os.path.basename(job["pdfPath"])


def _run_pipe_iso(csv_path: str, work_dir: str, job: dict) -> str:
    """PipeISO.exe 를 실행하고 PDF 절대경로를 돌려준다. job 의 returncode 와 logs 를 채운다."""
    cmd = [_PIPEISO_EXE, csv_path, work_dir]
    try:
        proc = subprocess.run(
            cmd,
            cwd=work_dir,
            # 콘솔 없이(CREATE_NO_WINDOW) 띄우면 PipeISO 가 끝에 '아무 키나 누르세요' 로 멈춘다.
            # stdin 을 물려받거나 DEVNULL 이면 멈추고, 파이프면 안 멈춘다(2026-12-02 실측).
            # 줄바꿈 하나를 넣어 두면 혹시 키를 기다려도 바로 풀린다.
            input=b"\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_PIPEISO_TIMEOUT,
            creationflags=_SUBPROC_FLAGS,
        )
    except OSError as exc:
        # 파일은 있어도 실행 권한 거부, 손상, 보안 프로그램 차단 등으로 시작조차 못 한 경우
        _write_log(work_dir, cmd, "start_failed", "", repr(exc))
        job["logs"] = [repr(exc)]
        logger.error("PipeISO 실행 실패: %s (%s)", exc, work_dir)
        raise HTTPException(
            status_code=500,
            detail="PipeISO.exe 를 실행하지 못했습니다(권한 또는 보안 프로그램 차단 가능). 담당자에게 문의하세요.",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", "replace")
        err = (exc.stderr or b"").decode("utf-8", "replace")
        _write_log(work_dir, cmd, "timeout", out, err)
        job["logs"] = [line for line in (out + "\n" + err).splitlines() if line.strip()]
        logger.error("PipeISO 시간 초과(%ss): %s", _PIPEISO_TIMEOUT, work_dir)
        raise HTTPException(status_code=504, detail=f"ISO 도면 생성이 {_PIPEISO_TIMEOUT}초 안에 끝나지 않았습니다.")

    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    _write_log(work_dir, cmd, proc.returncode, out, err)
    job["returncode"] = proc.returncode
    job["logs"] = [line for line in (out + "\n" + err).splitlines() if line.strip()]

    if proc.returncode == 2:
        # 입력 오류 — 엔진의 마지막 [오류] 줄을 그대로 보여 준다(가이드 2절).
        message = _last_line(out + "\n" + err) or "입력 CSV 를 확인하세요."
        raise HTTPException(status_code=422, detail=f"입력 CSV 확인 필요: {message}")
    if proc.returncode != 0:
        logger.error("PipeISO 실패(exit=%s) %s\nstdout:%s\nstderr:%s", proc.returncode, work_dir, out, err)
        raise HTTPException(
            status_code=500,
            detail=f"ISO 도면 생성에 실패했습니다(code={proc.returncode}). 담당자에게 문의하세요.",
        )

    # 파일 이름은 실행마다 달라 반드시 RESULT: 줄로 얻는다. 다른 PDF 를 이름으로 추측하지 않는다.
    results = [line[len("RESULT:"):].strip() for line in out.splitlines() if line.startswith("RESULT:")]
    pdf_path = os.path.abspath(results[-1]) if results else ""
    same_dir = bool(pdf_path) and _same_path(os.path.dirname(pdf_path), work_dir)
    if not same_dir or not os.path.isfile(pdf_path):
        logger.error("PipeISO 결과 경로 이상: %r (work_dir=%s)", pdf_path, work_dir)
        raise HTTPException(status_code=500, detail="ISO 도면 PDF 를 찾지 못했습니다.")
    return pdf_path
