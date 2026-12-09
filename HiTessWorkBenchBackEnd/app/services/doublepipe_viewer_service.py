"""이중관 PSA 3D 결과 뷰어 — PipeViewer3D 로 해석 작업 폴더의 결과를 HTML 한 장으로 만든다.

Stress Analysis 가 끝난 작업 폴더(엔진 산출물 그대로: <LC>.inp, <LC>_iter02.dat, <LC>_stress.txt, <LC>.txt)를
PipeViewer3D(외부 연구원 소유, InHouseProgram/DoublePipe/PipeViewer3D)에 넘겨 3D 뷰어 HTML 을 만든다.
뷰어 원본은 고치지 않고 어댑터(InHouseAdapters/doublepipe_psa/pipeviewer_entry.py)로 감싼다.

- 서버는 HTML 을 만들기만 한다. 3D 는 WorkBench 가 띄운 별도 창(사용자 PC 의 WebGL)이 그린다.
- 버튼을 누를 때 만든다(해석 시간과 실패 위험에 영향 없음, 지난 작업에도 쓸 수 있음).
  작업 폴더의 _pipeviewer/ 에 저장해 두고, 결과 파일과 뷰어 판이 그대로면 다시 쓴다.
- Python 은 PSA 소스 모드와 같은 휴대용 PSA_Python38(numpy 필요)을 쓴다.
"""
import hashlib
import json
import logging
import os
import re
import subprocess
import threading

from fastapi import HTTPException

logger = logging.getLogger(__name__)

_SERVICES_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(os.path.dirname(_SERVICES_DIR))
_DOUBLEPIPE_DIR = os.path.join(_BACKEND_DIR, "InHouseProgram", "DoublePipe")
_VIEWER_DIR = os.path.join(_DOUBLEPIPE_DIR, "PipeViewer3D")
_ENGINE_DIR = os.path.join(_DOUBLEPIPE_DIR, "Piping Stress Analysis for all load cases")
_ENTRY = os.path.join(_BACKEND_DIR, "InHouseAdapters", "doublepipe_psa", "pipeviewer_entry.py")
# Python 찾는 순서: 전용 env → PSA 소스 모드 env(145 운영 중) → InHouse 휴대용 → 70 개발용 휴대용
_PYTHON_ENVS = ("DOUBLEPIPE_VIEWER_PYTHON", "DOUBLEPIPE_PSA_PYTHON")
_PYTHON_FALLBACKS = (
    os.path.join(_DOUBLEPIPE_DIR, "PSA_Python38", "python.exe"),
    os.path.join(os.path.dirname(_BACKEND_DIR), "outputs", "PSA_Python38", "python.exe"),
)
_TIMEOUT = int(os.environ.get("DOUBLEPIPE_VIEWER_TIMEOUT", "120"))
_OUT_DIR_NAME = "_pipeviewer"
_MAX_HTML_BYTES = 80 * 1024 * 1024
_SUBPROC_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
# 엔진 하중조합 결과 파일(뷰어 pipe3d_results.LC_RE 와 같은 이름 규칙)
_LC_FILE_RE = re.compile(r"^L\d+_(OPE|SUS|OCC|EXP)_.+\.(inp|dat|txt)$", re.IGNORECASE)
_LC_DAT_RE = re.compile(r"^L\d+_(OPE|SUS|OCC|EXP)_.+\.dat$", re.IGNORECASE)

_locks: dict = {}
_locks_guard = threading.Lock()


def _job_lock(job_dir: str) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(job_dir))
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.Lock()
        return lock


def _resolve_python() -> str:
    for env in _PYTHON_ENVS:
        value = os.environ.get(env, "").strip().strip('"')
        if value:
            if not os.path.isfile(value):
                raise HTTPException(
                    status_code=503,
                    detail=f"결과 뷰어용 Python({env}={value})을 찾을 수 없습니다. 서버 관리자에게 문의하세요.",
                )
            return value
    for candidate in _PYTHON_FALLBACKS:
        if os.path.isfile(candidate):
            return candidate
    raise HTTPException(status_code=503, detail="결과 뷰어용 Python(PSA_Python38)이 서버에 없습니다. 서버 관리자에게 문의하세요.")


def find_viewer_csv(job_dir: str) -> "str | None":
    """작업 폴더에서 해석에 쓴 입력 CSV 이름을 고른다.

    엔진은 입력 CSV 와 같은 이름의 inp 를 만든다(doublepipe_inp_model.find_base_inp 와 같은 규칙).
    그 짝이 없으면 Inner Support 결과(_Y-15000.csv), 그것도 없으면 CSV 가 하나뿐일 때만 그것.
    """
    names = sorted(os.listdir(job_dir))
    lower = {n.lower() for n in names}
    csvs = [n for n in names if n.lower().endswith(".csv")]
    for name in csvs:
        if f"{os.path.splitext(name)[0]}.inp".lower() in lower:
            return name
    inner = [n for n in csvs if n.lower().endswith("_y-15000.csv")]
    if inner:
        return inner[0]
    return csvs[0] if len(csvs) == 1 else None


def _lc_result_files(job_dir: str) -> list:
    return [n for n in os.listdir(job_dir) if _LC_FILE_RE.match(n) and os.path.isfile(os.path.join(job_dir, n))]


def _fingerprint() -> str:
    """뷰어 원본, 어댑터, 재질표의 이름과 크기와 수정 시각. 바뀌면 저장해 둔 HTML 을 다시 만든다."""
    paths = [_ENTRY, os.path.join(_ENGINE_DIR, "FuelLine_ASME_Code.py")]
    for root in (_VIEWER_DIR, os.path.join(_VIEWER_DIR, "assets")):
        if os.path.isdir(root):
            paths += [os.path.join(root, n) for n in sorted(os.listdir(root))
                      if n.lower().endswith((".py", ".js", ".css", ".html"))]
    digest = hashlib.sha256()
    for p in paths:
        try:
            st = os.stat(p)
            digest.update(f"{os.path.basename(p)}|{st.st_size}|{int(st.st_mtime)}\n".encode("utf-8"))
        except OSError:
            digest.update(f"{os.path.basename(p)}|missing\n".encode("utf-8"))
    return digest.hexdigest()[:16]


def _inputs_signature(job_dir: str, csv_name: str, results: list) -> str:
    """뷰어가 읽는 입력(하중조합 결과 파일 목록, 입력 CSV 와 그 inp, 보고서 xlsx)의 이름과 크기와 수정 시각.

    하나라도 바뀌거나 지워지거나 새로 생기면 저장해 둔 HTML 을 다시 만든다.
    """
    stem = os.path.splitext(csv_name)[0].lower()
    names = set(results) | {csv_name}
    for n in os.listdir(job_dir):
        low = n.lower()
        if low == f"{stem}.inp" or (low.startswith("report for psa") and low.endswith(".xlsx")):
            names.add(n)
    digest = hashlib.sha256()
    for n in sorted(names):
        try:
            st = os.stat(os.path.join(job_dir, n))
            digest.update(f"{n}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            digest.update(f"{n}|missing\n".encode("utf-8"))
    return digest.hexdigest()[:16]


def _decode_html(data: bytes) -> "str | None":
    """HTML 이 맞으면 글자로, 아니면(DRM 에 감싸졌거나 깨짐) None."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    head = data[:64].lstrip().lower()
    if not (head.startswith(b"<!doctype html") or head.startswith(b"<html")):
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_output(path: str) -> "str | None":
    try:
        if os.path.getsize(path) > _MAX_HTML_BYTES:
            return None
        with open(path, "rb") as fh:
            return _decode_html(fh.read())
    except OSError:
        return None


def _message_lines(text: str, tag: str) -> list:
    return [ln.strip()[len(tag):].strip() for ln in (text or "").splitlines() if ln.strip().startswith(tag)]


def _write_log(out_dir: str, cmd: list, returncode, output: str) -> None:
    try:
        with open(os.path.join(out_dir, "pipeviewer.log"), "w", encoding="utf-8") as fh:
            fh.write(f"cmd: {cmd}\nreturncode: {returncode}\n\n{output}")
    except OSError:
        pass


def _run_viewer(csv_path: str, job_dir: str, out_path: str) -> list:
    """어댑터를 실행해 out_path 에 HTML 을 만든다. 뷰어의 [경고] 줄들을 돌려준다."""
    python = _resolve_python()
    cmd = [python, "-u", _ENTRY, "--viewer-dir", _VIEWER_DIR, "--engine-dir", _ENGINE_DIR,
           "--csv", csv_path, "--results", job_dir, "--out", out_path]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    out_dir = os.path.dirname(out_path)
    try:
        proc = subprocess.run(
            cmd, cwd=job_dir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=_TIMEOUT, creationflags=_SUBPROC_FLAGS,
        )
    except subprocess.TimeoutExpired as exc:
        _write_log(out_dir, cmd, "timeout", (exc.stdout or b"").decode("utf-8", "replace"))
        raise HTTPException(status_code=504, detail=f"결과 뷰어 생성이 {_TIMEOUT}초 안에 끝나지 않았습니다.") from exc
    except OSError as exc:
        logger.exception("PipeViewer3D 실행 실패: %s", job_dir)
        raise HTTPException(status_code=500, detail=f"결과 뷰어를 실행하지 못했습니다: {exc}") from exc
    output = (proc.stdout or b"").decode("utf-8", "replace")
    _write_log(out_dir, cmd, proc.returncode, output)
    if proc.returncode != 0:
        errors = _message_lines(output, "[오류]")
        tail = [ln for ln in output.strip().splitlines() if ln.strip()][-1:] or ["(출력 없음)"]
        reason = errors[-1] if errors else tail[0]
        status = 422 if proc.returncode == 2 else 500
        logger.warning("PipeViewer3D 실패(%s): %s — %s", proc.returncode, job_dir, reason)
        raise HTTPException(status_code=status, detail=f"결과 뷰어를 만들지 못했습니다: {reason}")
    return _message_lines(output, "[경고]")


def build_psa_viewer(job_dir: str) -> dict:
    """작업 폴더의 해석 결과로 뷰어 HTML 을 만들어(또는 저장해 둔 것을 읽어) 돌려준다.

    반환 = {html, csv, warnings, cached}
    """
    if not os.path.isdir(job_dir):
        raise HTTPException(status_code=404, detail="해석 작업 폴더를 찾을 수 없습니다.")
    if not os.path.isfile(os.path.join(_VIEWER_DIR, "pipe3d_viewer.py")):
        raise HTTPException(status_code=503, detail="결과 뷰어 프로그램(PipeViewer3D)이 서버에 없습니다. 서버 관리자에게 문의하세요.")
    if not os.path.isfile(_ENTRY):
        raise HTTPException(status_code=503, detail="결과 뷰어 어댑터(pipeviewer_entry.py)가 서버에 없습니다. 서버 관리자에게 문의하세요.")
    results = _lc_result_files(job_dir)
    if not any(_LC_DAT_RE.match(n) for n in results):
        raise HTTPException(status_code=404, detail="이 작업 폴더에 Load Case 해석 결과(.dat)가 없습니다.")
    csv_name = find_viewer_csv(job_dir)
    if not csv_name:
        raise HTTPException(status_code=404, detail="해석에 쓴 입력 CSV 를 작업 폴더에서 찾을 수 없습니다.")

    out_dir = os.path.join(job_dir, _OUT_DIR_NAME)
    out_path = os.path.join(out_dir, f"{os.path.splitext(csv_name)[0]}_3D.htmldata")
    meta_path = out_path + ".json"

    with _job_lock(job_dir):
        fingerprint = _fingerprint()
        inputs = _inputs_signature(job_dir, csv_name, results)
        meta = None
        try:
            with open(meta_path, encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            meta = None
        fresh = (
            isinstance(meta, dict)
            and meta.get("fingerprint") == fingerprint
            and meta.get("csv") == csv_name
            and meta.get("inputs") == inputs
            and os.path.isfile(out_path)
        )
        if fresh:
            html = _read_output(out_path)
            if html is not None:
                return {"html": html, "csv": csv_name, "warnings": list((meta or {}).get("warnings") or []), "cached": True}

        os.makedirs(out_dir, exist_ok=True)
        warnings = _run_viewer(os.path.join(job_dir, csv_name), job_dir, out_path)
        html = _read_output(out_path)
        if html is None:
            raise HTTPException(
                status_code=500,
                detail="결과 뷰어 파일을 읽지 못했습니다(서버 DRM 에 막혔을 수 있음). 서버 관리자에게 문의하세요.",
            )
        try:
            with open(meta_path, "w", encoding="utf-8") as fh:
                json.dump({"fingerprint": fingerprint, "inputs": inputs, "csv": csv_name, "warnings": warnings},
                          fh, ensure_ascii=False)
        except OSError:
            pass
        return {"html": html, "csv": csv_name, "warnings": warnings, "cached": False}
