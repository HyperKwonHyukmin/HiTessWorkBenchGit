"""해석 요청, 상태 조회, 이력 관리 API 라우터."""
import base64
import io
import csv
import hashlib
import json
import logging
import math
import glob
import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.parse
import zipfile

logger = logging.getLogger(__name__)
from datetime import datetime, timedelta, date as _date
from typing import Any, Optional
from sqlalchemy import func, or_
from fastapi import APIRouter, Body, Depends, HTTPException, File, UploadFile, Form, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from .. import models, database
from ..services.job_manager import TERMINAL_STATUSES, JobMetadata, job_status_store
from ..services import job_cancel_service
from ..dependencies import require_auth, require_admin
from ..services.activity_service import log_activity
from ..services.truss_service import task_execute_truss
from ..services.lifting_programs import LIFTING_PARENT_PROGRAMS, TRUSS_LIFTING_PROGRAM
from ..services.assessment_service import task_execute_assessment, _json_to_xlsx_bytes
from ..services.beam_service import task_execute_beam
from ..services.bdfscanner_service import task_execute_bdfscanner
from ..services.hpscr_service import task_execute_hpscr
from ..services.groupmoduleunit_service import task_execute_groupmoduleunit
from ..services.bdf_deck_check import apply_deck_fixes_lines, read_deck_lines
from ..services.mooring_row_edit import (
    EVIDENCE_FILE, annotate_row_sections, apply_new_sections, apply_row_edits, corrosion_info, is_row_edit, new_member_grade_overrides,
    read_csv_lines, read_csv_rows,
    write_grade_overrides,
)
from ..services.unit_structural_service import (
    build_lifting_bdf,
    find_lifting_op2,
    resolve_work_stem,
    task_execute_unit_structural,
)
from ..services.unit_lifting_report_service import generate_result_report, generate_unit_lifting_report
from ..services.xlsx_to_pdf import PdfConversionError, convert_xlsx_to_pdf
from ..services.module_stability_service import task_execute_module_stability, task_optimize_module_hoist_positions
from ..services.lifting_artifacts import scan_lifting_artifacts
from ..services.unit_structural_result_set import choose_result_set_files, parse_json_bytes
from ..services.hitess_modelflow_service import (
    task_execute_modelflow,
    task_execute_apply_edit,
    detect_edit_json,
    detect_edited_artifacts,
    scan_f06_diagnostics,
)
from ..services.f06parser_service import task_execute_f06parser
from ..services.hull_acceleration_service import task_execute_hull_acceleration
from ..services.plate_structure_service import task_execute_plate_structure
from ..services.mooring_fitting_service import (
    LOAD_SCOPES,
    REPORT_FILE_NAME,
    ReportEngineError,
    build_report,
    build_report_plan,
    SOLVE_SUMMARY_FILE,
    clean_load_rows,
    read_solve_summary,
    task_execute_mooring_fitting,
    task_solve_mooring_fitting,
)
from ..services.drawing_to_analysis_service import (
    task_execute_drawing_to_analysis,
    task_execute_drawing_image_to_analysis,
    task_execute_drawing_rebuild,
    task_execute_drawing_solve,
    apply_lugshell_edits,
    DEFAULT_SAFETY_FACTOR,
    SAFETY_FACTOR_LIMITS,
    lug_criteria,
    set_lug_criteria,
)
from ..services.modelbuilder_solve_service import task_execute_modelbuilder_solve
from ._intake import (
    _cleanup_owned_workspace,
    make_work_dir,
    save_upload,
    submit_analysis_job,
)
from ..services.analysis_runner import get_backend_dir
from ..services.analysis_passport import build_analysis_passport
from ..services.bdf_preview import service as bdf_preview
from ..services.program_registry import (
    internal_substep_programs,
    resolve_program,
)
from ._access_control import (
    assert_current_user_can_access_job,
    assert_current_user_can_access_owner,
    assert_current_user_can_access_path,
)
# 결과 파일 보관 정책(핀·연장·D-7). 판정 로직은 라우터에 복제하지 않고 이 모듈만 쓴다.
from ..services import retention_service
from ..services import usage_rollup
from ..services.retention_service import RetentionLimitError

router = APIRouter(prefix="/api", tags=["analysis"])

# 파일 다운로드 허용 기준 경로: userConnection/ 디렉터리만 허용
_ROUTER_DIR = os.path.dirname(os.path.abspath(__file__))         # app/routers
_BACKEND_DIR = os.path.dirname(os.path.dirname(_ROUTER_DIR))     # HiTessWorkBenchBackEnd
_USER_CONNECTION_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, "userConnection"))
_ALLOWED_DOWNLOAD_BASE = _USER_CONNECTION_DIR
_PROGRAM_DOWNLOAD_DIR = os.path.abspath(os.path.join(_BACKEND_DIR, "DownloadProgram"))
MODULE_STABILITY_UPLOAD_MAX_BYTES = 25 * 1024 * 1024

import sys as _sys
# nastran_bridge.py(순수 stdlib 모듈) 탐색 후보 — 모두 백엔드 기준 상대경로.
# 배포본은 <backend>/InHouseProgram/Nastran_bridge 에 동봉되어 git pull/배포와 함께 따라오므로
# 절대경로(예: WorkBenchSubModule)에 의존하지 않는다. 개발 PC 는 WorkBenchSubModule 라이브 소스를 그대로 사용.
# 환경변수 NASTRAN_BRIDGE_DIR 로 강제 지정도 가능. 먼저 발견되어 import 성공하는 폴더를 채택.
_NB_CANDIDATES = [
    os.environ.get("NASTRAN_BRIDGE_DIR", "").strip(),                               # 명시적 override
    os.path.join(_BACKEND_DIR, "InHouseProgram", "Nastran_bridge"),                 # 배포 표준(서버)
    os.path.join(_BACKEND_DIR, "..", "..", "WorkBenchSubModule", "Nastran_bridge"), # 개발 PC 라이브 소스
    os.path.join(_BACKEND_DIR, "InHouseProgram", "NastranBridge"),                  # 대체 폴더명
]
_nb = None
_NB_AVAILABLE = False
for _cand in _NB_CANDIDATES:
    if not _cand:
        continue
    _cand = os.path.abspath(_cand)
    if not os.path.isdir(_cand):
        continue
    if _cand not in _sys.path:
        _sys.path.insert(0, _cand)
    try:
        import nastran_bridge as _nb
        _NB_AVAILABLE = True
        logger.info("[mooring-studio] nastran_bridge 로드 성공: %s", _cand)
        break
    except ImportError:
        continue
if not _NB_AVAILABLE:
    logger.warning(
        "[mooring-studio] nastran_bridge 임포트 실패 — 후보 경로: %s (viewer-zip/편집/해석 비활성)",
        [os.path.abspath(c) for c in _NB_CANDIDATES if c],
    )

# 외부(네트워크/공유) 위치에 보관하는 배포용 프로그램 화이트리스트.
# DownloadProgram/ 폴더에 없고 외부 경로에서 받아와야 하는 파일들을 등록.
# 보안: 화이트리스트 외 파일명은 절대 외부 경로로 매핑되지 않음.
_EXTERNAL_PROGRAM_PATHS = {
    "HiTESSBEAM.zip": r"\\storage.hpc.hd.com\a476854\00_PROJECT\AA_300_CF44\[Hi-TESS]\6_DownloadProgram\HiTESSBEAM.zip",
    # 레거시/외부 데스크탑 프로그램이 시작 시 C:\temp\ServerIP.txt 를 읽어 서버 주소를 찾는다.
    # 사용자가 Download Center 에서 최신 서버 주소 파일을 내려받거나 C:\temp 에 바로 적용할 수 있도록 노출.
    "ServerIP.txt": os.path.join(_BACKEND_DIR, "InHouseProgram", "DownloadCenter", "ServerIP.txt"),
}

# ──────────────────────────────────────────────────────────
# 샘플 실행(1-click 데모) 일일 카운터 — 사번별 1회/일.
# 관리자는 무제한. 자정에 자동 리셋(다음 날짜로 비교).
# 메모리 dict (서버 재시작 시 리셋). 단일 uvicorn 인스턴스 가정.
# ──────────────────────────────────────────────────────────
SAMPLE_DAILY_LIMIT = 1
SAMPLE_SOURCE_TAG = "WorkbenchSample"  # 일반 사용 기록과 구분하는 source 값
_SAMPLE_RUN_TRACKER: dict[tuple[str, str], _date] = {}
# 샘플 TS PDF 미리보기 렌더 결과 캐시 (key=(pdf_path, mtime)). 반복 열람 시 즉시 응답.
_SAMPLE_PREVIEW_CACHE: dict = {}

# SidePassage·ModuleUnitStudio 의 내부 하위 단계(권상 자세안정성 평가·Unit 구조 해석)는
# 부모 프로젝트(SidePassage/GroupModuleUnit) 안에서 수행되는 작업이므로, 사용자의 MyProjects
# 목록에는 별도 프로젝트로 노출하지 않는다. DB 레코드 자체는 감사/디버깅을 위해 유지하며,
# 관리자 전체 이력(/analysis/all)에는 그대로 보인다.
INTERNAL_SUBSTEP_PROGRAMS = internal_substep_programs()


def _check_sample_quota(program_key: str, employee_id: str, db: Session) -> dict:
    """샘플 실행 한도 체크. 관리자는 무제한 통과.

    Returns: { allowed, remaining, is_admin, reason }
    """
    user = db.query(models.User).filter(models.User.employee_id == employee_id).first()
    is_admin = bool(user and user.is_admin)
    if is_admin:
        return {"allowed": True, "remaining": SAMPLE_DAILY_LIMIT, "is_admin": True, "reason": None}
    today = _date.today()
    last = _SAMPLE_RUN_TRACKER.get((program_key, employee_id))
    if last == today:
        return {
            "allowed": False, "remaining": 0, "is_admin": False,
            "reason": "샘플 실행은 일일 1회로 제한됩니다. 자정 이후 다시 시도해주세요.",
        }
    return {"allowed": True, "remaining": SAMPLE_DAILY_LIMIT, "is_admin": False, "reason": None}


def _consume_sample_quota(program_key: str, employee_id: str) -> None:
    """샘플 실행 카운트 소비 — 호출 시점을 오늘 날짜로 기록."""
    _SAMPLE_RUN_TRACKER[(program_key, employee_id)] = _date.today()


def _verify_employee_self(form_employee_id: str, current_user: str) -> None:
    """request 핸들러의 Form employee_id 가 인증 사용자(current_user) 와 일치하는지 검증.

    Form 으로 전달된 employee_id 는 클라이언트 임의값이므로 인증 토큰의 사번과
    반드시 대조해야 한다. 정상 클라이언트는 본인 사번을 보내므로 동작 영향 없음.
    """
    if form_employee_id != current_user:
        raise HTTPException(
            status_code=403,
            detail="employee_id 가 인증 사용자와 일치하지 않습니다.",
        )


def _is_within_dir(base_dir: str, candidate_path: str) -> bool:
    """candidate_path가 base_dir 하위인지 commonpath로 검증합니다.

    Windows 에서 commonpath 는 대소문자를 구별하므로 드라이브레터 대소문자만 달라도
    (예: 'C:\\' vs 'c:\\') ValueError(다른 드라이브)로 legit 경로를 오탐 거부할 수 있다.
    upload_module_stability_artifact 경로처럼 normcase 로 통일해 이를 막는다.
    (경계를 더 관대하게가 아니라 정확하게 — 여전히 base_dir 밖 경로는 거부한다.)
    """
    try:
        base = os.path.normcase(os.path.abspath(base_dir))
        candidate = os.path.normcase(os.path.abspath(candidate_path))
        return os.path.commonpath([base, candidate]) == base
    except ValueError:
        return False


def _normalize_userconnection_path(path: str, *, status_code: int = 403) -> str:
    decoded = os.path.abspath(urllib.parse.unquote(path))
    if not _is_within_dir(_ALLOWED_DOWNLOAD_BASE, decoded):
        raise HTTPException(status_code=status_code, detail="접근 권한이 없는 경로입니다.")
    return decoded


# ==================== 통계 ====================

@router.get("/analysis/stats/monthly")
def get_monthly_analysis_count(
    employee_id: str = Query(..., description="사번"),
    year: int = Query(None),
    month: int = Query(None),
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """특정 사용자의 당월(또는 지정 연월) 해석 수행 건수를 반환합니다.

    세는 기준은 /analysis/history 와 같다 — 샘플 실행과 권상 App 내부 세부 검토
    (ModuleStability 등)는 빼야 대시보드의 '월간'과 '누적(이력 total)'이 같은 단위가 된다.
    (예전에는 세부 검토까지 세어 월간이 누적의 25%처럼 부풀려 보였다.)
    """
    _verify_employee_self(employee_id, current_user)
    now = datetime.now()
    y = year or now.year
    m = month or now.month
    date_from = datetime(y, m, 1)
    if m == 12:
        date_to = datetime(y + 1, 1, 1)
    else:
        date_to = datetime(y, m + 1, 1)

    count = (
        db.query(func.count(models.Analysis.id))
        .filter(
            models.Analysis.employee_id == employee_id,
            models.Analysis.source != SAMPLE_SOURCE_TAG,
            models.Analysis.program_name.notin_(INTERNAL_SUBSTEP_PROGRAMS),
            models.Analysis.created_at >= date_from,
            models.Analysis.created_at < date_to,
        )
        .scalar()
    )
    return {"year": y, "month": m, "count": count}


@router.get("/analysis/stats/top-programs")
def get_top_programs(
    days: int = Query(30, ge=0, description="집계 기간(일). 0이면 전체 기간"),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(database.get_db),
    _user: str = Depends(require_auth),
):
    """프로그램별 사용 건수 집계 (대시보드 Top 5 / 전체 기간 순위 모달용).

    권상 App 의 세부 검토(자세안정성·권상 최적화·Unit 구조 해석)는 부모 App
    (GroupModuleUnit/SidePassage) 건수에 합산한다 — usage_rollup 참고.
    """
    since = datetime.now() - timedelta(days=days) if days > 0 else None

    query = db.query(
        models.Analysis.program_name,
        func.count(models.Analysis.id).label("count")
    ).filter(
        models.Analysis.source != SAMPLE_SOURCE_TAG,
        models.Analysis.program_name.isnot(None),
        models.Analysis.program_name.notin_(INTERNAL_SUBSTEP_PROGRAMS),
    )
    if since:
        query = query.filter(models.Analysis.created_at >= since)
    counts: dict = {
        r.program_name: r.count
        for r in query.group_by(models.Analysis.program_name).all()
    }

    # 세부 검토는 레코드마다 부모가 달라 SQL GROUP BY 로 못 묶는다 → 해당 행만 읽어 합산.
    sub_q = db.query(models.Analysis).filter(
        models.Analysis.source != SAMPLE_SOURCE_TAG,
        models.Analysis.program_name.in_(usage_rollup.SUBSTEP_PROGRAMS),
    )
    if since:
        sub_q = sub_q.filter(models.Analysis.created_at >= since)
    sub_rows = sub_q.all()
    parents = usage_rollup.load_parent_programs(db, sub_rows)
    for r in sub_rows:
        name = usage_rollup.rollup_program(r, parents)
        # 부모를 못 찾은 세부 검토는 예전처럼 대시보드 순위에 올리지 않는다.
        if usage_rollup.is_substep(name):
            continue
        counts[name] = counts.get(name, 0) + 1

    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [{"program_name": name, "count": count} for name, count in ranked]


# ==================== 이력 및 다운로드 ====================

def _files_available(record: models.Analysis) -> bool:
    """input_info 또는 result_info의 첫 번째 파일 경로 존재 여부로 파일 만료 판단."""
    for info in (record.input_info, record.result_info):
        if not isinstance(info, dict):
            continue
        for v in info.values():
            if isinstance(v, str) and v:
                path = os.path.abspath(urllib.parse.unquote(v))
                if _is_within_dir(_ALLOWED_DOWNLOAD_BASE, path):
                    return os.path.exists(path)
    return False


def _norm_eid(value) -> str:
    """사번을 대문자로 정규화한다.
    대소문자만 다른 사번(a477273 ↔ A477273)을 동일인으로 병합하기 위한 표준 키."""
    return (value or "").strip().upper()


_DOUBLEPIPE_PROGRAM_NAMES = {"DoublePipeFuelLine", "이중관 구조 연료배관 해석"}
_DOUBLEPIPE_CONFIG_NAME = "inner_pipe_config.json"
_DOUBLEPIPE_CONFIG_MAX_BYTES = 1024 * 1024


def _enrich_legacy_doublepipe_payload(payload: dict) -> dict:
    """보관 폴더가 남은 구버전 DoublePipe 이력에서 상세 입력을 읽어 응답만 보강한다.

    2026-08 스냅샷 스키마 도입 전 레코드는 input_csv/load_cases만 DB에 들어갔지만, Tab1 실행은
    같은 작업 폴더에 inner_pipe_config.json을 이미 남겼다. 이 파일이 아직 보관 중이면 신규
    상세 화면이 읽는 형태로 복원한다. 조회 API는 DB를 수정하지 않으며 허용 폴더 밖 파일이나
    1MB를 넘는 비정상 설정 파일은 읽지 않는다.
    """
    if payload.get("program_name") not in _DOUBLEPIPE_PROGRAM_NAMES:
        return payload
    original = payload.get("input_info")
    if not isinstance(original, dict) or original.get("schema_version"):
        return payload

    info = dict(original)
    input_csv = info.get("input_csv")
    config = None
    config_path = None
    if isinstance(input_csv, str) and input_csv:
        csv_path = os.path.abspath(urllib.parse.unquote(input_csv))
        candidate = os.path.join(os.path.dirname(csv_path), _DOUBLEPIPE_CONFIG_NAME)
        allowed_real = os.path.realpath(_ALLOWED_DOWNLOAD_BASE)
        candidate_real = os.path.realpath(candidate)
        if (
            _is_within_dir(allowed_real, candidate_real)
            and os.path.isfile(candidate_real)
        ):
            try:
                if os.path.getsize(candidate_real) <= _DOUBLEPIPE_CONFIG_MAX_BYTES:
                    with open(candidate_real, "r", encoding="utf-8") as config_file:
                        loaded = json.load(config_file)
                    if isinstance(loaded, dict):
                        config = loaded
                        config_path = candidate_real
            except (OSError, ValueError, TypeError) as exc:
                logger.warning("Legacy DoublePipe config recovery failed (%s): %s", candidate_real, exc)

    raw_load_cases = info.get("load_cases")
    if isinstance(raw_load_cases, list):
        load_case_mode = "selected"
        load_case_count = len(raw_load_cases)
    else:
        load_case_mode = "all"
        load_case_count = 29

    info.update({
        "schema_version": 1,
        "input_filename": os.path.basename(input_csv) if isinstance(input_csv, str) else None,
        "input_mode": "inner_support" if config is not None else "direct_upload",
        "load_case_mode": load_case_mode,
        "load_case_count": load_case_count,
    })
    if config is not None:
        info["config_file"] = config_path
        info["inner_support_config"] = config

    payload["input_info"] = info
    return payload


def _serialize_analysis(record: models.Analysis) -> dict:
    d = {c.name: getattr(record, c.name) for c in record.__table__.columns}
    d['employee_id'] = _norm_eid(d.get('employee_id'))
    files_available = _files_available(record)
    d['files_available'] = files_available
    # 보관 상태(status/expires_at/연장 잔여)는 프런트 배지·연장 다이얼로그가 쓴다.
    folder = retention_service.work_folder_of(record, _USER_CONNECTION_DIR)
    d['retention'] = retention_service.retention_state(
        record, folder,
        files_available=files_available, now=datetime.now(),
    )
    return _enrich_legacy_doublepipe_payload(d)


def _ordered_analysis_rows(db: Session, query, *, skip: int = 0, limit: int | None = None):
    """created_at 내림차순 정렬 결과를 안전하게 가져온다(MySQL 정렬 버퍼 회피).

    ⚠ analysis 테이블에는 input_info / result_info JSON 컬럼이 있다. MySQL 은 filesort 시
    **선택한 모든 컬럼을 정렬 버퍼에 담으므로**, ORM 행 전체를 ORDER BY 로 가져오면 행 하나가
    sort_buffer_size 를 넘겨 `(1038, 'Out of sort memory')` 로 터진다(운영 145 실측).
    컬럼이 하나만 늘어도 한계를 넘길 수 있어, 정렬은 항상 id + created_at 만으로 하고
    본문은 id 로 되가져온 뒤 원래 순서를 복원한다. 쿼리 2번으로 끝나므로 N+1 이 아니다.
    """
    id_query = query.with_entities(models.Analysis.id).order_by(
        models.Analysis.created_at.desc(), models.Analysis.id.desc()
    ).offset(skip)
    if limit is not None:
        id_query = id_query.limit(limit)
    ids = [row[0] for row in id_query.all()]
    if not ids:
        return []
    rows = db.query(models.Analysis).filter(models.Analysis.id.in_(ids)).all()
    position = {pk: index for index, pk in enumerate(ids)}
    rows.sort(key=lambda r: position[r.id])
    return rows


def _apply_analysis_filters(
    query,
    *,
    search: Optional[str] = None,
    program_name: Optional[str] = None,
    status: Optional[str] = None,
    date_from: Optional[_date] = None,
    date_to: Optional[_date] = None,
):
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(or_(
            models.Analysis.project_name.ilike(term),
            models.Analysis.program_name.ilike(term),
            models.Analysis.employee_id.ilike(term),
        ))
    if program_name and program_name != "All":
        query = query.filter(models.Analysis.program_name == program_name)
    if status and status != "All":
        query = query.filter(models.Analysis.status == status)
    if date_from:
        query = query.filter(models.Analysis.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        query = query.filter(models.Analysis.created_at <= datetime.combine(date_to, datetime.max.time()))
    return query


def _analysis_summary(query) -> dict:
    rows = query.all()
    total = len(rows)
    success = sum(1 for r in rows if r.status == "Success")
    module_count = {}
    expired_files = 0
    expiring_soon = 0
    pinned_files = 0
    now = datetime.now()
    seven_days_ago = now - timedelta(days=7)
    prev_seven_days_ago = now - timedelta(days=14)
    this_week = 0
    prev_week = 0

    for r in rows:
        module_count[r.program_name or "Unknown"] = module_count.get(r.program_name or "Unknown", 0) + 1
        files_available = _files_available(r)
        if not files_available:
            expired_files += 1
        else:
            # 파일이 남은 기록만 핀/임박으로 나눈다(expired 와 겹치지 않는다).
            folder = retention_service.work_folder_of(r, _USER_CONNECTION_DIR)
            state = retention_service.classify(
                r, folder, files_available=True, now=now,
            )
            if state == "pinned":
                pinned_files += 1
            elif state == "expiring":
                expiring_soon += 1
        if r.created_at:
            created = r.created_at.replace(tzinfo=None) if getattr(r.created_at, "tzinfo", None) else r.created_at
            if created >= seven_days_ago:
                this_week += 1
            elif prev_seven_days_ago <= created < seven_days_ago:
                prev_week += 1

    module_entries = sorted(module_count.items(), key=lambda item: item[1], reverse=True)
    return {
        "total": total,
        "success": success,
        "successRate": round((success / total) * 100) if total else 0,
        "thisWeek": this_week,
        "weekDelta": this_week - prev_week,
        "topModule": module_entries[0][0] if module_entries else None,
        "topModuleCount": module_entries[0][1] if module_entries else 0,
        "moduleEntries": module_entries,
        "expiredFiles": expired_files,
        "availableFiles": total - expired_files,
        # Plan B — availableFiles 의 부분집합(핀 / 만료 D-7 이내).
        "expiringSoon": expiring_soon,
        "pinnedFiles": pinned_files,
    }


def _analysis_management_summary(query, users_by_employee_id: dict, db: Optional[Session] = None) -> Optional[dict]:
    rows = [r for r in query.all() if not getattr(users_by_employee_id.get(_norm_eid(r.employee_id)), "is_developer", False)]
    if not rows:
        return None
    # 권상 App 세부 검토는 부모 App 한 줄로 합산하고 steps 로 나눠 보여 준다.
    parent_programs = usage_rollup.load_parent_programs(db, rows) if db is not None else {}

    rows.sort(key=lambda r: r.created_at or datetime.min)
    total = len(rows)
    first_date = rows[0].created_at.replace(tzinfo=None) if getattr(rows[0].created_at, "tzinfo", None) else rows[0].created_at
    last_date = rows[-1].created_at.replace(tzinfo=None) if getattr(rows[-1].created_at, "tzinfo", None) else rows[-1].created_at
    covered_days = max(1, (last_date.date() - first_date.date()).days + 1)

    program_map = {}
    user_map = {}
    dept_map = {}
    day_count_map = {}
    hour_buckets = [0] * 24
    weekday_buckets = [0] * 7

    for row in rows:
        created_at = row.created_at.replace(tzinfo=None) if getattr(row.created_at, "tzinfo", None) else row.created_at
        program_name = usage_rollup.rollup_program(row, parent_programs)
        employee_id = _norm_eid(row.employee_id) or "UNKNOWN"
        user = users_by_employee_id.get(employee_id)
        department = user.department if user and user.department else "Unknown"
        user_name = user.name if user else "Deleted User"
        day_key = created_at.date().isoformat()

        program = program_map.setdefault(program_name, {"name": program_name, "count": 0, "users": set(), "lastRun": None, "steps": {}})
        program["count"] += 1
        program["users"].add(employee_id)
        usage_rollup.add_step(program["steps"], row.program_name, success=row.status == "Success", employee_id=employee_id)
        if not program["lastRun"] or created_at > program["lastRun"]:
            program["lastRun"] = created_at

        user_row = user_map.setdefault(employee_id, {
            "employee_id": employee_id,
            "name": user_name,
            "dept": department,
            "count": 0,
            "programs": set(),
            "firstRun": None,
            "lastRun": None,
        })
        user_row["count"] += 1
        user_row["programs"].add(program_name)
        if not user_row["firstRun"] or created_at < user_row["firstRun"]:
            user_row["firstRun"] = created_at
        if not user_row["lastRun"] or created_at > user_row["lastRun"]:
            user_row["lastRun"] = created_at

        dept_map[department] = dept_map.get(department, 0) + 1
        day_count_map[day_key] = day_count_map.get(day_key, 0) + 1
        hour_buckets[created_at.hour] += 1
        weekday_buckets[created_at.weekday()] += 1

    program_rows = sorted([
        {
            **{k: v for k, v in p.items() if k not in ("users", "lastRun", "steps")},
            "share": round((p["count"] / total) * 100),
            "userCount": len(p["users"]),
            # 세부 검토 내역 — 합산 대상 App 에서만 채워지고 나머지는 빈 리스트
            "steps": usage_rollup.serialize_steps(p["steps"], p["count"]),
            "lastRunLabel": p["lastRun"].strftime("%Y-%m-%d %H:%M:%S") if p["lastRun"] else "-",
        }
        for p in program_map.values()
    ], key=lambda p: p["count"], reverse=True)

    user_rows = sorted([
        {
            **{k: v for k, v in u.items() if k not in ("programs", "firstRun", "lastRun")},
            "share": round((u["count"] / total) * 100),
            "programCount": len(u["programs"]),
            "lastRunLabel": u["lastRun"].strftime("%Y-%m-%d %H:%M:%S") if u["lastRun"] else "-",
            "firstRunIso": u["firstRun"].isoformat() if u["firstRun"] else None,
        }
        for u in user_map.values()
    ], key=lambda u: u["count"], reverse=True)

    trend_items = sorted(day_count_map.items(), key=lambda item: item[0])[-14:]
    max_day = max(day_count_map.values()) if day_count_map else 0
    peak_hour_index = max(range(24), key=lambda idx: hour_buckets[idx])
    cutoff = first_date + (last_date - first_date) * 0.7
    new_users = sum(1 for u in user_map.values() if u["firstRun"] and u["firstRun"] >= cutoff)
    weekday_labels = ["월", "화", "수", "목", "금", "토", "일"]

    return {
        "total": total,
        "activePrograms": len(program_map),
        "activeUsers": len(user_map),
        "activeDepartments": len(dept_map),
        "newUsers": new_users,
        "avgPerDay": f"{total / covered_days:.1f}",
        "maxDay": max_day,
        "coveredDays": covered_days,
        "busiestProgram": program_rows[0] if program_rows else None,
        "peakHour": f"{peak_hour_index:02d}시" if hour_buckets[peak_hour_index] else "-",
        "programRows": program_rows,
        "userRows": user_rows,
        "topPrograms": program_rows[:8],
        "topUsers": user_rows[:8],
        "trendData": [{"date": datetime.fromisoformat(day).strftime("%b %d"), "count": count} for day, count in trend_items],
        "hourData": [{"hour": f"{hour:02d}시", "count": count} for hour, count in enumerate(hour_buckets)],
        "weekdayData": [{"name": name, "count": weekday_buckets[index]} for index, name in enumerate(weekday_labels)],
        "deptData": sorted([{"name": name, "count": count} for name, count in dept_map.items()], key=lambda d: d["count"], reverse=True)[:8],
    }


def _program_usage_detail(program_name: str, rows: list, users_by_employee_id: dict) -> dict:
    """
    단일 프로그램(App)의 상세 사용 통계를 집계한다.
    _analysis_management_summary와 동일한 버킷 로직을 프로그램 하나로 한정한 형태로,
    반환 차트 데이터(trend/hour/weekday/dept)는 대시보드와 같은 shape라 동일 컴포넌트로 렌더된다.
    """
    weekday_labels = ["월", "화", "수", "목", "금", "토", "일"]

    def _naive(dt):
        return dt.replace(tzinfo=None) if getattr(dt, "tzinfo", None) else dt

    total = len(rows)
    success = sum(1 for r in rows if r.status == "Success")
    # 사용자가 스스로 중단한 작업(Cancelled)은 프로그램의 실패가 아니다.
    # fail 에서 빼고 성공률 분모에서도 제외한다 — 빼지 않으면 중단을 많이 한 사용자일수록
    # 그 App 의 성공률이 낮아 보인다(Plan D 로 status 어휘에 Cancelled 가 늘면서 생긴 문제).
    cancelled = sum(1 for r in rows if r.status == "Cancelled")
    fail = total - success - cancelled
    rated_total = total - cancelled

    user_map = {}
    dept_map = {}
    day_count_map = {}
    hour_buckets = [0] * 24
    weekday_buckets = [0] * 7
    first_dt = None
    last_dt = None
    records = []
    steps: dict = {}

    for row in rows:
        created_at = _naive(row.created_at) if row.created_at else None
        employee_id = _norm_eid(row.employee_id) or "UNKNOWN"
        user = users_by_employee_id.get(employee_id)
        department = user.department if user and user.department else "Unknown"
        user_name = user.name if user else "Deleted User"
        is_success = row.status == "Success"

        u = user_map.setdefault(employee_id, {
            "employee_id": employee_id, "name": user_name, "dept": department,
            "count": 0, "success": 0, "cancelled": 0, "firstRun": None, "lastRun": None,
        })
        u["count"] += 1
        if is_success:
            u["success"] += 1
        elif row.status == "Cancelled":
            u["cancelled"] += 1

        dept_map[department] = dept_map.get(department, 0) + 1
        usage_rollup.add_step(steps, row.program_name, success=is_success, employee_id=employee_id)

        if created_at:
            if not u["firstRun"] or created_at < u["firstRun"]:
                u["firstRun"] = created_at
            if not u["lastRun"] or created_at > u["lastRun"]:
                u["lastRun"] = created_at
            day_key = created_at.date().isoformat()
            day_count_map[day_key] = day_count_map.get(day_key, 0) + 1
            hour_buckets[created_at.hour] += 1
            weekday_buckets[created_at.weekday()] += 1
            if not first_dt or created_at < first_dt:
                first_dt = created_at
            if not last_dt or created_at > last_dt:
                last_dt = created_at

        records.append({
            "id": row.id,
            "project_name": row.project_name or "",
            "employee_id": employee_id,
            "userName": user_name,
            "dept": department,
            "status": row.status or "Unknown",
            "created_at": row.created_at.isoformat() if row.created_at else None,
            # 권상 App 의 세부 검토 표기(자세안정성 평가 등). 그 밖의 App 은 None.
            "step": usage_rollup.step_label(row.program_name),
        })

    records.sort(key=lambda r: r["created_at"] or "", reverse=True)

    user_ranking = sorted([
        {
            "employee_id": u["employee_id"],
            "name": u["name"],
            "dept": u["dept"],
            "count": u["count"],
            # count 는 총 실행 건수(취소 포함)지만, 성공률 분모에서는 취소를 뺀다.
            "successRate": (
                round((u["success"] / (u["count"] - u["cancelled"])) * 100)
                if u["count"] - u["cancelled"] else 0
            ),
            "share": round((u["count"] / total) * 100) if total else 0,
            "firstRunLabel": u["firstRun"].strftime("%Y-%m-%d") if u["firstRun"] else "-",
            "lastRunLabel": u["lastRun"].strftime("%Y-%m-%d %H:%M") if u["lastRun"] else "-",
        }
        for u in user_map.values()
    ], key=lambda u: (u["count"], u["employee_id"]), reverse=True)

    covered_days = 1
    if first_dt and last_dt:
        covered_days = max(1, (last_dt.date() - first_dt.date()).days + 1)
    peak_hour_index = max(range(24), key=lambda idx: hour_buckets[idx]) if total else 0
    trend_items = sorted(day_count_map.items(), key=lambda item: item[0])[-30:]

    summary = {
        "total": total,
        "success": success,
        "fail": fail,
        "cancelled": cancelled,
        "successRate": round((success / rated_total) * 100) if rated_total else 0,
        "userCount": len(user_map),
        "deptCount": len(dept_map),
        "coveredDays": covered_days,
        "avgPerDay": f"{total / covered_days:.1f}" if total else "0.0",
        "firstRunLabel": first_dt.strftime("%Y-%m-%d") if first_dt else "-",
        "lastRunLabel": last_dt.strftime("%Y-%m-%d %H:%M") if last_dt else "-",
        "peakHour": f"{peak_hour_index:02d}시" if total and hour_buckets[peak_hour_index] else "-",
    }

    return {
        "programName": program_name,
        "summary": summary,
        # 세부 검토별 건수 — 권상 App 에서만 채워진다(나머지는 빈 리스트)
        "stepBreakdown": usage_rollup.serialize_steps(steps, total),
        "userRanking": user_ranking,
        "records": records,
        "trendData": [{"date": datetime.fromisoformat(day).strftime("%b %d"), "count": count} for day, count in trend_items],
        "hourData": [{"hour": f"{hour:02d}시", "count": count} for hour, count in enumerate(hour_buckets)],
        "weekdayData": [{"name": name, "count": weekday_buckets[index]} for index, name in enumerate(weekday_labels)],
        "deptData": sorted([{"name": name, "count": count} for name, count in dept_map.items()], key=lambda d: d["count"], reverse=True)[:8],
    }


@router.get("/analysis/history/{employee_id}")
def get_analysis_history(
    employee_id: str,
    skip: int = Query(0, ge=0, description="건너뛸 항목 수"),
    limit: int = Query(50, ge=1, le=100000, description="반환할 최대 항목 수"),
    search: Optional[str] = Query(None),
    program_name: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    file_status: Optional[str] = Query(None),
    include_summary: bool = Query(False),
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """
    특정 사용자의 해석 이력을 최신순으로 조회합니다. 페이지네이션 지원.
    """
    _verify_employee_self(employee_id, current_user)
    # 샘플 실행(WorkbenchSample)은 사용 기록에서 제외 — 신규 사용자 학습용
    # 내부 하위 단계(ModuleStability·UnitStructuralAnalysis)는 부모 SidePassage/GroupModuleUnit
    # 프로젝트에 포함된 작업이므로 별도 프로젝트로 노출하지 않는다(items·summary 모두 제외).
    base_q = db.query(models.Analysis).filter(
        models.Analysis.employee_id == employee_id,
        models.Analysis.source != SAMPLE_SOURCE_TAG,
        models.Analysis.program_name.notin_(INTERNAL_SUBSTEP_PROGRAMS),
    )
    base_q = _apply_analysis_filters(base_q, search=search, program_name=program_name, status=status)
    summary = _analysis_summary(base_q) if include_summary else None

    if file_status and file_status != "All":
        now = datetime.now()
        base_dir = _USER_CONNECTION_DIR

        def _matches(record) -> bool:
            available = _files_available(record)
            # UI 의 'available' 은 기존 의미 그대로 '파일이 남아 있는 상태 전체'(핀·임박 포함)다.
            if file_status == "available":
                return available
            folder = retention_service.work_folder_of(record, base_dir)
            return retention_service.classify(
                record, folder, files_available=available, now=now,
            ) == file_status

        filtered = [r for r in _ordered_analysis_rows(db, base_q) if _matches(r)]
        total = len(filtered)
        history = filtered[skip:skip + limit]
    else:
        total = base_q.count()
        history = _ordered_analysis_rows(db, base_q, skip=skip, limit=limit)
    items = [_serialize_analysis(r) for r in history]
    _attach_logbook_sent(db, items, owner=employee_id)
    return {"total": total, "skip": skip, "limit": limit, "items": items, "summary": summary}


def _attach_logbook_sent(db: Session, items: list[dict], *, owner: str) -> None:
    """LogBook 82 — 이 페이지의 해석 중 **본인이** LogBook 으로 보낸 것에 `logbook_sent_at`(마지막으로 보낸 때)을 단다.
    My Projects 의 'LogBook 보관됨' 표시와 '보관함 열기'용. 관리자가 All Projects 에서 보낸 것은 관리자 이름의 자료라
    본인 보관함에 없으므로 세지 않는다. 실패한 시도도 세지 않고, 'blocked'(모두 이미 LogBook 에 있음)는 센다.
    정렬 없이 analysis_id 로 묶기만 해 MySQL 정렬 버퍼 문제가 없다. 쿼리 1번."""
    ids = [it["id"] for it in items if it.get("id") is not None]
    if not ids:
        return
    E = models.LogbookExport
    sent = dict(db.query(E.analysis_id, func.max(E.created_at))
                .filter(E.analysis_id.in_(ids), E.state != "failed",
                        func.lower(E.sent_by) == (owner or "").strip().lower())
                .group_by(E.analysis_id).all())
    for it in items:
        at = sent.get(it.get("id"))
        it["logbook_sent_at"] = at.isoformat() if at else None


@router.get("/analysis/all")
def get_all_analysis_history(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100000),
    search: Optional[str] = Query(None),
    date_from: Optional[_date] = Query(None),
    date_to: Optional[_date] = Query(None),
    include_summary: bool = Query(False),
    db: Session = Depends(database.get_db),
    _admin: str = Depends(require_admin),
):
    """
    관리자용 전체 해석 이력을 최신순으로 조회합니다. 페이지네이션 지원.
    상한 le=100000 — 통계 대시보드가 전체 이력을 받아 집계하기 위함.
    """
    # 샘플 실행(WorkbenchSample)은 통계·전체 이력에서 제외
    base_q = db.query(models.Analysis).filter(models.Analysis.source != SAMPLE_SOURCE_TAG)
    base_q = _apply_analysis_filters(base_q, search=search, date_from=date_from, date_to=date_to)
    users = db.query(models.User).all()
    users_by_employee_id = {_norm_eid(u.employee_id): u for u in users}
    summary = _analysis_management_summary(base_q, users_by_employee_id, db) if include_summary else None
    total = base_q.count()
    items = _ordered_analysis_rows(db, base_q, skip=skip, limit=limit)
    serialized = []
    for item in items:
        payload = _serialize_analysis(item)
        user = users_by_employee_id.get(_norm_eid(item.employee_id))
        payload.update({
            "department": user.department if user and user.department else "Unknown",
            "userName": user.name if user else "Deleted User",
            "isDeveloper": bool(user.is_developer) if user else False,
        })
        serialized.append(payload)
    return {"total": total, "skip": skip, "limit": limit, "items": serialized, "summary": summary}


@router.get("/analysis/stats/program/{program_name}")
def get_program_usage_detail(
    program_name: str,
    date_from: Optional[_date] = Query(None),
    date_to: Optional[_date] = Query(None),
    aliases: Optional[str] = Query(None),
    db: Session = Depends(database.get_db),
    _admin: str = Depends(require_admin),
):
    """
    관리자용: 특정 프로그램(App)의 상세 사용 통계.
    Analysis Management 대시보드의 '프로그램별 사용 통계' 행 클릭 시 모달에 표시한다.

    필터 기준은 대시보드 요약(_analysis_management_summary)과 동일하게
    샘플(WorkbenchSample) 제외 + 개발자(is_developer) 제외를 적용하므로,
    클릭한 행의 '실행' 수와 모달 총계가 정확히 일치한다.
    """
    # A dashboard summary row is keyed by the exact persisted program_name, so its
    # detail view must start with that exact value. Callers that intentionally
    # represent one app with historical aliases may still request them explicitly.
    program_names = [program_name]
    if aliases:
        program_names.extend(name.strip() for name in aliases.split("|") if name.strip())
    program_names = list(dict.fromkeys(program_names))

    base_q = db.query(models.Analysis).filter(
        models.Analysis.source != SAMPLE_SOURCE_TAG,
        models.Analysis.program_name.in_(program_names),
    )
    base_q = _apply_analysis_filters(base_q, date_from=date_from, date_to=date_to)

    users = db.query(models.User).all()
    users_by_employee_id = {_norm_eid(u.employee_id): u for u in users}

    rows = base_q.all()
    # 세부 검토 이름으로 직접 요청하면(부모를 못 찾은 잔여 행) 요약과 같게 부모가 없는 것만 남긴다.
    if any(usage_rollup.is_substep(r.program_name) for r in rows):
        own_parents = usage_rollup.load_parent_programs(db, rows)
        rows = [r for r in rows if usage_rollup.is_substep(usage_rollup.rollup_program(r, own_parents))
                or not usage_rollup.is_substep(r.program_name)]

    # 권상 App 은 대시보드 요약과 같게 세부 검토 레코드를 합산한다(행 '실행' 수 = 모달 총계).
    rollup_targets = set(program_names) & set(usage_rollup.ROLLUP_PARENTS)
    if rollup_targets:
        sub_q = db.query(models.Analysis).filter(
            models.Analysis.source != SAMPLE_SOURCE_TAG,
            models.Analysis.program_name.in_(usage_rollup.SUBSTEP_PROGRAMS),
        )
        sub_q = _apply_analysis_filters(sub_q, date_from=date_from, date_to=date_to)
        sub_rows = sub_q.all()
        parents = usage_rollup.load_parent_programs(db, sub_rows)
        rows.extend(r for r in sub_rows if usage_rollup.rollup_program(r, parents) in rollup_targets)

    rows = [
        r for r in rows
        if not getattr(users_by_employee_id.get(_norm_eid(r.employee_id)), "is_developer", False)
    ]
    return _program_usage_detail(program_name, rows, users_by_employee_id)


@router.get("/download")
def download_file(filepath: str, req: Request, db: Session = Depends(database.get_db), employee_id: str = Depends(require_auth)):
    """
    지정된 경로의 파일을 다운로드합니다.
    보안: userConnection/ 디렉터리 내 파일만 허용합니다.
    """
    decoded_path = _normalize_userconnection_path(filepath)
    assert_current_user_can_access_path(decoded_path, employee_id, db, _ALLOWED_DOWNLOAD_BASE)
    # 폴더도 404 — Windows 에서 폴더를 open() 하면 PermissionError 라 아래 '쓰는 중' 409 로 잘못 나간다
    if not os.path.isfile(decoded_path):
        raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다.")
    filename = os.path.basename(decoded_path)
    # FileResponse 는 Content-Length 를 디스크 크기(stat)로 보낸다. 회사 DRM 이 해석 산출물(xlsx 등)을 +4096B 로
    # 감싸면 이 프로세스의 read() 바이트 수와 stat 이 달라 Chromium 이 ERR_CONTENT_LENGTH_MISMATCH 로 끊고,
    # 화면에는 'Network Error' 만 보인다(2026-10-26 이중관 보고서 다운로드 실패). 길이를 단정하지 않고 읽은 만큼 보낸다.
    # 갓 만든 산출물은 DRM 이 감싸는 몇 초 동안 잠겨 있을 수 있다 — 응답을 시작하기 전에 열어 보고, 못 열면
    # CORS 헤더 없는 500(화면엔 또 'Network Error') 대신 다시 시도하라는 409 를 준다.
    try:
        handle = open(decoded_path, "rb")
    except PermissionError:
        raise HTTPException(status_code=409, detail="파일을 아직 쓰는 중입니다. 몇 초 뒤 다시 받아 주세요.")
    # 실제로 열린 뒤에만 기록한다(409 로 다시 누를 때마다 쌓이지 않게)
    log_activity(
        db, "FILE_DOWNLOAD",
        employee_id=employee_id,
        action_detail={"filename": filename, "filepath": filepath},
        ip_address=req.client.host if req.client else None,
    )
    return StreamingResponse(
        _iter_download_file(handle),
        media_type='application/octet-stream',
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(filename)}"},
    )


def _iter_download_file(handle, chunk_size: int = 1024 * 1024):
    with handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            yield chunk


@router.get("/download/program/{filename}")
def download_program(filename: str, req: Request, db: Session = Depends(database.get_db), employee_id: str = Depends(require_auth)):
    """
    배포용 프로그램 파일을 다운로드합니다.
    파일 위치 우선순위:
      1) _EXTERNAL_PROGRAM_PATHS 화이트리스트 (네트워크/공유 폴더 등 외부 경로)
      2) DownloadProgram/ 로컬 디렉터리 (path traversal 차단)
    """
    safe_name = os.path.basename(filename)

    # 1) 외부 화이트리스트 우선 매칭
    file_path = _EXTERNAL_PROGRAM_PATHS.get(safe_name)
    if not file_path:
        # 2) 로컬 DownloadProgram/ fallback
        file_path = os.path.abspath(os.path.join(_PROGRAM_DOWNLOAD_DIR, safe_name))
        if not _is_within_dir(_PROGRAM_DOWNLOAD_DIR, file_path):
            raise HTTPException(status_code=403, detail="접근 권한이 없는 경로입니다.")

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다. 관리자에게 문의하세요.")
    log_activity(
        db, "PROGRAM_DOWNLOAD",
        employee_id=employee_id,
        action_detail={"filename": safe_name},
        ip_address=req.client.host if req.client else None,
    )
    return FileResponse(path=file_path, filename=safe_name, media_type='application/octet-stream')


@router.get("/analysis/export-xlsx")
def export_assessment_xlsx(
    json_path: str,
    req: Request,
    db: Session = Depends(database.get_db),
    employee_id: str = Depends(require_auth),
):
    """
    TrussAssessment JSON 결과를 XLSX로 변환하여 반환합니다.
    openpyxl로 메모리(BytesIO)에서만 생성하므로 디스크에 저장되지 않아
    회사 DRM 소프트웨어의 자동 암호화를 피할 수 있습니다.
    """
    decoded_path = _normalize_userconnection_path(json_path)
    assert_current_user_can_access_path(decoded_path, employee_id, db, _ALLOWED_DOWNLOAD_BASE)
    if not os.path.exists(decoded_path):
        raise HTTPException(status_code=404, detail="JSON 파일을 찾을 수 없습니다.")

    base_name = os.path.splitext(os.path.basename(decoded_path))[0]
    xlsx_filename = f"{base_name}_Results.xlsx"

    try:
        xlsx_bytes = _json_to_xlsx_bytes(decoded_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Excel 변환 중 오류가 발생했습니다.")

    log_activity(
        db,
        "EXPORT_XLSX",
        employee_id=employee_id,
        action_detail={"filename": xlsx_filename, "json_path": json_path},
        ip_address=req.client.host if req.client else None,
    )

    return StreamingResponse(
        io.BytesIO(xlsx_bytes),
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="{xlsx_filename}"'}
    )


# ==================== Usage Report (Daily/Weekly/Monthly) ====================

from ..services import usage_report_service as _urs
from ..usage_report_schemas import UsageReportResponse
from datetime import date as _DateType


@router.get("/analysis/report", response_model=UsageReportResponse)
def get_usage_report(
    period: str = Query(..., description="daily | weekly | monthly"),
    date: Optional[_DateType] = Query(None, description="기간이 속하는 날짜 (YYYY-MM-DD)"),
    db: Session = Depends(database.get_db),
    _admin: str = Depends(require_admin),
):
    """관리자 전용 D/W/M 사용량 리포트."""
    try:
        bounds = _urs.resolve_period(period, date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    current = _urs.aggregate_period(db, period, bounds.start, bounds.end)
    previous = _urs.aggregate_period(db, period, bounds.prev_start, bounds.prev_end)
    deltas = _urs.compute_deltas(current, previous)

    return {
        "period": {
            "type": bounds.type,
            "start": bounds.start,
            "end": bounds.end,
            "label": bounds.label,
        },
        "previous": {
            "start": bounds.prev_start,
            "end": bounds.prev_end,
            "label": bounds.prev_label,
        },
        "summary": {k: current[k] for k in (
            "total", "activePrograms", "activeUsers", "activeDepartments",
            "avgPerDay", "maxDay", "busiestProgram", "peakHour", "newUsers",
        )},
        "deltas": deltas,
        "programs": current["programs"],
        "users": current["users"],
        "departments": current["departments"],
        "timeBuckets": current["timeBuckets"],
    }


@router.get("/analysis/report/export-xlsx")
def export_usage_report_xlsx(
    period: str = Query(...),
    date: Optional[_DateType] = Query(None),
    db: Session = Depends(database.get_db),
    _admin: str = Depends(require_admin),
):
    try:
        bounds = _urs.resolve_period(period, date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    current = _urs.aggregate_period(db, period, bounds.start, bounds.end)
    previous = _urs.aggregate_period(db, period, bounds.prev_start, bounds.prev_end)
    deltas = _urs.compute_deltas(current, previous)

    try:
        buf = _urs.build_report_xlsx(bounds, current, previous, deltas)
    except Exception as e:
        raise HTTPException(status_code=500, detail="Excel 생성 중 오류가 발생했습니다.") from e

    fname = (
        f"WorkBench_UsageReport_{period.capitalize()}_"
        f"{bounds.start.date().strftime('%Y%m%d')}_{bounds.end.date().strftime('%Y%m%d')}.xlsx"
    )
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ==================== DrawingToAnalysis ====================

@router.post("/analysis/drawing-to-analysis/request")
async def request_drawing_to_analysis(
    pdf_file: UploadFile = File(...),
    employee_id: str = Form(...),
    mesh_size: float = Form(10.0),
    source: str = Form("Workbench"),
    mode: Optional[str] = Form(None),
    page: Optional[int] = Form(None),
    current_user: str = Depends(require_auth),
):
    """DrawingToAnalysis 작업을 요청받아 PDF를 저장하고 BDF 변환 작업을 실행합니다.

    mode 미지정 시 파일명으로 자동 분기. support 는 SU-145 이름일 때만(그 밖은 'lug' 로 바꿔 응답 mode 에 싣는다).
    page: 새 러그 엔진(lugshell)이 읽을 쪽 번호(1부터, 표준집처럼 여러 쪽 PDF). 옛 엔진·support 는 무시.
    """
    _verify_employee_self(employee_id, current_user)
    if page is not None and page < 1:
        raise HTTPException(status_code=400, detail="쪽 번호는 1 이상이어야 합니다.")
    fname = pdf_file.filename or ""
    if not fname.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDF 파일만 업로드 가능합니다.")

    # mode 결정 — 화면이 보낸 값이 있어도 support 는 SU-145 이름일 때만(옛 엔진은 도면을 안 읽고 SU-145 모델을 낸다)
    from ..services import drawing_book
    if mode:
        resolved_mode = mode.lower()
        if resolved_mode not in ("lug", "support"):
            raise HTTPException(status_code=400, detail=f"알 수 없는 mode: {mode}")
        if resolved_mode == "support" and not drawing_book.support_engine_allowed_for_name(fname):
            resolved_mode = "lug"
    else:
        resolved_mode = _resolve_drawing_mode(fname)

    work_dir, timestamp = make_work_dir(employee_id, "DrawingToAnalysis")
    pdf_path = await save_upload(pdf_file, work_dir, error_prefix="PDF 저장 오류")
    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))

    job_id = submit_analysis_job(
        task_execute_drawing_to_analysis,
        pdf_path, work_dir, exe_path, employee_id, timestamp, source, mesh_size, resolved_mode, page,
        queue_message="변환 대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "mode": resolved_mode}


@router.post("/analysis/drawing-to-analysis/image/request")
async def request_drawing_image_to_analysis(
    image_file: UploadFile = File(...),
    employee_id: str = Form(...),
    mesh_size: float = Form(10.0),
    reference_length_mm: Optional[float] = Form(None),
    source: str = Form("Workbench-Image"),
    current_user: str = Depends(require_auth),
):
    """JPG/PNG 도면 이미지를 업로드하여 반자동 ImageToAnalysis 작업을 실행합니다."""
    _verify_employee_self(employee_id, current_user)
    fname = image_file.filename or ""
    ext = os.path.splitext(fname)[1].lower()
    if ext not in {".png", ".jpg", ".jpeg"}:
        raise HTTPException(status_code=400, detail="PNG 또는 JPG 파일만 업로드 가능합니다.")

    work_dir, timestamp = make_work_dir(employee_id, "DrawingToAnalysis")
    image_path = await save_upload(
        image_file,
        work_dir,
        error_prefix="이미지 저장 오류",
        allowed_extensions={".png", ".jpg", ".jpeg"},
        max_bytes=50 * 1024 * 1024,
    )
    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))

    job_id = submit_analysis_job(
        task_execute_drawing_image_to_analysis,
        image_path, work_dir, exe_path, employee_id, timestamp, source, mesh_size, reference_length_mm,
        queue_message="이미지 변환 대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "mode": "lug", "image": os.path.basename(image_path)}


@router.post("/analysis/drawing-to-analysis/upload")
async def drawing_to_analysis_upload(
    pdf_file: UploadFile = File(...),
    employee_id: str = Depends(require_auth),
):
    """DrawingToAnalysis (개발 중) — PDF 1개를 userConnection 폴더에 저장만 한다.

    변환 로직은 아직 없음. 업로드 동작 검증용 임시 엔드포인트.
    """
    fname = pdf_file.filename or ""
    if not fname.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDF 파일만 업로드 가능합니다.")
    work_dir, timestamp = make_work_dir(employee_id, "DrawingToAnalysis")
    saved_path = await save_upload(pdf_file, work_dir, error_prefix="PDF 저장 오류")
    return {
        "ok": True,
        "filename": os.path.basename(saved_path),
        "saved_path": saved_path,
        "work_dir": work_dir,
        "timestamp": timestamp,
    }


# -------------------- 도면 PDF 카탈로그 --------------------
# 관리자가 HiTessWorkBenchBackEnd/InHouseProgram/DrawingToAnalysis/PdfCatalogue/
# 폴더에 PDF를 둬두면 사용자가 워크벤치에서 둘러보고 그 PDF로 변환을 실행할 수 있다.
# (DrawingToAnalysis.exe 가 있는 InHouseProgram 폴더 하위에 함께 둠)

_DRAWING_CATALOGUE_DIR = os.path.abspath(os.path.join(
    _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "PdfCatalogue"
))


def _resolve_catalogue_pdf(filename: str) -> str:
    """카탈로그 폴더 내부의 PDF 경로를 안전하게 해석한다. 경로 탈출 방지."""
    safe = os.path.basename(filename or "")
    if not safe.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDF 파일명이 아닙니다.")
    target = os.path.abspath(os.path.join(_DRAWING_CATALOGUE_DIR, safe))
    if not _is_within_dir(_DRAWING_CATALOGUE_DIR, target):
        raise HTTPException(status_code=400, detail="잘못된 파일 경로입니다.")
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="카탈로그에 해당 PDF가 없습니다.")
    return target


def _categorize_catalogue_filename(filename: str) -> tuple[str, str]:
    """카탈로그 PDF 파일명을 (category, label) 로 변환한다.

    규칙: stem(확장자 제외)을 '_' 로 분리, 첫 토큰 = 카테고리, 나머지 = '-' 로 연결한 라벨.
      'Lug_L_25.pdf'      → ('Lug',     'L-25')
      'Bracket_BR_01.pdf' → ('Bracket', 'BR-01')
      'Single.pdf'        → ('Other',   'Single')
    """
    stem = os.path.splitext(os.path.basename(filename))[0]
    parts = stem.split('_')
    if len(parts) >= 2 and parts[0]:
        return parts[0], '-'.join(parts[1:])
    return 'Other', stem


def _resolve_drawing_mode(filename: str) -> str:
    """파일 이름에서 DrawingToAnalysis 엔진 모드를 결정한다(카테고리만이 아니라 전체 이름을 넘길 것).

    'support'·'BS_' 이름이면서 SU-145 인 도면 → 'support' (옛 엔진이 실제로 맞는 유일한 도면)
    그 외 (다른 BLOCK SUPPORT 포함)          → 'lug' (새 러그 엔진 — 모르는 도면이면 '지원 안 함' 으로 정직하게 끝난다)
    프론트 `utils/drawingMode.js` 가 같은 규칙의 사본이다.
    """
    from ..services import drawing_book
    c = os.path.basename(filename or "").lower()
    looks_support = "support" in c or c.startswith("bs_") or c.startswith("bs.") or c == "bs"
    if looks_support and drawing_book.support_engine_allowed_for_name(c):
        return "support"
    return "lug"


@router.get("/analysis/drawing-to-analysis/catalogue")
async def list_drawing_catalogue(current_user: str = Depends(require_auth)):
    """카탈로그 폴더의 PDF 목록 반환.

    응답:
      {
        items: [{ filename, category, label, size_bytes, page_count|None }],
        categories: [{ name, count }],
        catalogue_dir: str
      }
    """
    os.makedirs(_DRAWING_CATALOGUE_DIR, exist_ok=True)
    try:
        names = sorted(os.listdir(_DRAWING_CATALOGUE_DIR))
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"카탈로그 폴더 읽기 실패: {e}")

    items = []
    counts: dict[str, int] = {}
    for name in names:
        if not name.lower().endswith(".pdf"):
            continue
        full = os.path.join(_DRAWING_CATALOGUE_DIR, name)
        if not os.path.isfile(full):
            continue
        page_count = None
        try:
            import fitz
            with fitz.open(full) as doc:
                page_count = doc.page_count
        except Exception:
            page_count = None
        category, label = _categorize_catalogue_filename(name)
        items.append({
            "filename":   name,
            "category":   category,
            "label":      label,
            "size_bytes": os.path.getsize(full),
            "page_count": page_count,
        })
        counts[category] = counts.get(category, 0) + 1

    categories = [{"name": c, "count": n} for c, n in sorted(counts.items())]
    return {
        "items": items,
        "categories": categories,
        "catalogue_dir": _DRAWING_CATALOGUE_DIR,
    }


def _find_catalogue_png(stem: str) -> Optional[str]:
    """관리자가 미리 만들어 둔 동명 PNG 가 있으면 그 경로를 반환.

    위치: HiTessWorkBenchBackEnd/InHouseProgram/DrawingToAnalysis/PdfCatalogue/PNG/{stem}.png
    PNG 가 있으면 카탈로그 미리보기에서 그대로 사용한다 (PDF 렌더링보다 깔끔).
    """
    png_dir = os.path.join(_DRAWING_CATALOGUE_DIR, "PNG")
    candidate = os.path.abspath(os.path.join(png_dir, stem + ".png"))
    if not _is_within_dir(os.path.abspath(png_dir), candidate):
        return None
    return candidate if os.path.isfile(candidate) else None


@router.get("/analysis/drawing-to-analysis/catalogue/{filename}/preview")
async def preview_drawing_catalogue(
    filename: str,
    current_user: str = Depends(require_auth),
):
    """카탈로그 미리보기 — 관리자가 만든 PNG 가 있으면 그대로, 없으면 PyMuPDF fallback.

    PNG 우선 정책:
      1) PdfCatalogue/PNG/{stem}.png 가 존재하면 그 파일을 그대로 반환 (디자인 그대로).
      2) 없으면 PDF 첫 페이지를 PyMuPDF 로 렌더링해서 반환 (원본 품질, 후처리 없음).
    """
    path = _resolve_catalogue_pdf(filename)
    stem = os.path.splitext(os.path.basename(path))[0]

    # 1) 사용자 정의 PNG 우선
    png_path = _find_catalogue_png(stem)
    if png_path:
        return FileResponse(png_path, media_type="image/png", filename=stem + ".png")

    # 2) Fallback: PyMuPDF 렌더링 (후처리 없이 원본 그대로)
    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise HTTPException(status_code=500, detail="서버에 PyMuPDF가 설치되어 있지 않습니다.")
    try:
        with fitz.open(path) as doc:
            if doc.page_count == 0:
                raise HTTPException(status_code=400, detail="빈 PDF입니다.")
            pix = doc.load_page(0).get_pixmap(
                matrix=fitz.Matrix(3.5, 3.5),
                alpha=False,
                colorspace=fitz.csRGB,
            )
            png_bytes = pix.tobytes("png")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"미리보기 생성 실패: {e}")
    return StreamingResponse(io.BytesIO(png_bytes), media_type="image/png")


@router.post("/analysis/drawing-to-analysis/catalogue/{filename}/run")
async def run_drawing_catalogue(
    filename: str,
    employee_id: str = Form(...),
    mesh_size: float = Form(10.0),
    source: str = Form("Workbench-Catalogue"),
    current_user: str = Depends(require_auth),
):
    """카탈로그 PDF로 BDF 변환 작업을 큐에 등록한다.

    카테고리(파일명 prefix)에 따라 자동으로 mode를 결정한다:
      Lug_*                   → mode='lug'
      BlockSupport_SU_145     → mode='support' (SU-145 만 — 다른 BlockSupport_* 는 새 러그 엔진)
    """
    _verify_employee_self(employee_id, current_user)
    src_path = _resolve_catalogue_pdf(filename)
    safe_name = os.path.basename(src_path)
    category, _ = _categorize_catalogue_filename(safe_name)
    resolved_mode = _resolve_drawing_mode(safe_name)

    work_dir, timestamp = make_work_dir(employee_id, "DrawingToAnalysis")
    pdf_path = os.path.join(work_dir, safe_name)
    try:
        shutil.copy2(src_path, pdf_path)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"PDF 복사 실패: {e}")

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))
    job_id = submit_analysis_job(
        task_execute_drawing_to_analysis,
        pdf_path, work_dir, exe_path, employee_id, timestamp, source, mesh_size, resolved_mode,
        queue_message="변환 대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "filename": safe_name, "mode": resolved_mode, "category": category}


# -------------------- 치공구표준집 찾기 (색인·썸네일·쪽 바로 변환) --------------------
# 계획 docs/plans/2026-11-11-drawing-catalogue-search.md 1단계. 로직은 services/drawing_book.py.

@router.get("/analysis/drawing-to-analysis/book")
async def get_drawing_book(current_user: str = Depends(require_auth)):
    """치공구표준집 색인(155종) + 도면집 파일 상태. 작아서 한 번에 주고 화면이 거른다."""
    from ..services import drawing_book
    try:
        idx = drawing_book.load_index()
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=500, detail=f"치공구표준집 색인을 읽지 못했습니다: {e}")
    # 도면집을 쓸 수 없으면 매번 파일 전체를 읽고 sha256 을 잰다 — 요청 처리 루프를 잡지 않게 스레드에서
    return {**idx, "status": await run_in_threadpool(drawing_book.book_status)}


@router.get("/analysis/drawing-to-analysis/book/{pdf_page}/thumb")
async def get_drawing_book_thumb(
    pdf_page: int,
    size: str = Query("small"),
    current_user: str = Depends(require_auth),
):
    """도면집 한 쪽 PNG(size = small | large). 그때 그려 메모리에 둔다."""
    from ..services import drawing_book
    if drawing_book.find_item(pdf_page) is None:
        raise HTTPException(status_code=404, detail="색인에 없는 쪽입니다.")
    try:
        png = await run_in_threadpool(drawing_book.render_thumb, pdf_page, size)
    except drawing_book.BookUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/analysis/drawing-to-analysis/book/{pdf_page}/run")
async def run_drawing_book_page(
    pdf_page: int,
    employee_id: str = Form(...),
    mesh_size: float = Form(10.0),
    source: str = Form("Workbench-Book"),
    current_user: str = Depends(require_auth),
):
    """서버의 도면집에서 그 쪽만 잘라 변환 작업을 띄운다(파일 올리기·쪽 번호 입력 없음).

    해석 대상이 아닌 부재(반목·샤클)는 400. 새 엔진이 모르는 모양이면 변환 작업이 '지원 안 함' 으로 끝난다.
    """
    from ..services import drawing_book
    _verify_employee_self(employee_id, current_user)
    item = drawing_book.find_item(pdf_page)
    if item is None:
        raise HTTPException(status_code=404, detail="색인에 없는 쪽입니다.")
    if not item.get("analysable", True):
        raise HTTPException(status_code=400, detail=f"{item['code']} ({item['name']}) 은 해석 대상이 아닙니다.")
    mode = drawing_book.engine_mode_for(item)

    work_dir, timestamp = make_work_dir(employee_id, "DrawingToAnalysis")
    pdf_path = os.path.join(work_dir, drawing_book.safe_stem(item) + ".pdf")
    try:
        await run_in_threadpool(drawing_book.extract_page_pdf, pdf_page, pdf_path)
    except drawing_book.BookUnavailable as e:
        _cleanup_owned_workspace(work_dir, employee_id)
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:  # noqa: BLE001 — PyMuPDF 의 FileDataError 등도 빈 작업 폴더를 남기지 않게
        _cleanup_owned_workspace(work_dir, employee_id)
        raise HTTPException(status_code=500, detail=f"도면 쪽을 꺼내지 못했습니다: {e}")

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))
    job_id = submit_analysis_job(
        task_execute_drawing_to_analysis,
        pdf_path, work_dir, exe_path, employee_id, timestamp, source, mesh_size, mode, 1,
        queue_message="변환 대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "mode": mode, "item": item}


# -------------------- 표준집 러그: 미리 변환한 치수 → 형상 → (해석 때) 메시 (2026-11-12) --------------------
# 계획 docs/plans/2026-11-12-lug-param-catalogue-plan.md. 치수 → 형상은 services/lug_params.py(엔진 모듈 import, 수십 ms),
# 해석 실행은 기존 '설계 JSON 으로 다시 만들기'(exe lugshell --design)와 같은 작업.

class LugGeometryRequest(BaseModel):
    form: str
    values: dict
    code: str = "lug"


class LugParamsRunRequest(BaseModel):
    employee_id: str
    values: dict
    mesh_size: float = Field(10.0, ge=2.0, le=50.0)
    # 하중 및 경계 단계에서 정한 케이스 목록 전체 [{id, alpha_deg, beta_deg}] — 없으면 형식 기본 케이스
    cases: Optional[list[dict]] = None
    # 판정 안전율(허용응력 = fy / 안전율, 2026-12-04) — 수계산 criteria 로 엔진에 넘긴다
    safety_factor: float = Field(DEFAULT_SAFETY_FACTOR, ge=SAFETY_FACTOR_LIMITS[0], le=SAFETY_FACTOR_LIMITS[1])
    source: str = "Workbench-BookParams"


def _book_params_or_404(pdf_page: int):
    from ..services import drawing_book, lug_params
    item = drawing_book.find_item(pdf_page)
    if item is None or not item.get("params"):
        raise HTTPException(status_code=404, detail="이 도면은 미리 변환한 치수가 없습니다.")
    code = os.path.splitext(os.path.basename(item["params"]))[0]
    try:
        pf = lug_params.load_params(code)
    except lug_params.LugParamsUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    if pf is None:
        raise HTTPException(status_code=404, detail=f"치수 파일이 서버에 없습니다: {item['params']}")
    return item, code, pf


def _same_param_value(a, b) -> bool:
    """표준집 값과 화면 값이 같은가. 숫자는 값으로(파일의 270.0 과 화면의 270 은 같다), 글자는 대소문자 무시."""
    try:
        return abs(float(a) - float(b)) <= 1e-9
    except (TypeError, ValueError):
        return str(a if a is not None else "").strip().upper() == str(b if b is not None else "").strip().upper()


def _lug_build_or_422(form: str, values: dict, code: str, review=None):
    from ..services import lug_params
    try:
        return lug_params.build(form, values, code, review)
    except lug_params.LugParamsUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(status_code=422, detail=f"치수로 형상을 만들 수 없습니다: {e}")


@router.get("/analysis/drawing-to-analysis/book/{pdf_page}/params")
async def get_drawing_book_params(pdf_page: int, current_user: str = Depends(require_auth)):
    """미리 변환한 치수 + 칸 목록 + 그 치수로 만든 형상(설계 JSON). 메시는 없다."""
    from ..services import lug_params
    item, code, pf = _book_params_or_404(pdf_page)
    design, info = _lug_build_or_422(pf["form"], pf.get("values") or {}, code, pf.get("review"))
    return {"item": item, "code": code, "form": pf["form"], "values": pf.get("values") or {},
            "source": pf.get("source"), "review": pf.get("review") or [],
            "fields": lug_params.fields(pf["form"]), "design": design, "mass_kg": info["mass_kg"],
            "marks": info["marks"], "version": lug_params.version()}


@router.post("/analysis/drawing-to-analysis/lug-geometry")
async def build_lug_geometry(payload: LugGeometryRequest, current_user: str = Depends(require_auth)):
    """고친 치수로 형상만 다시 만든다(메시 없음). 치수가 모순이면 422 + 이유."""
    design, info = _lug_build_or_422(payload.form, payload.values, payload.code)
    return {"design": design, "mass_kg": info["mass_kg"], "marks": info["marks"]}


@router.post("/analysis/drawing-to-analysis/book/{pdf_page}/run-params")
async def run_drawing_book_params(pdf_page: int, payload: LugParamsRunRequest,
                                  current_user: str = Depends(require_auth)):
    """고친 치수로 해석 실행 — 치수 → 설계 JSON(여기서) → exe lugshell --design(메시·BDF·수계산).

    바뀐 치수는 결과 화면 '확인 항목'에 '사용자가 치수 수정' 으로 남긴다(미리 변환한 값과 다름을 숨기지 않음).
    """
    from ..services import drawing_book
    _verify_employee_self(payload.employee_id, current_user)
    item, code, pf = _book_params_or_404(pdf_page)
    base = pf.get("values") or {}
    review = list(pf.get("review") or [])
    for k, v in payload.values.items():
        if k in base and not _same_param_value(base[k], v):
            review.append({"path": "/plates", "status": "single_source", "from_text": None, "from_geometry": None,
                           "note": f"{k}: 사용자가 치수 수정 {base[k]} → {v} (표준집 값과 다름)"})
    design, info = _lug_build_or_422(pf["form"], payload.values, code, review)
    if payload.cases is not None:
        try:
            design, _ = apply_lugshell_edits(design, {"cases": payload.cases, "replace_cases": True})
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"하중 케이스를 쓸 수 없습니다: {e}")
    design.setdefault("analysis", {})["mesh_size"] = float(payload.mesh_size)
    design["criteria"] = lug_criteria(payload.safety_factor)

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))
    # 옛 엔진(--design 모름)이면 작업을 띄우기 전에 알린다 — 화면은 실행 때 직전 결과를 비운다('다시 만들기'와 같은 검사)
    from ..services.drawing_to_analysis_service import (
        FAIL_LUGSHELL_DESIGN_UNSUPPORTED, FAIL_LUGSHELL_WALL_FIX_UNSUPPORTED, design_needs_new_engine,
        engine_supports_lugshell_design, engine_supports_wall_fix,
    )
    if not await run_in_threadpool(engine_supports_lugshell_design, exe_path):
        raise HTTPException(status_code=409, detail=FAIL_LUGSHELL_DESIGN_UNSUPPORTED)
    # B형(벽 + 바닥 고정)과 판 한 장 러그는 12-02 엔진만 푼다 — 145 에서 백엔드가 exe 보다 먼저 반영돼도 이유를 바로 알린다
    if design_needs_new_engine(design) and not await run_in_threadpool(engine_supports_wall_fix, exe_path):
        raise HTTPException(status_code=409, detail=FAIL_LUGSHELL_WALL_FIX_UNSUPPORTED)

    work_dir, timestamp = make_work_dir(payload.employee_id, "DrawingToAnalysis")
    pdf_path = os.path.join(work_dir, drawing_book.safe_stem(item) + ".pdf")
    try:  # 기록용 원래 도면 — 도면집이 없어도 해석은 진행
        await run_in_threadpool(drawing_book.extract_page_pdf, pdf_page, pdf_path)
    except Exception as e:  # noqa: BLE001
        logger.warning("표준집 쪽 PDF 를 꺼내지 못함(기록용): %s", e)
        pdf_path = ""
    design_path = os.path.join(work_dir, "lug_design.json")
    with open(design_path, "w", encoding="utf-8") as fh:
        json.dump(design, fh, ensure_ascii=False, indent=2)

    job_id = submit_analysis_job(
        task_execute_drawing_to_analysis,
        pdf_path, work_dir, exe_path, payload.employee_id, timestamp, payload.source, payload.mesh_size, "lug",
        None, design_path,
        queue_message="해석 모델 만드는 대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "mode": "lug", "item": item, "mass_kg": info["mass_kg"]}


# -------------------- 도면 → 모델 재구축 (파라미터 편집) --------------------

class DrawingRebuildRequest(BaseModel):
    """파라미터 편집 후 모델 재구축 요청."""
    employee_id: str
    work_dir: str               # 이전 작업 폴더 (절대 경로)
    mode: str                   # 'lug' | 'support'
    params: dict                # 편집된 LugParams / SupportParams JSON
    original_pdf_path: Optional[str] = None  # Support 모드에서 필수
    source: str = "Workbench-Rebuild"


def _find_pdf_in_dir(work_dir: str) -> Optional[str]:
    """폴더 안에서 카탈로그/업로드 원본 PDF 를 찾는다 (engine 정규화 산출물 제외)."""
    if not os.path.isdir(work_dir):
        return None
    try:
        for name in sorted(os.listdir(work_dir)):
            if not name.lower().endswith(".pdf"):
                continue
            if name.startswith("input_pdf_for_engine"):
                continue
            return os.path.join(work_dir, name)
    except OSError:
        pass
    return None


@router.post("/analysis/drawing-to-analysis/rebuild")
async def rebuild_drawing_model(
    payload: DrawingRebuildRequest,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """편집한 파라미터로 BDF/메시 재구축.

    결과 저장 위치: <이전 작업 폴더>/rebuild_<timestamp>/
    → 사용자가 동일 변환의 변형들을 한 폴더 안에서 관리할 수 있도록 한다.
    """
    _verify_employee_self(payload.employee_id, current_user)

    mode = (payload.mode or "lug").lower()
    if mode not in ("lug", "support"):
        raise HTTPException(status_code=400, detail=f"알 수 없는 mode: {payload.mode}")

    # ── 이전 작업 폴더 검증 ──────────────────────────────────────
    prev_dir = os.path.abspath(payload.work_dir or "")
    if not _is_within_dir(_USER_CONNECTION_DIR, prev_dir):
        raise HTTPException(status_code=400, detail="허용되지 않은 work_dir 입니다.")
    assert_current_user_can_access_path(prev_dir, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isdir(prev_dir):
        raise HTTPException(status_code=404, detail=f"이전 작업 폴더를 찾을 수 없습니다: {prev_dir}")

    # ── 재구축 폴더: 이전 폴더 하위에 rebuild_<timestamp>/ ─────
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rebuild_dir = os.path.join(prev_dir, f"rebuild_{timestamp}")
    try:
        os.makedirs(rebuild_dir, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"재구축 폴더 생성 실패: {e}")

    # ── Support 재구축은 'support from-params' CLI 가 SupportParams JSON 만으로 동작 ──
    # → 원본 PDF 가 필요 없음 (PDF 재해석 거치지 않음)
    original_pdf: Optional[str] = None

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))
    job_id = submit_analysis_job(
        task_execute_drawing_rebuild,
        rebuild_dir, exe_path, payload.employee_id, timestamp, payload.source,
        mode, payload.params, original_pdf,
        queue_message="모델 재구축 대기 중...",
    )
    return {
        "job_id":      job_id,
        "work_dir":    rebuild_dir,
        "parent_dir":  prev_dir,
        "mode":        mode,
        "original_pdf": original_pdf,
    }


class LugshellRedoRequest(BaseModel):
    """새 러그 엔진 결과에서 하중 값(SWL·DAF·각도·핀 지름)을 고쳐 다시 만들기."""
    employee_id: str
    work_dir: str          # 직전 결과 폴더 (lug_design.json 이 있는 곳)
    edits: dict            # {swl_t?, daf?, pin_d?, cases?: [{id, alpha_deg?, beta_deg?}]}
    # 판정 안전율. 비우면 직전 설계의 안전율, 그것도 없으면(엔진 임시 기준) 기본값
    safety_factor: Optional[float] = Field(None, ge=SAFETY_FACTOR_LIMITS[0], le=SAFETY_FACTOR_LIMITS[1])
    source: str = "Workbench-LugshellRedo"


@router.post("/analysis/drawing-to-analysis/lugshell-redo")
async def redo_lugshell_with_edits(
    payload: LugshellRedoRequest,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """직전 결과의 설계 JSON 에 고친 값을 넣고 메시·BDF·수계산만 다시 만든다 (도면은 다시 읽지 않음).

    결과 폴더: <처음 변환 폴더>/rebuild_<timestamp>/ (기존 재구축과 같은 규칙, 다시 고쳐도 한 단계만 깊어짐).
    """
    _verify_employee_self(payload.employee_id, current_user)
    prev_dir = os.path.abspath(payload.work_dir or "")
    if not _is_within_dir(_USER_CONNECTION_DIR, prev_dir):
        raise HTTPException(status_code=400, detail="허용되지 않은 work_dir 입니다.")
    assert_current_user_can_access_path(prev_dir, current_user, db, _USER_CONNECTION_DIR)
    design_src = os.path.join(prev_dir, "lug_design.json")
    if not os.path.isfile(design_src):
        raise HTTPException(status_code=404, detail="직전 결과에 lug_design.json 이 없습니다 (새 러그 엔진 결과만 고칠 수 있음).")
    try:
        with open(design_src, "r", encoding="utf-8") as fh:
            design = json.load(fh)
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=500, detail=f"설계 JSON 을 읽지 못했습니다: {e}")
    try:
        edited, changed = apply_lugshell_edits(design, payload.edits or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    crit_change = set_lug_criteria(edited, payload.safety_factor)
    if crit_change:
        changed.append(crit_change)
    # 고친 기록은 이어서 쌓는다 (다시 만든 결과에서 또 고치면 앞의 기록 + 이번 기록)
    history: list = []
    try:
        with open(os.path.join(prev_dir, "lug_user_edits.json"), "r", encoding="utf-8") as fh:
            history = list(json.load(fh).get("edits") or [])
    except (OSError, ValueError, AttributeError):
        history = []
    history += [{**c, "at": datetime.now().isoformat(timespec="seconds"), "by": payload.employee_id} for c in changed]

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "DrawingToAnalysis", "DrawingToAnalysis.exe"
    ))
    # 옛 엔진(--design 모름)이면 작업을 띄우기 전에 알린다 — 띄운 뒤 실패하면 화면의 직전 모델이 비워지고 원인 문구가 도면 쪽을 가리켰다
    from ..services.drawing_to_analysis_service import (
        FAIL_LUGSHELL_DESIGN_UNSUPPORTED, engine_supports_lugshell_design,
    )
    if not await run_in_threadpool(engine_supports_lugshell_design, exe_path):
        raise HTTPException(status_code=409, detail=FAIL_LUGSHELL_DESIGN_UNSUPPORTED)

    base_dir = os.path.dirname(prev_dir) if os.path.basename(prev_dir).startswith("rebuild_") else prev_dir
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        # 같은 초에 두 번 눌러도 직전 결과를 덮어쓰지 않게 늘 새 폴더 (2026-11-11 시험에서 덮어씀 확인)
        redo_dir = os.path.join(base_dir, f"rebuild_{timestamp}")
        n = 1
        while True:
            try:
                os.makedirs(redo_dir, exist_ok=False)
                break
            except FileExistsError:
                n += 1
                redo_dir = os.path.join(base_dir, f"rebuild_{timestamp}_{n}")
        design_path = os.path.join(redo_dir, "lug_design.json")
        with open(design_path, "w", encoding="utf-8") as fh:
            json.dump(edited, fh, ensure_ascii=False, indent=2)
        with open(os.path.join(redo_dir, "lug_user_edits.json"), "w", encoding="utf-8") as fh:
            json.dump({"edits": history}, fh, ensure_ascii=False, indent=2)
        trace_src = os.path.join(prev_dir, "lug_trace.json")
        if os.path.isfile(trace_src):  # 값별 출처는 도면에서 읽은 그대로 — 고친 값은 review·meta.user_edits 에 있다
            shutil.copyfile(trace_src, os.path.join(redo_dir, "lug_trace.json"))
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"다시 만들기 폴더 준비 실패: {e}")

    pdf_path = _find_pdf_in_dir(base_dir) or ""
    job_id = submit_analysis_job(
        task_execute_drawing_to_analysis,
        pdf_path, redo_dir, exe_path, payload.employee_id, timestamp, payload.source, 10.0, "lug", None, design_path,
        queue_message="고친 값으로 다시 만들기 대기 중...",
    )
    return {"job_id": job_id, "work_dir": redo_dir, "parent_dir": base_dir, "user_edits": history}


# -------------------- 구조 해석 (하중/경계조건 → Nastran) --------------------

class DrawingLoadSet(BaseModel):
    """하중 세트 — 선택 노드에 동일한 힘 벡터(N)를 적용."""
    nodes: list[int]
    fx: float = 0.0
    fy: float = 0.0
    fz: float = 0.0


class DrawingBcSet(BaseModel):
    """경계조건 세트 — 선택 노드를 dof 문자열(예: '123456')로 구속."""
    nodes: list[int]
    dof: str = "123456"


class DrawingRbeCenter(BaseModel):
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


class DrawingHoleRbe(BaseModel):
    """Lug Hole RBE2 — 중심 독립노드 + hole edge ring 종속노드 (순수 강체 결합).

    하중은 자동 적용하지 않는다. 중심 노드(center_id)를 하중 영역에서 선택해
    일반 load set 으로 Force 를 주면 하중 조합(LC)에 포함된다.
    """
    center_id: int = 0          # 중심 독립노드 GRID id (프론트가 max+1 로 부여)
    center: DrawingRbeCenter = DrawingRbeCenter()
    ring_node_ids: list[int] = []


class DrawingRbe3Set(BaseModel):
    """Area RBE3 — 넓은 영역에 총합 하중을 분배하기 위한 하중분배 요소.

    기준노드(ref_id)에 일반 load set 으로 총 Force 를 주면 RBE3 가 영역 노드들로
    가중분배한다. RBE2 와 달리 강성을 추가하지 않아 플레이트가 자유롭게 변형된다.
    """
    ref_id: int = 0             # 기준(REFGRID) 노드 GRID id (프론트가 부여, 하중 적용 대상)
    center: DrawingRbeCenter = DrawingRbeCenter()
    node_ids: list[int] = []    # 분배 대상(독립) grid 들


class DrawingLoadCase(BaseModel):
    """Load Case — 경계조건 세트(bc_ids)와 하중 세트(load_ids)의 조합 = SUBCASE.

    bc_ids / load_ids 는 bcs / loads 배열의 인덱스(0-base).
    RBE 중심 하중은 별도 load set(중심 노드 선택)으로 처리되므로 여기서 다루지 않는다.
    """
    name: str = ""
    bc_ids: list[int] = []
    load_ids: list[int] = []


class DrawingSolveRequest(BaseModel):
    """변환된 BDF 에 하중/경계조건을 반영해 Nastran 해석을 실행하는 요청."""
    employee_id: str
    work_dir: str               # 변환/재구축 결과 폴더 (BDF 가 있는 폴더, 절대 경로)
    bdf_path: str               # 해석 대상 BDF 절대 경로
    mode: str = "lug"           # 'lug' | 'support'
    loads: list[DrawingLoadSet] = []
    bcs: list[DrawingBcSet] = []
    hole_rbe: Optional[DrawingHoleRbe] = None
    rbe3_sets: list[DrawingRbe3Set] = []
    load_cases: list[DrawingLoadCase] = []
    use_model_loads: bool = False  # True = BDF 의 하중 케이스·경계 그대로 해석 (새 러그 엔진 결과)
    source: str = "Workbench-Solve"


@router.post("/analysis/drawing-to-analysis/solve")
async def solve_drawing_model(
    payload: DrawingSolveRequest,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """변환된 BDF 에 사용자 하중/경계조건을 주입하고 Nastran(SOL 101)을 실행.

    결과 저장 위치: <work_dir>/solve_<timestamp>/
    """
    _verify_employee_self(payload.employee_id, current_user)

    mode = (payload.mode or "lug").lower()

    # ── work_dir / bdf 경로 검증 (userConnection 외부 접근 차단) ──
    work_dir = os.path.abspath(payload.work_dir or "")
    if not _is_within_dir(_USER_CONNECTION_DIR, work_dir):
        raise HTTPException(status_code=400, detail="허용되지 않은 work_dir 입니다.")
    assert_current_user_can_access_path(work_dir, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isdir(work_dir):
        raise HTTPException(status_code=404, detail=f"작업 폴더를 찾을 수 없습니다: {work_dir}")

    bdf_path = os.path.abspath(payload.bdf_path or "")
    if not _is_within_dir(_USER_CONNECTION_DIR, bdf_path):
        raise HTTPException(status_code=400, detail="허용되지 않은 BDF 경로입니다.")
    assert_current_user_can_access_path(bdf_path, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isfile(bdf_path):
        raise HTTPException(status_code=404, detail=f"BDF 파일을 찾을 수 없습니다: {bdf_path}")

    # ── 하중/경계조건 검증 ──────────────────────────────────────
    # load_cases 가 bcs/loads 를 인덱스로 참조하므로 배열을 필터링하지 않고 그대로 전달한다
    # (빈 세트는 _build_solved_bdf 가 스킵). 단, 유효 경계조건이 하나도 없으면 거부.
    # use_model_loads 면 BDF 안의 하중·경계를 쓰므로 화면 입력이 없어도 된다.
    if not payload.use_model_loads and not any(b.nodes for b in payload.bcs):
        raise HTTPException(status_code=400, detail="경계조건(구속) 세트를 최소 1개 이상 지정하세요.")
    bcs = [b.model_dump() for b in payload.bcs]
    loads = [l.model_dump() for l in payload.loads]
    hole_rbe = (
        payload.hole_rbe.model_dump()
        if payload.hole_rbe and payload.hole_rbe.ring_node_ids
        else None
    )
    rbe3_sets = [r.model_dump() for r in payload.rbe3_sets if r.node_ids]
    load_cases = [lc.model_dump() for lc in payload.load_cases]

    # ── 해석 폴더: <work_dir>/solve_<timestamp>/ ─────────────────
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    solve_dir = os.path.join(work_dir, f"solve_{timestamp}")
    try:
        os.makedirs(solve_dir, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"해석 폴더 생성 실패: {e}")

    job_id = submit_analysis_job(
        task_execute_drawing_solve,
        solve_dir, bdf_path, payload.employee_id, timestamp, payload.source,
        mode, loads, bcs, hole_rbe, load_cases, rbe3_sets, payload.use_model_loads,
        queue_message="구조 해석 대기 중...",
    )
    return {
        "job_id":     job_id,
        "work_dir":   solve_dir,
        "parent_dir": work_dir,
        "mode":       mode,
        "load_sets":  len(loads),
        "bc_sets":    len(bcs),
        "rbe3_sets":  len(rbe3_sets),
        "load_cases": len(load_cases),
    }


# -------------------- ModelBuilder Analysis 구조 해석 (Stage 1: SPC1 + FORCE + SUBCASE) --------------------

class ModelBuilderBcSet(BaseModel):
    """경계조건 세트 — 선택 노드를 dof 문자열(예: '123456')로 구속 → SPC1."""
    nodes: list[int]
    dof: str = "123456"


class ModelBuilderLoadSet(BaseModel):
    """하중 세트 — 선택 노드에 동일한 힘 벡터(N)를 적용 → FORCE."""
    nodes: list[int]
    fx: float = 0.0
    fy: float = 0.0
    fz: float = 0.0


class ModelBuilderGravitySet(BaseModel):
    """중력 세트 — 가속도 크기 g(mm/s²)와 방향 (nx,ny,nz) → GRAV.

    GRAV SID 는 FORCE 와 ID 공간이 겹치지 않게 백엔드가 별도(2001+)로 부여한다.
    """
    g: float = 9810.0
    nx: float = 0.0
    ny: float = 0.0
    nz: float = -1.0


class ModelBuilderLoadCase(BaseModel):
    """Load Case — 경계조건(bc_ids)·하중(load_ids)·중력(gravity_ids) 세트의 조합 = SUBCASE.

    bc_ids / load_ids / gravity_ids 는 각각 bcs / loads / gravities 배열의 인덱스(0-base).
    """
    name: str = ""
    bc_ids: list[int] = []
    load_ids: list[int] = []
    gravity_ids: list[int] = []


class ModelBuilderAddedRigid(BaseModel):
    """Studio 편집으로 추가된 강체(RBE2) — 독립노드 1 + 종속노드 N + 성분(cm).

    independent_node 가 None 이면 무게중심 RBE(엔진이 독립노드를 새로 만든다) — 예전 경로로는 표현할 수
    없어 무시되고, intent_document 경로에서만 반영된다. int 로만 받으면 요청 전체가 422 로 거부됐다.
    """
    independent_node: Optional[int] = None
    dependent_nodes: list[int] = []
    cm: str = "123456"


class ModelBuilderEdits(BaseModel):
    """Studio(model-studio) 모델 편집 결과 — 실제 Nastran ID 로 해소된 삭제/추가 목록.

    그룹 삭제 등 편집을 해석용 BDF 에 그대로 반영하기 위한 입력.
    (deleteGroup → computeDeleteMask 가 노드/요소/RBE 실제 ID 로 변환해 전달)
    """
    deleted_node_ids: list[int] = []
    deleted_element_ids: list[int] = []
    removed_rigid_ids: list[int] = []
    added_rigids: list[ModelBuilderAddedRigid] = []
    # 새 Studio: 편집 intent 문서 전체(serializeIntents) + 편집 대상 단계 파일명(확장자 없음).
    # 있으면 위 목록 대신 '편집 적용'과 같은 엔진으로 편집 BDF 를 만들어 해석한다(노드 추가·회전·유체 비움 포함).
    intent_document: Optional[dict] = None
    base_name: Optional[str] = None


class ModelBuilderSolveRequest(BaseModel):
    """ModelFlow 빌드 BDF 에 하중/경계조건/중력을 반영해 Nastran 해석을 실행하는 요청.

    SPC + FORCE + GRAV(중력) + 모델 편집(삭제/추가) + 다중 SUBCASE 지원.
    """
    employee_id: str
    work_dir: str               # ModelFlow 빌드 결과 폴더 (BDF 가 있는 폴더, 절대 경로)
    bdf_path: str               # 해석 대상 BDF 절대 경로 (ModelFlow 최종 산출)
    bcs: list[ModelBuilderBcSet] = []
    loads: list[ModelBuilderLoadSet] = []
    gravities: list[ModelBuilderGravitySet] = []
    load_cases: list[ModelBuilderLoadCase] = []
    edits: Optional[ModelBuilderEdits] = None   # Studio 모델 편집(그룹/요소 삭제 등) 반영
    source: str = "ModelBuilder-Solve"


def _resolve_final_bdf(work_dir: str) -> Optional[str]:
    """work_dir 에서 ModelFlow 최종 산출 BDF(<designName>.bdf)를 자동으로 찾는다.

    제외 대상:
      - phase 파일: 이름이 두 자리 숫자 + '_' 로 시작(예: 00_InputAudit, 03_Mesh.bdf)
      - 과거 solve 산출물: solved_model.bdf
    여러 후보가 있으면 가장 최근 수정본을 고른다. 후보가 없으면 None.
    (재귀 탐색하지 않으므로 solve_<ts>/ 하위의 solved_model.bdf 는 자연히 제외된다.)
    """
    try:
        names = os.listdir(work_dir)
    except OSError:
        return None
    candidates: list[str] = []
    for fn in names:
        low = fn.lower()
        if not low.endswith(".bdf"):
            continue
        if low == "solved_model.bdf":
            continue
        if len(fn) >= 3 and fn[0:2].isdigit() and fn[2] == "_":
            continue  # phase 파일
        full = os.path.join(work_dir, fn)
        if os.path.isfile(full):
            candidates.append(full)
    if not candidates:
        return None
    candidates.sort(key=lambda pth: os.path.getmtime(pth), reverse=True)
    return candidates[0]


@router.post("/analysis/modelbuilder/solve")
async def solve_modelbuilder_model(
    payload: ModelBuilderSolveRequest,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """ModelFlow 빌드 BDF 에 사용자 SPC1/FORCE/SUBCASE 를 주입하고 Nastran(SOL 101)을 실행.

    결과 저장 위치: <work_dir>/solve_<timestamp>/
    """
    _verify_employee_self(payload.employee_id, current_user)

    # ── work_dir / bdf 경로 검증 (userConnection 외부 접근 차단) ──
    work_dir = os.path.abspath(payload.work_dir or "")
    if not _is_within_dir(_USER_CONNECTION_DIR, work_dir):
        raise HTTPException(status_code=400, detail="허용되지 않은 work_dir 입니다.")
    assert_current_user_can_access_path(work_dir, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isdir(work_dir):
        raise HTTPException(status_code=404, detail=f"작업 폴더를 찾을 수 없습니다: {work_dir}")

    bdf_path_raw = (payload.bdf_path or "").strip()
    if bdf_path_raw:
        bdf_path = os.path.abspath(bdf_path_raw)
        if not _is_within_dir(_USER_CONNECTION_DIR, bdf_path):
            raise HTTPException(status_code=400, detail="허용되지 않은 BDF 경로입니다.")
        assert_current_user_can_access_path(bdf_path, current_user, db, _USER_CONNECTION_DIR)
        if not os.path.isfile(bdf_path):
            raise HTTPException(status_code=404, detail=f"BDF 파일을 찾을 수 없습니다: {bdf_path}")
    else:
        # Studio 는 서버측 최종 BDF 경로를 모르므로 bdf_path 를 비워 보낸다.
        # → work_dir(ModelFlow 빌드 산출 폴더)에서 phase 파일(NN_*.bdf)·과거 solve 산출물을 제외한
        #   "최종 산출 BDF"(<designName>.bdf)를 자동 해소한다(빌드 최종 산출물이 하나라는 전제).
        bdf_path = _resolve_final_bdf(work_dir)
        if not bdf_path:
            raise HTTPException(
                status_code=404,
                detail="work_dir 에서 최종 BDF 를 찾을 수 없습니다. ModelFlow 빌드를 먼저 완료하세요.",
            )

    # ── 하중/경계조건 검증 ──────────────────────────────────────
    # load_cases 가 bcs/loads 를 인덱스로 참조하므로 배열을 필터링하지 않고 그대로 전달한다
    # (빈 세트는 _build_solved_bdf 가 스킵). 단, 유효 경계조건이 하나도 없으면 거부.
    if not any(b.nodes for b in payload.bcs):
        raise HTTPException(status_code=400, detail="경계조건(구속) 세트를 최소 1개 이상 지정하세요.")
    bcs = [b.model_dump() for b in payload.bcs]
    loads = [l.model_dump() for l in payload.loads]
    gravities = [g.model_dump() for g in payload.gravities]
    load_cases = [lc.model_dump() for lc in payload.load_cases]
    edits = payload.edits.model_dump() if payload.edits else None

    # ── 해석 폴더: <work_dir>/solve_<timestamp>/ ─────────────────
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    solve_dir = os.path.join(work_dir, f"solve_{timestamp}")
    try:
        os.makedirs(solve_dir, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"해석 폴더 생성 실패: {e}")

    job_id = submit_analysis_job(
        task_execute_modelbuilder_solve,
        solve_dir, bdf_path, payload.employee_id, timestamp, payload.source,
        loads, bcs, load_cases, gravities, edits,
        queue_message="ModelBuilder 구조 해석 대기 중...",
    )
    return {
        "job_id":     job_id,
        "work_dir":   solve_dir,
        "parent_dir": work_dir,
        "load_sets":  len(loads),
        "bc_sets":    len(bcs),
        "grav_sets":  len(gravities),
        "load_cases": len(load_cases),
        "edits": {
            "deleted_nodes":    len((edits or {}).get("deleted_node_ids") or []),
            "deleted_elements": len((edits or {}).get("deleted_element_ids") or []),
            "removed_rigids":   len((edits or {}).get("removed_rigid_ids") or []),
            "added_rigids":     len((edits or {}).get("added_rigids") or []),
        } if edits else None,
    }


# ==================== 단건 조회 ====================

@router.get("/analysis/{analysis_id}")
def get_analysis_by_id(analysis_id: int, db: Session = Depends(database.get_db), current_user: str = Depends(require_auth)):
    """DB에 저장된 특정 해석 기록을 ID로 조회합니다."""
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found")
    if record.employee_id != current_user:
        user = db.query(models.User).filter(models.User.employee_id == current_user).first()
        if not user or not user.is_admin:
            raise HTTPException(status_code=403, detail="접근 권한이 없는 해석 기록입니다.")
    return _serialize_analysis(record)


@router.get("/analysis/{analysis_id}/passport")
def get_analysis_passport(
    analysis_id: int,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """Return bounded artifact provenance for an owned analysis record."""
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)
    return build_analysis_passport(record, user_connection_base=_USER_CONNECTION_DIR)


@router.get("/analysis/{analysis_id}/model-preview")
def get_analysis_model_preview(
    analysis_id: int,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """내 작업의 모델 BDF → model.lbm(gzip). 대시보드 '모델 벽' 썸네일용, 그림은 브라우저가 그린다."""
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)
    bdf = bdf_preview.find_model_bdf(record.result_info, record.input_info, _USER_CONNECTION_DIR)
    if not bdf:
        raise HTTPException(status_code=404, detail="이 작업에는 3D 로 볼 BDF 가 없습니다.")
    try:
        out = bdf_preview.build_preview(os.path.dirname(bdf), os.path.basename(bdf))
    except bdf_preview.PreviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return Response(content=out["lbm"], media_type="application/octet-stream", headers={
        "Content-Encoding": "gzip",
        "Cache-Control": "no-store",
    })


class RetentionUpdateRequest(BaseModel):
    """POST /api/analysis/{id}/retention 요청 본문.

    - extend_days: 1~180. null 이면 연장 없음.
    - pinned: null 이면 변경 없음. True/False 면 그 값으로 설정.
    - 둘 다 null 이면 400.

    StrictInt/StrictBool 을 쓰는 이유: 기본(lax) 모드는 "30" 같은 문자열을 정수로
    조용히 받아들인다. 보관 기간은 사용자 데이터 수명을 좌우하므로 타입을 느슨하게
    받지 않고 422 로 되돌린다. extra="forbid" 로 오타 필드도 422 다.
    """
    model_config = ConfigDict(extra="forbid")

    extend_days: Optional[StrictInt] = None
    pinned: Optional[StrictBool] = None


@router.post("/analysis/{analysis_id}/retention")
def update_analysis_retention(
    analysis_id: int,
    payload: RetentionUpdateRequest = Body(...),
    request: Request = None,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """해석 기록의 보관 정책(연장·핀)을 변경한다.

    - 404: 존재하지 않음
    - 403: 소유자/관리자가 아님 (spec §2 D3)
    - 422: extend_days 타입/범위(1~180) 위반 · 알 수 없는 필드
    - 400: 요청이 비었거나 누적 연장 상한(180일) 초과 (spec §2 D2)
    - 409: 이미 파일이 만료 (spec §2 D4)
    - 200: 갱신된 record 를 _serialize_analysis 그대로 반환
    """
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)

    if payload.extend_days is None and payload.pinned is None:
        raise HTTPException(status_code=400, detail="변경 사항이 없습니다. extend_days 또는 pinned 중 하나는 지정해야 합니다.")
    if payload.extend_days is not None and not (
        1 <= payload.extend_days <= retention_service.EXTENSION_MAX_DAYS
    ):
        raise HTTPException(
            status_code=422,
            detail=f"extend_days 는 1~{retention_service.EXTENSION_MAX_DAYS} 사이여야 합니다.",
        )

    if not _files_available(record):
        raise HTTPException(status_code=409, detail="결과 파일이 이미 삭제되어 보관 정책을 변경할 수 없습니다.")

    folder = retention_service.work_folder_of(record, _USER_CONNECTION_DIR)
    prev_retain, prev_pinned = record.retain_until, record.pinned
    try:
        retention_service.apply_retention_change(
            record, folder,
            extend_days=payload.extend_days, pinned=payload.pinned,
            now=datetime.now(),
        )
    except RetentionLimitError as exc:
        # apply_retention_change 는 in-place 로 필드를 먼저 바꾼 뒤 상한을 확인한다.
        # commit 전이지만 세션에 더럽혀진 값이 남지 않도록 직접 되돌린다.
        record.retain_until, record.pinned = prev_retain, prev_pinned
        raise HTTPException(status_code=400, detail=str(exc))
    except ValueError as exc:
        record.retain_until, record.pinned = prev_retain, prev_pinned
        raise HTTPException(status_code=422, detail=str(exc))

    record.updated_at = datetime.now()
    db.commit()
    db.refresh(record)
    log_activity(
        db, "RETENTION_UPDATE",
        employee_id=current_user,
        action_detail={
            "analysis_id": record.id,
            "extend_days": payload.extend_days,
            "pinned": payload.pinned,
            "retain_until": record.retain_until.isoformat() if record.retain_until else None,
        },
        ip_address=request.client.host if request and request.client else None,
    )
    return _serialize_analysis(record)


def _open_rerun_source(path: str) -> int:
    """Open a rerun input without following a final link.

    Windows needs an explicit share mode: ``os.open`` permits a concurrent writer,
    which can otherwise create a mixed source snapshot while the copy is running.
    The returned descriptor owns the Windows handle and must be closed by the caller.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if os.name != "nt":
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        return os.open(path, flags)

    import ctypes
    import msvcrt
    from ctypes import wintypes

    generic_read = 0x80000000
    file_share_read = 0x00000001
    open_existing = 3
    file_attribute_normal = 0x00000080
    file_flag_open_reparse_point = 0x00200000
    invalid_handle_value = ctypes.c_void_p(-1).value

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    handle = create_file(
        path,
        generic_read,
        file_share_read,
        None,
        open_existing,
        file_attribute_normal | file_flag_open_reparse_point,
        None,
    )
    if handle == invalid_handle_value:
        error_code = ctypes.get_last_error()
        raise OSError(error_code, ctypes.FormatError(error_code), path)
    try:
        return msvcrt.open_osfhandle(
            int(handle),
            flags | getattr(os, "O_NOINHERIT", 0),
        )
    except Exception:
        close_handle(handle)
        raise


class _BoundedRerunReader:
    """Expose at most the source size observed before copying."""

    def __init__(self, stream, limit: int):
        self._stream = stream
        self._remaining = max(0, limit)

    def read(self, size: int = -1):
        if self._remaining <= 0:
            return b""
        if size is None or size < 0:
            size = self._remaining
        chunk = self._stream.read(min(size, self._remaining))
        self._remaining -= len(chunk)
        return chunk

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _HashingRerunWriter:
    """Hash exactly the bytes written to the temporary destination."""

    def __init__(self, stream):
        self._stream = stream
        self.digest = hashlib.sha256()
        self.bytes_written = 0

    def write(self, data):
        written = self._stream.write(data)
        if written is None:
            written = len(data)
        self.digest.update(data[:written])
        self.bytes_written += written
        return written


def _rehash_rerun_source(path: str, expected_size: int) -> tuple[bytes, int, os.stat_result]:
    """Reopen and hash a bounded source for cross-platform copy verification."""
    fd = _open_rerun_source(path)
    try:
        opened = os.fstat(fd)
        digest = hashlib.sha256()
        bytes_read = 0
        while bytes_read < expected_size:
            chunk = os.read(fd, min(1024 * 1024, expected_size - bytes_read))
            if not chunk:
                break
            digest.update(chunk)
            bytes_read += len(chunk)
        if os.read(fd, 1):
            bytes_read += 1
        return digest.digest(), bytes_read, opened
    finally:
        os.close(fd)


def _copy_rerun_input(
    value,
    work_dir: str,
    *,
    current_user: str,
    db: Session,
    dest_name: Optional[str] = None,
    required: bool = True,
) -> Optional[str]:
    """이력의 input_info 파일을 새 작업 폴더로 복사한다.

    DB에 저장된 경로라도 userConnection 밖은 신뢰하지 않으며, 만료/삭제된 파일은
    409로 명확히 반환한다. 원본 작업 폴더를 직접 재사용하지 않아 결과 덮어쓰기도 막는다.
    """
    if value in (None, ""):
        if required:
            raise HTTPException(status_code=409, detail="재실행에 필요한 입력 파일 정보가 없습니다.")
        return None
    if not isinstance(value, str):
        if required:
            raise HTTPException(status_code=409, detail="재실행 입력 파일 경로 형식이 올바르지 않습니다.")
        return None

    source_path = os.path.abspath(urllib.parse.unquote(value))
    base_path = os.path.abspath(_USER_CONNECTION_DIR)
    base_real = os.path.realpath(base_path)
    source_real = os.path.realpath(source_path)
    if (
        not _is_within_dir(base_path, source_path)
        or not _is_within_dir(base_real, source_real)
    ):
        raise HTTPException(status_code=403, detail="허용되지 않은 재실행 입력 경로입니다.")
    assert_current_user_can_access_path(
        source_real,
        current_user,
        db,
        base_real,
    )
    try:
        path_before = os.stat(source_real, follow_symlinks=False)
    except OSError:
        raise HTTPException(
            status_code=409,
            detail=f"원본 입력 파일이 보관 기간 만료 또는 이동으로 없어 재실행할 수 없습니다: {os.path.basename(source_path)}",
        )
    if not stat.S_ISREG(path_before.st_mode):
        raise HTTPException(status_code=409, detail="재실행 입력은 일반 파일이어야 합니다.")

    filename = dest_name or os.path.basename(source_path)
    destination = os.path.abspath(os.path.join(work_dir, filename))
    if not _is_within_dir(os.path.abspath(work_dir), destination):
        raise HTTPException(status_code=409, detail="재실행 입력 파일명이 올바르지 않습니다.")

    temp_path = None
    fd = None
    try:
        fd = _open_rerun_source(source_real)
        opened_before = os.fstat(fd)
        identity_before = (
            path_before.st_dev,
            path_before.st_ino,
            path_before.st_size,
            path_before.st_mtime_ns,
        )
        opened_identity = (
            opened_before.st_dev,
            opened_before.st_ino,
            opened_before.st_size,
            opened_before.st_mtime_ns,
        )
        if not stat.S_ISREG(opened_before.st_mode) or opened_identity != identity_before:
            raise HTTPException(status_code=409, detail="재실행 입력 파일이 복사 직전에 변경되었습니다.")

        latest_real = os.path.realpath(source_path)
        if (
            os.path.normcase(latest_real) != os.path.normcase(source_real)
            or not _is_within_dir(base_real, latest_real)
        ):
            raise HTTPException(status_code=403, detail="허용되지 않은 재실행 입력 경로입니다.")
        assert_current_user_can_access_path(latest_real, current_user, db, base_real)

        copy_digest = None
        copied_bytes = 0
        with os.fdopen(fd, "rb", closefd=True) as source_stream:
            fd = None
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=work_dir,
                prefix=".rerun-copy-",
                delete=False,
            ) as destination_stream:
                temp_path = destination_stream.name
                bounded_source = _BoundedRerunReader(
                    source_stream,
                    opened_before.st_size,
                )
                hashing_destination = _HashingRerunWriter(destination_stream)
                shutil.copyfileobj(
                    bounded_source,
                    hashing_destination,
                    length=1024 * 1024,
                )
                destination_stream.flush()
                copy_digest = hashing_destination.digest.digest()
                copied_bytes = hashing_destination.bytes_written
            source_grew = bool(source_stream.read(1))
            opened_after = os.fstat(source_stream.fileno())

        path_after = os.stat(source_real, follow_symlinks=False)
        latest_real = os.path.realpath(source_path)
        final_identity = (
            path_after.st_dev,
            path_after.st_ino,
            path_after.st_size,
            path_after.st_mtime_ns,
        )
        opened_final_identity = (
            opened_after.st_dev,
            opened_after.st_ino,
            opened_after.st_size,
            opened_after.st_mtime_ns,
        )
        rehash_digest, rehash_bytes, reopened = _rehash_rerun_source(
            source_real,
            opened_before.st_size,
        )
        reopened_identity = (
            reopened.st_dev,
            reopened.st_ino,
            reopened.st_size,
            reopened.st_mtime_ns,
        )
        if (
            opened_final_identity != identity_before
            or final_identity != identity_before
            or reopened_identity != identity_before
            or os.path.normcase(latest_real) != os.path.normcase(source_real)
            or source_grew
            or copied_bytes != opened_before.st_size
            or rehash_bytes != opened_before.st_size
            or copy_digest != rehash_digest
        ):
            raise HTTPException(status_code=409, detail="재실행 입력 파일이 복사 중 변경되었습니다.")

        os.chmod(temp_path, stat.S_IMODE(opened_before.st_mode))
        os.utime(temp_path, ns=(opened_before.st_atime_ns, opened_before.st_mtime_ns))
        os.replace(temp_path, destination)
        temp_path = None
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(status_code=409, detail="재실행 입력 파일을 안전하게 복사할 수 없습니다.") from exc
    finally:
        if fd is not None:
            os.close(fd)
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    return destination


def _rerun_bool(value, default: bool = False) -> bool:
    """JSON 이력의 boolean/legacy 문자열 값을 안전하게 해석한다."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
        if normalized in {"false", "0", "no", "n", "off", ""}:
            return False
    return default


class RerunOverrides(BaseModel):
    """재실행 시 원본 옵션 대신 쓸 값. 비워 두면(None) 원본 input_info 값을 그대로 쓴다.

    지금은 Model Builder 만 읽는다 — '옵션 바꿔 다시 실행'(같은 CSV, 다른 Mesh 크기 등).
    다른 어댑터는 이 값을 무시하고 원본 옵션으로 재실행한다.
    """
    mesh_size: Optional[float] = None
    ubolt_full_fix: Optional[bool] = None
    run_nastran: Optional[bool] = None
    hull_no: Optional[str] = None   # 빈 문자열 = 사용자 입력 지우기(파일명 제안으로 돌아감)


@router.post("/analysis/{analysis_id}/rerun")
def rerun_analysis(
    analysis_id: int,
    overrides: Optional[RerunOverrides] = Body(None),
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """보존된 입력 파일/옵션을 새 작업 폴더로 복제해 동일 해석을 다시 제출한다.

    파일 기반 비동기 앱부터 지원한다. 원본 레코드와 결과는 변경하지 않으며 새 job_id와
    새 Analysis 레코드가 생성된다. 본문에 ``overrides`` 필드가 있으면 그 옵션으로 바꿔 실행한다.
    """
    overrides = overrides or RerunOverrides()
    if overrides.mesh_size is not None and not overrides.mesh_size > 0:
        raise HTTPException(status_code=400, detail="Mesh size 는 0보다 커야 합니다.")
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)

    info = record.input_info if isinstance(record.input_info, dict) else {}
    def copy_input(value, work_dir, **kwargs):
        try:
            return _copy_rerun_input(
                value,
                work_dir,
                current_user=current_user,
                db=db,
                **kwargs,
            )
        except Exception:
            _cleanup_owned_workspace(work_dir, current_user)
            raise

    program = record.program_name or ""
    program_spec = resolve_program(program)
    rerun_adapter = program_spec.rerun_adapter if program_spec else None
    source = "WorkbenchRerun"

    if rerun_adapter == "truss":
        work_dir, timestamp = make_work_dir(current_user, "TrussModelBuilder")
        node_path = copy_input(info.get("node_csv"), work_dir)
        member_path = copy_input(info.get("member_csv"), work_dir)
        exe_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "InHouseProgram", "TrussModelBuilder"))
        exe_path = os.path.join(exe_dir, "TrussModelBuilder.exe")
        job_id = submit_analysis_job(
            task_execute_truss, node_path, member_path, work_dir, exe_path, exe_dir,
            current_user, timestamp, source,
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "truss-assessment":
        work_dir, timestamp = make_work_dir(current_user, "TrussAssessment")
        bdf_path = copy_input(info.get("bdf_model"), work_dir)
        job_id = submit_analysis_job(
            task_execute_assessment, bdf_path, work_dir, current_user, timestamp, source,
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "bdf-scanner":
        work_dir, timestamp = make_work_dir(current_user, "BdfScanner")
        bdf_path = copy_input(info.get("bdf_model"), work_dir)
        job_id = submit_analysis_job(
            task_execute_bdfscanner, bdf_path, work_dir, current_user, timestamp, source,
            _rerun_bool(info.get("use_nastran"), False),
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "hp-scr":
        mode = str(info.get("analysis_mode") or ("POR" if "POR" in program.upper() else "PSA")).upper()
        work_dir, timestamp = make_work_dir(current_user, f"HpScr{mode}")
        bdf_path = copy_input(info.get("bdf_model"), work_dir)
        job_id = submit_analysis_job(
            task_execute_hpscr, bdf_path, work_dir, current_user, timestamp, source, mode,
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "f06-parser":
        work_dir, timestamp = make_work_dir(current_user, "F06Parser")
        f06_path = copy_input(info.get("f06_file"), work_dir)
        job_id = submit_analysis_job(
            task_execute_f06parser, f06_path, work_dir, current_user, timestamp, source,
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "mooring-fitting":
        work_dir, timestamp = make_work_dir(current_user, "MooringFitting")
        structure_path = copy_input(
            info.get("structure_csv"), work_dir, dest_name="MooringFittingData.csv",
        )
        load_path = copy_input(
            info.get("load_csv"), work_dir, dest_name="MooringFittingDataLoad.csv",
        )
        exe_path = os.path.abspath(os.path.join(
            _BACKEND_DIR, "InHouseProgram", "MooringFitting", "MooringFitting.exe",
        ))
        job_id = submit_analysis_job(
            task_execute_mooring_fitting,
            structure_path, load_path, work_dir, exe_path,
            current_user, timestamp, source, float(info.get("mf_safety_factor") or 1.25),
            info.get("load_scope") if info.get("load_scope") in LOAD_SCOPES else "all",
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "model-builder":
        work_dir, timestamp = make_work_dir(current_user, "HiTessModelBuilder")
        stru_path = copy_input(info.get("stru_csv"), work_dir, required=False)
        pipe_path = copy_input(info.get("pipe_csv"), work_dir, required=False)
        equip_path = copy_input(info.get("equip_csv"), work_dir, required=False)
        if not stru_path and not pipe_path:
            _cleanup_owned_workspace(work_dir, current_user)
            raise HTTPException(status_code=409, detail="Structural 또는 Piping 원본 CSV가 없어 재실행할 수 없습니다.")
        exe_path = os.path.abspath(os.path.join(
            _BACKEND_DIR, "InHouseProgram", "HiTessModeBuilder", "Cmb.Cli.exe",
        ))
        job_id = submit_analysis_job(
            task_execute_modelflow,
            stru_path, pipe_path, equip_path, work_dir, exe_path,
            current_user, timestamp, source,
            float(overrides.mesh_size if overrides.mesh_size is not None else (info.get("mesh_size") or 500.0)),
            overrides.ubolt_full_fix if overrides.ubolt_full_fix is not None
            else _rerun_bool(info.get("ubolt_full_fix"), False),
            overrides.run_nastran if overrides.run_nastran is not None
            else _rerun_bool(info.get("run_nastran"), False),
            info.get("nastran_path"),
            info.get("leg_z_tol"),
            info.get("mesh_size_structure"),
            info.get("mesh_size_pipe"),
            # 호선: 덮어쓰기 > 원본에서 사용자가 적은 값. 파일명에서 나온 값은 넘기지 않고 다시 제안받는다.
            overrides.hull_no if overrides.hull_no is not None
            else (info.get("hull_no") if info.get("hull_no_source") == "user" else None),
            queue_message="재실행 대기 중...",
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "simple-beam":
        work_dir, timestamp = make_work_dir(current_user, "SimpleBeam")
        input_json_path = copy_input(info.get("input_json"), work_dir)
        job_id = submit_analysis_job(
            task_execute_beam, input_json_path, work_dir, current_user, timestamp, source,
            owned_work_dir=work_dir,
        )

    elif rerun_adapter in ("group-module-unit", "side-passage"):
        program_name = "SidePassage" if rerun_adapter == "side-passage" else "GroupModuleUnit"
        work_dir, timestamp = make_work_dir(current_user, program_name)
        bdf_path = copy_input(info.get("bdf_model"), work_dir)
        job_id = submit_analysis_job(
            task_execute_groupmoduleunit,
            bdf_path, work_dir, current_user, timestamp, source,
            _rerun_bool(info.get("use_nastran"), False), program_name,
            # 사용자가 검증 전 확인 창에 적은 호선은 이어받는다(주석·파일명 호선은 다시 계산)
            info.get("hull_no") if info.get("hull_no_source") == "user" else None,
            queue_message="재실행 대기 중...",
            owned_work_dir=work_dir,
        )

    elif rerun_adapter == "hull-acceleration":
        work_dir, timestamp = make_work_dir(current_user, "HullAcceleration")
        # 샘플로 돌린 기록은 작업 폴더 밖(UNC) 샘플을 그대로 다시 쓴다(복사하면 DRM 이 감쌈).
        if _is_hull_accel_sample_pdf(info.get("pdf_file")):
            pdf_path = info.get("pdf_file")
        else:
            pdf_path = copy_input(info.get("pdf_file"), work_dir)
        constants_path = copy_input(
            info.get("constants"), work_dir, dest_name="constants.json", required=False,
        )
        overrides_path = copy_input(
            info.get("condition_overrides"), work_dir, dest_name="condition_overrides.json", required=False,
        )
        job_id = submit_analysis_job(
            task_execute_hull_acceleration,
            pdf_path, work_dir, current_user, timestamp, source, constants_path, overrides_path,
            owned_work_dir=work_dir,
        )

    else:
        raise HTTPException(
            status_code=422,
            detail="이 앱은 저장 파일 기반 재실행을 지원하지 않습니다. 앱에서 입력값을 불러와 새 해석을 시작하세요.",
        )

    return {
        "job_id": job_id,
        "source_analysis_id": analysis_id,
        "program_name": program,
        "message": "동일 입력으로 새 해석 작업을 제출했습니다.",
    }


# ==================== 작업 상태 조회 ====================

@router.get("/analysis/status/{job_id}")
def get_job_status(job_id: str, db: Session = Depends(database.get_db), current_user: str = Depends(require_auth)):
    """
    특정 Job ID의 현재 진행 상태를 반환합니다.
    """
    status = job_status_store.get(job_id)
    if status:
        assert_current_user_can_access_job(job_id, current_user, db, status)
        # 큐 가시성: 현재 실행 중(runningJobs)/대기 중(queuedJobs) 작업 수와,
        # 이 job 이 Pending 이면 대기열 순번(queuePosition)을 함께 노출한다.
        status.update(job_status_store.get_queue_stats(job_id))
        return status
    record = db.query(models.Analysis).filter(models.Analysis.job_id == job_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Job not found")
    if record.employee_id != current_user:
        user = db.query(models.User).filter(models.User.employee_id == current_user).first()
        if not user or not user.is_admin:
            raise HTTPException(status_code=403, detail="접근 권한이 없는 작업입니다.")
    return {
        "status": record.job_status or record.status,
        "progress": record.progress if record.progress is not None else 100,
        "message": record.job_message or record.status,
        "project": _serialize_analysis(record),
    }


@router.post("/analysis/{job_id}/cancel")
def cancel_analysis_job(
    job_id: str,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """실행/대기 중인 해석 작업을 중단합니다(소유자 또는 관리자).

    - 404: 공용 큐·PSA 스토어·DB 어디에도 없는 job
    - 403: 소유자도 관리자도 아님
    - 409: 이미 종료된 작업(스토어 terminal 이거나 스토어에서 만료돼 DB 기록만 남은 경우)
    """
    location = job_cancel_service.locate_job(job_id, db)
    if location is None:
        raise HTTPException(status_code=404, detail="해당 작업을 찾을 수 없습니다.")
    assert_current_user_can_access_owner(location.owner_id, current_user, db)
    if location.kind == "record":
        raise HTTPException(
            status_code=409,
            detail=f"이미 종료된 작업입니다(상태: {location.status or '?'})",
        )
    # PSA 는 자체 상태 어휘(running/done/...)를 쓰고 종료 판정·라이센스 해제를 서비스가 직접
    # 책임지므로 여기서 가로막지 않고 그대로 위임한다.
    if location.kind == "queue" and location.status in TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"이미 종료된 작업입니다(상태: {location.status})",
        )
    return job_cancel_service.cancel_located(job_id, location, requester=current_user, db=db)


# ==================== Truss Model Builder ====================

@router.post("/analysis/truss/request")
async def request_truss_analysis(
        node_file: UploadFile = File(...),
        member_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    Truss Model Builder 해석을 요청받아 파일을 저장하고 백그라운드 작업을 실행합니다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "TrussModelBuilder")
    node_path = await save_upload(node_file, work_dir)
    member_path = await save_upload(member_file, work_dir)

    exe_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "InHouseProgram", "TrussModelBuilder"))
    exe_path = os.path.join(exe_dir, "TrussModelBuilder.exe")

    job_id = submit_analysis_job(
        task_execute_truss, node_path, member_path, work_dir, exe_path, exe_dir, employee_id, timestamp, source,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


@router.get("/analysis/truss/sample-status")
def get_truss_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """Truss 샘플 실행 잔여 횟수 조회 — 페이지 진입 시 prefetch 용도."""
    quota = _check_sample_quota("truss", employee_id, db)
    return {
        "remaining": quota["remaining"],
        "limit": SAMPLE_DAILY_LIMIT,
        "is_admin": quota["is_admin"],
    }


def _find_truss_sample_csvs():
    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "TrussModelBuilder"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")

    node_src, member_src = None, None
    for fname in sorted(os.listdir(sample_dir)):
        if not fname.lower().endswith(".csv"):
            continue
        low = fname.lower()
        if "node" in low and node_src is None:
            node_src = os.path.join(sample_dir, fname)
        elif ("way" in low or "member" in low) and member_src is None:
            member_src = os.path.join(sample_dir, fname)
    if not node_src or not member_src:
        raise HTTPException(status_code=404, detail="샘플 CSV(NODE/WAY)를 찾을 수 없습니다.")
    return node_src, member_src


def _read_csv_preview_rows(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            return [row for row in csv.reader(handle)]
    except UnicodeDecodeError:
        with open(path, "r", encoding="cp949", newline="") as handle:
            return [row for row in csv.reader(handle)]


@router.get("/analysis/truss/sample-preview")
def preview_truss_sample(current_user: str = Depends(require_auth)):
    """Truss Model Builder 샘플 NODE/WAY CSV 미리보기."""
    node_src, member_src = _find_truss_sample_csvs()
    return {
        "node": {
            "filename": os.path.basename(node_src),
            "rows": _read_csv_preview_rows(node_src),
        },
        "member": {
            "filename": os.path.basename(member_src),
            "rows": _read_csv_preview_rows(member_src),
        },
    }


@router.post("/analysis/truss/run-sample")
async def run_truss_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """
    Truss Model Builder — 사내 표준 샘플 CSV(NODE/WAY)로 즉시 해석 실행.
    신규 사용자가 실제 입력 파일 없이도 동작과 결과 형식을 확인할 수 있도록 함.

    제한: 사번별 일일 1회 (관리자 무제한). source="WorkbenchSample" 로 기록되어
    사용 이력 / 통계 / 활동 로그에서 모두 제외됨.
    """
    quota = _check_sample_quota("truss", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    node_src, member_src = _find_truss_sample_csvs()

    work_dir, timestamp = make_work_dir(employee_id, "TrussModelBuilder")
    node_path = os.path.join(work_dir, os.path.basename(node_src))
    member_path = os.path.join(work_dir, os.path.basename(member_src))
    shutil.copyfile(node_src, node_path)
    shutil.copyfile(member_src, member_path)

    exe_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "InHouseProgram", "TrussModelBuilder"))
    exe_path = os.path.join(exe_dir, "TrussModelBuilder.exe")

    job_id = submit_analysis_job(
        task_execute_truss, node_path, member_path, work_dir, exe_path, exe_dir,
        employee_id, timestamp, SAMPLE_SOURCE_TAG,
        owned_work_dir=work_dir,
    )
    # 관리자가 아니면 카운트 소비 (관리자는 무제한이라 추적하지 않음)
    if not quota["is_admin"]:
        _consume_sample_quota("truss", employee_id)
    return {
        "job_id": job_id,
        "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


# ==================== Truss Structural Assessment ====================

@router.post("/analysis/assessment/request")
async def request_truss_assessment(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    Truss Structural Assessment 해석을 요청받아 BDF 파일을 저장하고 백그라운드 작업을 실행합니다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "TrussAssessment")
    bdf_path = await save_upload(bdf_file, work_dir)
    job_id = submit_analysis_job(
        task_execute_assessment, bdf_path, work_dir, employee_id, timestamp, source,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


@router.get("/analysis/assessment/sample-status")
def get_assessment_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("assessment", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


@router.post("/analysis/assessment/run-sample")
async def run_assessment_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """Truss Structural Assessment — 사내 표준 샘플 BDF로 즉시 해석 실행."""
    quota = _check_sample_quota("assessment", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "TrussStructuralAssessment"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")
    bdf_src = next((os.path.join(sample_dir, f) for f in sorted(os.listdir(sample_dir)) if f.lower().endswith(".bdf")), None)
    if not bdf_src:
        raise HTTPException(status_code=404, detail="샘플 BDF 파일을 찾을 수 없습니다.")

    work_dir, timestamp = make_work_dir(employee_id, "TrussAssessment")
    bdf_path = os.path.join(work_dir, os.path.basename(bdf_src))
    shutil.copyfile(bdf_src, bdf_path)

    job_id = submit_analysis_job(
        task_execute_assessment, bdf_path, work_dir, employee_id, timestamp, SAMPLE_SOURCE_TAG,
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("assessment", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


# ==================== BDF Scanner ====================

# ==================== Plate Structure Analysis (Plate Studio) ====================

@router.post("/analysis/plate-structure/request")
async def request_plate_structure(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("PlateStudio"),
        current_user: str = Depends(require_auth)
):
    """Plate Studio 가 내보낸 BDF 를 받아 Nastran SOL 101 해석 + 결과 파싱 작업을 시작한다.

    저장 위치: userConnection/{timestamp}_{employee_id}_PlateStructure/
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "PlateStructure")
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_plate_structure,
        bdf_path, work_dir, employee_id, timestamp, source,
        queue_message="대기 중...",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


@router.post("/analysis/bdfscanner/request")
async def request_bdfscanner(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        use_nastran: bool = Form(False),
        source: str = Form("Workbench"),
        program_name: str = Form("BdfScanner"),
        current_user: str = Depends(require_auth)
):
    """
    BDF Scanner 작업을 요청받아 BDF 파일을 저장하고 백그라운드 작업을 실행합니다.
    use_nastran=True 이면 --nastran 옵션으로 Nastran 해석 후 F06 요약까지 수행합니다.
    program_name 으로 userConnection 하위 폴더 접미사를 지정합니다 (기본값: BdfScanner).
    """
    _verify_employee_self(employee_id, current_user)
    safe_name = "".join(c for c in program_name if c.isalnum() or c in "_-")[:40] or "BdfScanner"
    work_dir, timestamp = make_work_dir(employee_id, safe_name)
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_bdfscanner, bdf_path, work_dir, employee_id, timestamp, source, use_nastran,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# ==================== HP-SCR 배관응력 해석 ====================

@router.post("/analysis/hpscr/request")
async def request_hpscr(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        analysis_mode: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    HP-SCR 배관응력 해석을 요청받아 BDF 파일을 저장하고 백그라운드 작업을 실행합니다.

    analysis_mode : 'PSA' | 'POR'
      - PSA → InHouseProgram/HPSCR/PSA_Assessment_CLI.exe
      - POR → InHouseProgram/HPSCR/POR_Assessment_CLI.exe
    공통 결과: HP-SCR-PSA-REPORT.xlsx
    """
    _verify_employee_self(employee_id, current_user)

    mode = (analysis_mode or "").upper()
    if mode not in ("PSA", "POR"):
        raise HTTPException(status_code=400, detail="analysis_mode 는 'PSA' 또는 'POR' 만 허용됩니다.")

    work_dir, timestamp = make_work_dir(employee_id, f"HpScr{mode}")
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_hpscr, bdf_path, work_dir, employee_id, timestamp, source, mode,
        owned_work_dir=work_dir,
    )

    return {"job_id": job_id}


@router.get("/analysis/hpscr/sample-status")
def get_hpscr_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("hpscr", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


@router.post("/analysis/hpscr/run-sample")
async def run_hpscr_sample(
        mode: str = Query("PSA", description="PSA | POR — 샘플 실행 모드"),
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """HP-SCR — 사내 표준 샘플 BDF 로 PSA 또는 POR 즉시 실행.
    mode 에 따라 SampleFile/HPSCR 내의 *PSA*.bdf / *POR*.bdf 자동 선택.
    """
    m = (mode or "").upper()
    if m not in ("PSA", "POR"):
        raise HTTPException(status_code=400, detail="mode 는 'PSA' 또는 'POR' 만 허용됩니다.")

    quota = _check_sample_quota("hpscr", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "HPSCR"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")
    bdf_src = next(
        (os.path.join(sample_dir, f) for f in sorted(os.listdir(sample_dir))
         if f.lower().endswith(".bdf") and m.lower() in f.lower()),
        None,
    )
    if not bdf_src:
        raise HTTPException(status_code=404, detail=f"샘플 {m} BDF 파일을 찾을 수 없습니다.")

    work_dir, timestamp = make_work_dir(employee_id, f"HpScr{m}")
    bdf_path = os.path.join(work_dir, os.path.basename(bdf_src))
    shutil.copyfile(bdf_src, bdf_path)

    job_id = submit_analysis_job(
        task_execute_hpscr, bdf_path, work_dir, employee_id, timestamp, SAMPLE_SOURCE_TAG, m,
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("hpscr", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG, "mode": m,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


# ==================== ModuleUnitStudio 자세안정성 해석 ====================

class ModuleStabilityRequest(BaseModel):
    posturePath: str
    source: Optional[str] = "ModuleUnitStudio"


@router.post("/analysis/module-stability/upload")
async def upload_module_stability_artifact(
        file: UploadFile = File(...),
        employee_id: str = Form(...),
        parent_analysis_id: int = Form(...),
        artifact_kind: str = Form("posture"),
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth)
):
    """
    ModuleUnitStudio 자세안정성 평가 입력 파일을 GroupModuleUnit BDF 폴더로 업로드한다.
    Studio (Electron) 가 자기 PC 의 로컬 폴더에만 파일을 갖고 있을 때, 서버 PC 가 그 파일을
    읽을 수 있도록 원본 BDF 와 같은 폴더로 옮긴다.

    body (multipart/form-data):
      file           : 업로드 파일 (예: <stem>_edit_posture.json 또는 <stem>_edited.json)
      employee_id    : 업로드 주체 사번 (require_auth 의 current_user 와 같아야 한다)
      parent_analysis_id : BDF 검증으로 생성된 GroupModuleUnit Analysis.id
      artifact_kind  : 'posture' | 'edited' — 로깅/식별용. 폴더 분기는 안 함.

    반환: { ok, remotePath, folderPath, fileName }
      remotePath  = 절대경로. 이후 /api/analysis/module-stability/request 의 posturePath 로 사용.
    """
    if employee_id != current_user:
        raise HTTPException(status_code=403, detail="employee_id 가 인증 사용자와 일치하지 않습니다.")

    parent = db.query(models.Analysis).filter(
        models.Analysis.id == parent_analysis_id
    ).first()
    if parent is None:
        raise HTTPException(status_code=404, detail=f"Parent Analysis (id={parent_analysis_id}) not found")
    assert_current_user_can_access_owner(parent.employee_id, current_user, db)
    if parent.program_name not in LIFTING_PARENT_PROGRAMS:
        raise HTTPException(
            status_code=400,
            detail=f"Parent program_name '{parent.program_name}' is not supported",
        )
    bdf_path = (parent.input_info or {}).get("bdf_model")

    if not bdf_path or not os.path.exists(bdf_path):
        raise HTTPException(status_code=400, detail=f"Parent BDF 파일을 찾을 수 없습니다: {bdf_path}")

    user_root_abs = os.path.abspath(_USER_CONNECTION_DIR)
    bdf_abs = os.path.abspath(bdf_path)
    user_root_cmp = os.path.normcase(user_root_abs)
    bdf_cmp = os.path.normcase(bdf_abs)
    if not _is_within_dir(user_root_cmp, bdf_cmp):
        raise HTTPException(status_code=403, detail="Parent BDF 경로가 userConnection 디렉터리 밖에 있습니다.")
    assert_current_user_can_access_path(bdf_abs, current_user, db, _USER_CONNECTION_DIR)

    # ModuleAnalysis.Cli 와 unit-structural endpoint 모두 posture/stability 파일이
    # parent BDF 와 같은 폴더에 있다고 가정한다.
    work_dir = os.path.dirname(bdf_abs)

    # 파일명에 경로 분리자 차단 (..\ ../ 등 보안).
    safe_name = os.path.basename(file.filename or "artifact.json")
    if not safe_name or safe_name in (".", ".."):
        raise HTTPException(status_code=400, detail="유효하지 않은 파일명입니다.")

    target_path = os.path.abspath(os.path.join(work_dir, safe_name))
    # 경로 탈출 차단 — work_dir 외부로 못 빠져나가게.
    if not _is_within_dir(work_dir, target_path):
        raise HTTPException(status_code=400, detail="경로 탈출 시도 차단")

    target_path = await save_upload(
        file,
        work_dir,
        error_prefix="파일 저장 오류",
        dest_name=safe_name,
        max_bytes=MODULE_STABILITY_UPLOAD_MAX_BYTES,
    )

    return {
        "ok": True,
        "remotePath": target_path,
        "folderPath": work_dir,
        "fileName": safe_name,
        "artifactKind": artifact_kind,
    }


@router.post("/analysis/module-stability/request")
async def request_module_stability(
        req: ModuleStabilityRequest,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth)
):
    """
    ModuleUnitStudio 자세안정성 해석 요청.
    Electron viewer host adapter 가 _posture.json 절대경로를 넘기면 백엔드가
    ModuleAnalysis.Cli.exe 를 실행하고 _stability.json 결과를 job 상태에 보관한다.
    """
    # posturePath 는 Studio (viewer) 가 제공하는 절대경로. 반드시 userConnection 디렉터리 내부여야 한다.
    # prefix 검사 누락 시 서버 디스크의 임의 JSON 파일을 ModuleAnalysis.Cli.exe 에 spawn 인자로 넘길 수 있다.
    posture_abs = os.path.abspath(req.posturePath or "")
    user_root = _USER_CONNECTION_DIR
    if not _is_within_dir(user_root, posture_abs):
        raise HTTPException(
            status_code=400,
            detail="posturePath 가 userConnection 디렉터리 밖에 있습니다.",
        )
    assert_current_user_can_access_path(posture_abs, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isfile(posture_abs):
        raise HTTPException(status_code=400, detail=f"posturePath 가 파일이 아닙니다: {posture_abs}")

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    job_id = submit_analysis_job(
        task_execute_module_stability,
        posture_abs,
        current_user,
        timestamp,
        req.source or "ModuleUnitStudio",
        queue_message="자세안정성 해석 대기 중...",
        metadata=JobMetadata(
            employee_id=current_user,
            program_name="ModuleStability",
        ),
    )

    return {"job_id": job_id, "jobId": job_id}


@router.post("/analysis/module-stability/optimize")
async def optimize_module_hoist_positions(
        req: ModuleStabilityRequest,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth)
):
    """
    ModuleUnitStudio 권상 위치 자동 선정 요청.
    저장된 _posture.json 을 seed 로 받아 ModuleAnalysis.Cli --optimize 가 자세안정성
    평가 절차로 후보 권상 그룹을 비교하고 best 그룹을 반환한다.
    """
    posture_abs = os.path.abspath(req.posturePath or "")
    user_root = _USER_CONNECTION_DIR
    if not _is_within_dir(user_root, posture_abs):
        raise HTTPException(
            status_code=400,
            detail="posturePath 가 userConnection 디렉터리 밖에 있습니다.",
        )
    assert_current_user_can_access_path(posture_abs, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isfile(posture_abs):
        raise HTTPException(status_code=400, detail=f"posturePath 가 파일이 아닙니다: {posture_abs}")

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    job_id = submit_analysis_job(
        task_optimize_module_hoist_positions,
        posture_abs,
        current_user,
        timestamp,
        req.source or "ModuleUnitStudio",
        queue_message="권상 위치 최적화 대기 중...",
        metadata=JobMetadata(
            employee_id=current_user,
            program_name="ModuleHoistOptimize",
        ),
    )

    return {"job_id": job_id, "jobId": job_id}


@router.get("/analysis/module-stability/{job_id}/status")
async def get_module_stability_status(
    job_id: str,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """ModuleUnitStudio 전용 job status alias."""
    return get_job_status(job_id, db, current_user)


# ==================== Group & Module Unit 권상 구조 해석 ====================

@router.post("/analysis/groupmoduleunit/request")
async def request_groupmoduleunit(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        use_nastran: bool = Form(False),
        source: str = Form("Workbench"),
        hull_no: Optional[str] = Form(None),
        current_user: str = Depends(require_auth)
):
    """
    Group & Module Unit 권상 구조 해석 — Step1 BDF 입력 검증.
    hull_no(선택) = 검증 전 확인 창에서 적은 호선. 비우면 BDF 주석 → 파일명 앞 4자리.
    NastranBridge (`nastran_bridge.py`) 로 BDF 모델 JSON 을 산출하고
    프론트 ValidationStepLog 가 기대하는 step1 schema 로 변환한다.
    use_nastran=True 인 경우 추후 단계에서 validate-run 으로 F06 검증까지 확장한다.
    """
    _verify_employee_self(employee_id, current_user)
    program_name = "SidePassage" if str(source).lower() == "sidepassage" else "GroupModuleUnit"
    work_dir, timestamp = make_work_dir(employee_id, program_name)
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, source, use_nastran, program_name, hull_no,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


@router.post("/analysis/trusslifting/request")
async def request_trusslifting(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    Truss Module Lifting — 글로벌 Truss BDF 입력 검증(2026-11-17).
    GroupModuleUnit 검증 작업(bridge 로 <stem>.json 생성)을 그대로 쓰고, 폴더명과 DB program_name 만
    TrussModuleLifting 으로 남긴다. 이 레코드가 Studio 권상 흐름(업로드, 자세안정성, Unit 구조 해석)의 부모가 된다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, TRUSS_LIFTING_PROGRAM)
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, source, False, TRUSS_LIFTING_PROGRAM,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# Truss Module Lifting 샘플 = 이 파일 하나로 고정(2026-11-18 사용자 지시). 폴더의 다른 BDF 로 넘어가지 않는다.
# SampleFile/**/*.bdf 는 git 제외라 145 에는 손으로 복사해야 한다.
TRUSS_LIFTING_SAMPLE_BDF = "174k_2tk_rev5_DesignNo.6.bdf"


def _truss_lifting_sample_path() -> str:
    return os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "TrussLifting", TRUSS_LIFTING_SAMPLE_BDF))


@router.get("/analysis/trusslifting/sample-status")
def get_trusslifting_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("trusslifting", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


@router.post("/analysis/trusslifting/run-sample")
async def run_trusslifting_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """Truss Module Lifting — 고정 샘플 BDF(174k)로 글로벌 BDF 검증을 바로 실행한다."""
    quota = _check_sample_quota("trusslifting", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    bdf_src = _truss_lifting_sample_path()
    if not os.path.isfile(bdf_src):
        raise HTTPException(status_code=404, detail=f"샘플 BDF 가 서버에 없습니다: SampleFile/TrussLifting/{TRUSS_LIFTING_SAMPLE_BDF}")

    work_dir, timestamp = make_work_dir(employee_id, TRUSS_LIFTING_PROGRAM)
    bdf_path = os.path.join(work_dir, TRUSS_LIFTING_SAMPLE_BDF)
    shutil.copyfile(bdf_src, bdf_path)

    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, SAMPLE_SOURCE_TAG, False, TRUSS_LIFTING_PROGRAM,
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("trusslifting", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


@router.post("/analysis/sidepassage/request")
async def request_sidepassage(
        bdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        use_nastran: bool = Form(False),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    Side Passage Assessment — Step1 BDF 입력 검증.
    GroupModuleUnit 검증 엔진은 재사용하되 userConnection 폴더명과 DB program_name 은
    SidePassage 로 기록한다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "SidePassage")
    bdf_path = await save_upload(bdf_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, source, use_nastran, "SidePassage",
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


@router.get("/analysis/sidepassage/sample-status")
def get_sidepassage_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("sidepassage", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


@router.post("/analysis/sidepassage/run-sample")
async def run_sidepassage_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """Side Passage Assessment — 사내 표준 샘플 BDF로 즉시 Step1 검증 실행 (use_nastran=False).

    GMU 샘플과 동일한 흐름이되 program_name 을 "SidePassage" 로 넘겨
    userConnection 폴더명과 DB 기록이 Side Passage 로 남게 한다.
    """
    quota = _check_sample_quota("sidepassage", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "SidePassage"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")
    bdf_src = next((os.path.join(sample_dir, f) for f in sorted(os.listdir(sample_dir)) if f.lower().endswith(".bdf")), None)
    if not bdf_src:
        raise HTTPException(status_code=404, detail="샘플 BDF 파일을 찾을 수 없습니다.")

    work_dir, timestamp = make_work_dir(employee_id, "SidePassage")
    bdf_path = os.path.join(work_dir, os.path.basename(bdf_src))
    shutil.copyfile(bdf_src, bdf_path)

    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, SAMPLE_SOURCE_TAG, False,  # use_nastran=False
        "SidePassage",
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("sidepassage", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


@router.get("/analysis/groupmoduleunit/sample-status")
def get_gmu_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("groupmoduleunit", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


@router.post("/analysis/groupmoduleunit/run-sample")
async def run_gmu_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """Group & Module Unit 권상 — 사내 표준 샘플 BDF로 즉시 Step1 검증 실행 (use_nastran=False)."""
    quota = _check_sample_quota("groupmoduleunit", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "GroupModuleUnit"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")
    bdf_src = next((os.path.join(sample_dir, f) for f in sorted(os.listdir(sample_dir)) if f.lower().endswith(".bdf")), None)
    if not bdf_src:
        raise HTTPException(status_code=404, detail="샘플 BDF 파일을 찾을 수 없습니다.")

    work_dir, timestamp = make_work_dir(employee_id, "GroupModuleUnit")
    bdf_path = os.path.join(work_dir, os.path.basename(bdf_src))
    shutil.copyfile(bdf_src, bdf_path)

    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, SAMPLE_SOURCE_TAG, False,  # use_nastran=False
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("groupmoduleunit", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


@router.post("/analysis/groupmoduleunit/request-from-path")
async def request_groupmoduleunit_from_path(
        bdf_server_path: str = Form(...),
        employee_id: str = Form(...),
        use_nastran: bool = Form(False),
        source: str = Form("Workbench"),
        hull_no: Optional[str] = Form(None),
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth)
):
    """
    기존 서버 BDF 경로로 GMU 검증을 요청합니다.
    HiTESS Model Builder 등 다른 프로그램에서 생성된 BDF를 프로그램 간 연계로 바로 넘길 때 사용합니다.
    """
    _verify_employee_self(employee_id, current_user)

    abs_path = os.path.abspath(bdf_server_path)
    if not _is_within_dir(_USER_CONNECTION_DIR, abs_path):
        raise HTTPException(status_code=400, detail="허용되지 않은 파일 경로입니다.")
    assert_current_user_can_access_path(abs_path, current_user, db, _USER_CONNECTION_DIR)
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="BDF 파일을 찾을 수 없습니다.")

    program_name = "SidePassage" if str(source).lower() == "sidepassage" else "GroupModuleUnit"
    work_dir, timestamp = make_work_dir(employee_id, program_name)
    bdf_path = os.path.join(work_dir, os.path.basename(abs_path))
    try:
        shutil.copy2(abs_path, bdf_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"파일 복사 오류: {str(e)}")

    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        bdf_path, work_dir, employee_id, timestamp, source, use_nastran, program_name, hull_no,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


class DeckFixRequest(BaseModel):
    employee_id: str
    # None 이면 고칠 수 있는 문제를 전부 고친다.
    codes: Optional[list[str]] = None
    use_nastran: bool = False


@router.post("/analysis/groupmoduleunit/{analysis_id}/deck-fix")
def fix_groupmoduleunit_deck(
        analysis_id: int,
        payload: DeckFixRequest,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """BDF 검증에서 찾은 구간 경계 문제(BEGIN BULK 누락 등)를 고친 수정본으로 다시 검증한다.

    사용자가 페이지에서 확인한 뒤에만 부른다. 원본 BDF 는 건드리지 않고, 새 작업 폴더에 같은 파일명의
    수정본을 만들어 request-from-path 와 같은 검증 작업을 띄운다. 응답의 fixedPath 를 페이지가 이후
    '다시 검증' 입력으로 쓴다.
    """
    _verify_employee_self(payload.employee_id, current_user)
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if record is None or record.program_name not in LIFTING_PARENT_PROGRAMS:
        raise HTTPException(status_code=404, detail="BDF 검증 기록을 찾을 수 없습니다.")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)
    src = (record.input_info or {}).get("bdf_model")
    if not src:
        raise HTTPException(status_code=404, detail="검증한 BDF 경로가 기록에 없습니다.")
    abs_src = os.path.abspath(src)
    if not _is_within_dir(_USER_CONNECTION_DIR, abs_src):
        raise HTTPException(status_code=400, detail="허용되지 않은 파일 경로입니다.")
    if not os.path.isfile(abs_src):
        raise HTTPException(status_code=404, detail="BDF 파일이 보관 기간이 지나 삭제되었습니다.")

    fixed_lines, applied = apply_deck_fixes_lines(read_deck_lines(abs_src), payload.codes)
    if not applied:
        raise HTTPException(status_code=400, detail="자동으로 고칠 문제가 없습니다.")

    work_dir, timestamp = make_work_dir(payload.employee_id, record.program_name)
    fixed_path = os.path.join(work_dir, os.path.basename(abs_src))
    # latin-1 로 읽고 써서 고치지 않은 줄은 바이트 그대로 둔다(cp949 주석 보존).
    with open(fixed_path, "w", encoding="latin-1", newline="") as f:
        f.write("".join(fixed_lines))

    source = "SidePassage" if record.program_name == "SidePassage" else "Workbench"
    job_id = submit_analysis_job(
        task_execute_groupmoduleunit,
        fixed_path, work_dir, payload.employee_id, timestamp, source, payload.use_nastran, record.program_name,
        # 사용자가 적은 호선은 수정본 검증에도 이어받는다
        (record.input_info or {}).get("hull_no") if (record.input_info or {}).get("hull_no_source") == "user" else None,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "fixedPath": fixed_path, "applied": applied}


@router.get("/analysis/groupmoduleunit/{parent_id}/artifacts")
def get_groupmoduleunit_artifacts(
        parent_id: int,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """GroupModuleUnit/SidePassage parent BDF 폴더의 다운로드 가능한 lifting 산출물 목록.

    Studio 가 권상 구조 해석을 수행하면 parent BDF 와 같은 폴더에
    <stem>_lifting.bdf/.f06/.op2, <stem>_edited.bdf 가 생성된다. 프론트 Step3
    (해석 결과 확인)가 이 목록으로 다운로드 버튼을 만든다. 존재하는 파일만 반환한다.
    """
    parent = db.query(models.Analysis).filter(
        models.Analysis.id == parent_id
    ).first()
    if parent is None:
        raise HTTPException(status_code=404, detail=f"Parent Analysis (id={parent_id}) not found")
    if parent.program_name not in LIFTING_PARENT_PROGRAMS:
        raise HTTPException(
            status_code=400,
            detail=f"Parent program_name '{parent.program_name}' is not supported",
        )
    assert_current_user_can_access_owner(parent.employee_id, current_user, db)
    bdf_model = (parent.input_info or {}).get("bdf_model")

    if not bdf_model:
        raise HTTPException(status_code=404, detail="부모 BDF 경로를 찾을 수 없습니다.")
    folder = os.path.dirname(os.path.abspath(bdf_model))
    # 방어: 산출물 폴더는 반드시 userConnection 하위여야 한다.
    if not _is_within_dir(_USER_CONNECTION_DIR, folder):
        raise HTTPException(status_code=403, detail="허용되지 않은 경로입니다.")
    assert_current_user_can_access_path(folder, current_user, db, _USER_CONNECTION_DIR)
    stem = os.path.splitext(os.path.basename(bdf_model))[0]
    # Wire 포함 구조 해석 전이면 원본 모델 BDF 를 대신 노출한다(받을 BDF 가 항상 하나는 있게).
    artifacts = scan_lifting_artifacts(folder, stem, source_bdf=bdf_model)
    # 이 parent 로 실행된 Unit 구조 해석 중 가장 최근 Success 레코드 — WorkBench 페이지의 '검토 보고서' 버튼이 쓴다.
    # input_info 는 JSON 컬럼이라 DB 방언에 따라 JSON 경로 질의가 다르므로 후보를 파이썬에서 거른다(레코드 수가 작다).
    unit_id = None
    candidates = _ordered_analysis_rows(
        db,
        db.query(models.Analysis).filter(
            models.Analysis.program_name == "UnitStructuralAnalysis",
            models.Analysis.employee_id == parent.employee_id,
            models.Analysis.status == "Success",
        ),
        limit=200,
    )
    # 소모듈 Case (Truss) — Case 마다 가장 최근 성공 1건과 그 Case 의 산출물. Case 없는 실행은 예전처럼 위 두 값으로 나간다.
    cases: list[dict] = []
    seen_cases: set[str] = set()
    for cand in candidates:
        info = cand.input_info or {}
        if info.get("parent_analysis_id") != parent_id:
            continue
        if unit_id is None:
            unit_id = cand.id
        case_id = info.get("case_id")
        if not isinstance(case_id, str) or not case_id or case_id in seen_cases:
            continue
        seen_cases.add(case_id)
        cases.append({
            "caseId": case_id,
            "caseName": info.get("case_name"),
            "unitStructuralAnalysisId": cand.id,
            "artifacts": scan_lifting_artifacts(folder, f"{stem}__{case_id}", exact=True),
        })
    return {"folder": folder, "artifacts": artifacts, "unitStructuralAnalysisId": unit_id, "cases": cases}


# ==================== Unit Structural Analysis (Lifting + Nastran) ===========

def _validate_unit_stability_path(stability_path: Optional[str], bdf_path: str) -> str:
    """stability JSON 경로 보안 검증 — 통과하면 절대경로를 돌려준다.

    (1) 절대경로, (2) parent BDF 와 같은 폴더 안, (3) userConnection 디렉터리 하위,
    (4) .json 확장자, (5) 실제 존재 — 모두 만족해야 한다.
    """
    stab_abs = os.path.abspath(stability_path or "")
    bdf_dir_abs = os.path.dirname(os.path.abspath(bdf_path))
    user_root_abs = os.path.abspath(_USER_CONNECTION_DIR)
    if not stability_path or not os.path.isabs(stability_path):
        raise HTTPException(status_code=400, detail="stability_path 는 절대경로여야 합니다.")
    if not stab_abs.lower().endswith(".json"):
        raise HTTPException(status_code=400, detail="stability_path 는 .json 파일이어야 합니다.")
    if not _is_within_dir(user_root_abs, stab_abs):
        raise HTTPException(status_code=400,
                            detail="stability_path 가 userConnection 디렉터리 안에 있지 않습니다.")
    if os.path.dirname(stab_abs) != bdf_dir_abs:
        raise HTTPException(status_code=400,
                            detail="stability_path 가 parent BDF 와 같은 폴더에 있지 않습니다.")
    if not os.path.exists(stab_abs):
        raise HTTPException(status_code=400, detail=f"stability_path 파일을 찾을 수 없습니다: {stab_abs}")
    return stab_abs


def _load_unit_parent_bdf(parent_analysis_id: Any, db: Session, current_user: str) -> str:
    """Unit 구조 해석의 parent(GroupModuleUnit/SidePassage) 원본 BDF 경로를 검증해 돌려준다."""
    try:
        parent_analysis_id = int(parent_analysis_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="parentAnalysisId 가 필요합니다.")
    parent = db.query(models.Analysis).filter(models.Analysis.id == parent_analysis_id).first()
    if parent is None:
        raise HTTPException(status_code=404, detail=f"Parent Analysis (id={parent_analysis_id}) not found")
    assert_current_user_can_access_owner(parent.employee_id, current_user, db)
    if parent.program_name not in LIFTING_PARENT_PROGRAMS:
        raise HTTPException(status_code=400,
                            detail=f"Parent program_name '{parent.program_name}' is not supported")
    if parent.status != "Success":
        raise HTTPException(status_code=400,
                            detail=f"Parent BDF 검증이 성공 상태가 아닙니다 (status={parent.status})")
    bdf_path = (parent.input_info or {}).get("bdf_model")
    if not bdf_path or not os.path.exists(bdf_path):
        raise HTTPException(status_code=400, detail=f"Parent BDF 파일을 찾을 수 없습니다: {bdf_path}")
    assert_current_user_can_access_path(bdf_path, current_user, db, _USER_CONNECTION_DIR)
    return bdf_path


def _load_unit_structural_record(analysis_id: Any, db: Session, current_user: str) -> "models.Analysis":
    """성공한 Unit 구조 해석 레코드(UnitStructuralAnalysis)를 권한 검사 후 돌려준다."""
    try:
        analysis_id = int(analysis_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="analysisId 가 필요합니다.")
    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail=f"Unit 구조 해석 결과(id={analysis_id})를 찾을 수 없습니다.")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)
    if record.program_name != "UnitStructuralAnalysis":
        raise HTTPException(status_code=400, detail=f"지원하지 않는 해석 종류입니다: {record.program_name}")
    if record.status != "Success":
        raise HTTPException(status_code=409, detail="성공한 Unit 구조 해석 결과가 아닙니다.")
    return record


def _read_userconnection_file(path: Optional[str], current_user: str, db: Session, label: str) -> bytes:
    """userConnection 안의 파일을 read() 한 바이트로 돌려준다.

    FileResponse 는 Content-Length 를 stat(=DRM 암호화 크기)로 잡아 본문과 어긋날 수 있어
    (ERR_CONTENT_LENGTH_MISMATCH) 항상 읽은 바이트로 Response 를 만든다.
    """
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"{label} 파일을 찾을 수 없습니다: {path}")
    abs_path = os.path.abspath(path)
    if not _is_within_dir(_USER_CONNECTION_DIR, abs_path):
        raise HTTPException(status_code=403, detail="허용되지 않은 경로입니다.")
    assert_current_user_can_access_path(abs_path, current_user, db, _USER_CONNECTION_DIR)
    with open(abs_path, "rb") as f:
        return f.read()


def _attachment_response(data: bytes, file_name: str, media_type: str) -> Response:
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(file_name)}",
        "X-Filename": urllib.parse.quote(file_name),
    })


@router.post("/analysis/unit-structural/lifting-bdf")
def download_unit_lifting_bdf(
        payload: dict = Body(...),
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """구조 해석에 들어가는 **Wire 포함 BDF** 를 내려준다(Studio Analysis 탭 'BDF 다운로드').

    payload = {parentAnalysisId, stabilityPath, safetyFactor, analysisId?}

    - analysisId 가 오면(구조 해석 성공 후) 그 해석이 **실제로 푼** `_lifting.bdf` 를 그대로
      내려준다 — 같은 화면에서 받는 OP2 와 짝이 맞아야 하기 때문이다.
    - 없으면(자세안정성 평가 후, 해석 전) 해석과 같은 함수(`build_lifting_bdf`)로 임시 폴더에
      새로 만들어 내려주고 지운다. 해석 산출물(`<stem>_lifting.*`)은 건드리지 않는다.
    """
    if payload.get("analysisId") not in (None, ""):
        record = _load_unit_structural_record(payload.get("analysisId"), db, current_user)
        lifting_bdf = (record.result_info or {}).get("liftingBdf")
        data = _read_userconnection_file(lifting_bdf, current_user, db, "Wire 포함 BDF")
        return _attachment_response(data, os.path.basename(str(lifting_bdf)), "text/plain; charset=utf-8")

    bdf_path = _load_unit_parent_bdf(payload.get("parentAnalysisId"), db, current_user)
    stab_abs = _validate_unit_stability_path(payload.get("stabilityPath"), bdf_path)
    try:
        safety_factor = float(payload.get("safetyFactor", 1.2))
    except (TypeError, ValueError):
        safety_factor = float("nan")
    if not math.isfinite(safety_factor) or safety_factor <= 0:
        raise HTTPException(status_code=400, detail="safetyFactor: 하중계수는 0보다 큰 유한한 숫자여야 합니다.")

    bdf_dir = os.path.dirname(os.path.abspath(bdf_path))
    # 소모듈 Case 면 그 Case 의 이름 머리(`<bdfStem>__<caseId>`)로 만든다 — 해석과 같은 소모듈 모델을 쓴다.
    stem, case_id = resolve_work_stem(bdf_path, stab_abs)
    # 해석 산출물과 같은 파일명을 하위 임시 폴더에 쓴다 — 이름까지 같게 만들어야 BDF 본문이
    # 해석본과 달라지지 않고, 폴더가 달라 진행 중인 해석의 파일과도 섞이지 않는다.
    work = tempfile.mkdtemp(prefix="_lifting_bdf_export_", dir=bdf_dir)
    try:
        lifting_bdf = os.path.join(work, f"{stem}_lifting.bdf")
        try:
            build_lifting_bdf(
                bdf_path, stab_abs, safety_factor,
                lifting_bdf,
                os.path.join(work, f"{stem}_lifting_meta.json"),
                os.path.join(work, f"{stem}_edited.bdf"),
                **({"work_stem": stem} if case_id else {}),
            )
        except subprocess.TimeoutExpired as e:
            raise HTTPException(status_code=504, detail=f"Wire 포함 BDF 생성 시간 초과: {e}")
        except (RuntimeError, FileNotFoundError) as e:
            raise HTTPException(status_code=500, detail=f"Wire 포함 BDF 생성 실패: {e}")
        with open(lifting_bdf, "rb") as f:
            data = f.read()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _attachment_response(data, f"{stem}_lifting.bdf", "text/plain; charset=utf-8")


@router.get("/analysis/unit-structural/{analysis_id}/op2")
def download_unit_structural_op2(
        analysis_id: int,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """Unit 구조 해석이 푼 `_lifting.bdf` 의 결과 OP2 를 내려준다(PARAM,POST,-1 산출물)."""
    record = _load_unit_structural_record(analysis_id, db, current_user)
    info = record.result_info or {}
    # liftingOp2 는 이 기능 이후 실행분부터 기록된다 — 이전 결과는 liftingBdf 옆에서 찾는다.
    op2_path = info.get("liftingOp2") or find_lifting_op2(info.get("liftingBdf"))
    if not op2_path:
        raise HTTPException(status_code=404, detail="이 해석의 OP2 파일을 찾을 수 없습니다.")
    data = _read_userconnection_file(op2_path, current_user, db, "OP2")
    # Nastran 이 소문자로 쓴 이름 대신 BDF 와 같은 대소문자로 내려준다.
    bdf_name = os.path.basename(info.get("liftingBdf") or op2_path)
    return _attachment_response(data, os.path.splitext(bdf_name)[0] + ".op2", "application/octet-stream")


@router.get("/analysis/unit-structural/{analysis_id}/result-set")
def get_unit_structural_result_set(
        analysis_id: int,
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """지난 Unit 구조 해석을 Studio 로 다시 볼 자료 — 해석에 쓴 모델 JSON + 결과 JSON (읽기 전용 보기용).

    계획: docs/plans/2026-11-11-mu-past-structural-result-view.md. 모델 고르는 규칙은
    `unit_structural_result_set.choose_result_set_files`.
    """
    record = _load_unit_structural_record(analysis_id, db, current_user)
    info = record.result_info or {}
    chosen = choose_result_set_files(info)
    if not chosen["model"]:
        raise HTTPException(status_code=404, detail="이 해석에 쓴 모델 파일을 찾을 수 없습니다(보관 기간이 지났을 수 있습니다).")
    if not chosen["result"]:
        raise HTTPException(status_code=404, detail="이 해석의 결과 파일을 찾을 수 없습니다(보관 기간이 지났을 수 있습니다).")
    try:
        model = parse_json_bytes(_read_userconnection_file(chosen["model"], current_user, db, "모델 JSON"), "모델 JSON")
        result = parse_json_bytes(_read_userconnection_file(chosen["result"], current_user, db, "결과 JSON"), "결과 JSON")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not isinstance(model, dict) or not isinstance(result, dict):
        raise HTTPException(status_code=422, detail="모델·결과 파일 형식이 올바르지 않습니다.")
    # Wire·훅 위치(자세안정성 결과)는 없어도 연다 — 그때는 부재 응력만 보이고 Wire 는 빠진다고 알린다.
    stability = None
    warnings = list(chosen["warnings"])
    if chosen["stability"]:
        try:
            stability = parse_json_bytes(
                _read_userconnection_file(chosen["stability"], current_user, db, "자세안정성 JSON"), "자세안정성 JSON")
        except (ValueError, HTTPException):
            stability = None
    if not isinstance(stability, dict):
        stability = None
        warnings.append("이 해석의 자세안정성 결과가 없어 Wire·훅 위치 없이 부재 응력만 보입니다.")

    hull_no = None
    parent_id = info.get("parentAnalysisId")
    if parent_id:
        parent = db.query(models.Analysis).filter(models.Analysis.id == parent_id).first()
        hull_no = ((parent.input_info or {}) if parent else {}).get("hull_no")
    created = getattr(record, "finished_at", None) or record.created_at
    return {
        "analysisId": record.id,
        "parentAnalysisId": parent_id,
        "name": os.path.basename(info.get("liftingBdf") or info.get("bdf") or "") or None,
        "hullNo": hull_no,
        "createdAt": created.isoformat() if created else None,
        "modelSource": chosen["modelSource"],
        "warnings": warnings,
        "files": {
            # Studio 실적 패널이 쓰는 모양({name}) 그대로 — 실행별 사본은 '00_' 같은 순번 머리를 뗀다.
            "model": {"name": re.sub(r"^\d{2}_", "", os.path.basename(chosen["model"])) if chosen["modelSource"] == "archive-edited" else os.path.basename(chosen["model"])},
            "result": {"name": re.sub(r"^\d{2}_", "", os.path.basename(chosen["result"]))},
            "f06": {"name": re.sub(r"^\d{2}_", "", os.path.basename(chosen["f06"]))} if chosen["f06"] else None,
        },
        "model": model,
        "result": result,
        "stability": stability,
    }

@router.post("/analysis/unit-structural/request")
async def request_unit_structural(
        stability_path: str = Form(...),
        parent_analysis_id: int = Form(...),
        safety_factor: float = Form(1.2),
        allowable_mpa: float = Form(220.0),
        employee_id: str = Form(...),
        source: str = Form("Studio"),
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth)
):
    """
    Unit 구조 해석 요청 — 자세 안정성 PASS 후 wire 포함 BDF 빌드 + Nastran SOL 101 + F06 매핑.

    Studio (Workbench Electron main) 가 이미 백엔드 폴더에 저장된 stability JSON 의
    절대경로를 직접 전달한다. 보안: stability_path 는 parent BDF 와 같은 디렉터리,
    그리고 _USER_CONNECTION_DIR 하위에 있어야 한다.
    """
    _verify_employee_self(employee_id, current_user)
    if not math.isfinite(safety_factor) or safety_factor <= 0:
        raise HTTPException(status_code=400, detail="safety_factor: 하중계수는 0보다 큰 유한한 숫자여야 합니다.")
    if not math.isfinite(allowable_mpa) or allowable_mpa <= 0:
        raise HTTPException(status_code=400, detail="allowable_mpa: 허용응력은 0보다 큰 유한한 숫자여야 합니다.")

    parent = db.query(models.Analysis).filter(
        models.Analysis.id == parent_analysis_id
    ).first()
    if parent is None:
        raise HTTPException(status_code=404,
                            detail=f"Parent Analysis (id={parent_analysis_id}) not found")
    assert_current_user_can_access_owner(parent.employee_id, current_user, db)
    if parent.program_name not in LIFTING_PARENT_PROGRAMS:
        raise HTTPException(status_code=400,
                            detail=f"Parent program_name '{parent.program_name}' is not supported")
    if parent.status != "Success":
        raise HTTPException(status_code=400,
                            detail=f"Parent BDF 검증이 성공 상태가 아닙니다 (status={parent.status})")
    bdf_path = (parent.input_info or {}).get("bdf_model")
    if not bdf_path or not os.path.exists(bdf_path):
        raise HTTPException(status_code=400,
                            detail=f"Parent BDF 파일을 찾을 수 없습니다: {bdf_path}")
    assert_current_user_can_access_path(bdf_path, current_user, db, _USER_CONNECTION_DIR)

    stab_abs = _validate_unit_stability_path(stability_path, bdf_path)

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    job_id = submit_analysis_job(
        task_execute_unit_structural,
        parent_analysis_id, stab_abs,
        safety_factor, allowable_mpa,
        employee_id, timestamp, source,
        queue_message="Waiting in Queue...",
    )

    return {"job_id": job_id}


@router.post("/analysis/unit-structural/report")
def create_unit_structural_report(
        payload: dict = Body(...),
        db: Session = Depends(database.get_db),
        current_user: str = Depends(require_auth),
):
    """저장된 해석 결과 JSON 만으로 Unit 권상 보고서(xlsx 또는 PDF)를 생성한다.

    payload = {analysisId, kind, format, options}. kind 는 "result"(사내 표준 서식 2~3페이지, 기본)
    또는 "detail"(다장 기술보고서). 그림은 백엔드가 matplotlib 으로 직접 그린다(Studio 캡처 불필요).

    format="pdf" 면 만들어진 xlsx 를 서버 Excel 로 인쇄해 PDF 로 변환한다(`xlsx_to_pdf`).
    보고서가 이미 인쇄 배율·페이지 나누기를 확정해 두어 프레임 1개 = 1페이지로 그대로 나온다.
    """
    analysis_id = payload.get("analysisId")
    try:
        analysis_id = int(analysis_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="analysisId 가 필요합니다.")

    record = db.query(models.Analysis).filter(models.Analysis.id == analysis_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail=f"Unit 구조 해석 결과(id={analysis_id})를 찾을 수 없습니다.")
    assert_current_user_can_access_owner(record.employee_id, current_user, db)
    if record.program_name != "UnitStructuralAnalysis":
        raise HTTPException(status_code=400, detail=f"지원하지 않는 해석 종류입니다: {record.program_name}")
    if record.status != "Success":
        raise HTTPException(status_code=409, detail="성공한 Unit 구조 해석 결과에서만 보고서를 생성할 수 있습니다.")

    result_info = dict(record.result_info or {})
    # 보고서 표지·파일명의 제목("Module Unit" / "Side Passage")은 부모 레코드만 안다.
    # projectKind 기록 이전에 끝난 해석에도 보고서가 나오도록 여기서 한 번 더 채운다.
    if not result_info.get("projectKind"):
        parent_id = (record.input_info or {}).get("parent_analysis_id")
        if parent_id:
            parent_rec = db.query(models.Analysis).filter(models.Analysis.id == parent_id).first()
            if parent_rec is not None:
                result_info["projectKind"] = parent_rec.program_name
    for label, key in (("구조 해석 결과", "nastranResultJson"), ("자세안정성 결과", "stabilityJson")):
        candidate = result_info.get(key)
        if not candidate or not os.path.isfile(candidate):
            raise HTTPException(status_code=409, detail=f"{label} 파일을 찾을 수 없습니다: {candidate}")
        assert_current_user_can_access_path(candidate, current_user, db, _USER_CONNECTION_DIR)

    kind = str(payload.get("kind") or "result").strip().lower()
    if kind not in ("result", "detail"):
        raise HTTPException(status_code=400, detail=f"지원하지 않는 보고서 종류입니다: {kind}")

    # format 기본값은 xlsx — 구 버전 Studio/프론트는 이 키를 보내지 않는다.
    out_format = str(payload.get("format") or "xlsx").strip().lower()
    if out_format not in ("xlsx", "pdf"):
        raise HTTPException(status_code=400, detail=f"지원하지 않는 출력 형식입니다: {out_format}")

    options = payload.get("options") or {}
    for key in ("jigLimitTon", "yieldStrengthMpa"):
        if options.get(key) not in (None, ""):
            try:
                if float(options[key]) <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{key} 는 양수여야 합니다.")

    # 보고서 바닥글의 '문의' 줄 — 로그인 사용자의 이름/직급/부서를 DB 에서 채운다(입력 폼에 없는 정보다)
    user = db.query(models.User).filter(models.User.employee_id == current_user).first()
    generator = {"employeeId": current_user, "name": getattr(user, "name", ""),
                 "position": getattr(user, "position", ""), "department": getattr(user, "department", "")}

    try:
        builder = generate_result_report if kind == "result" else generate_unit_lifting_report
        file_name, report_bytes, warnings, summary = builder(
            result_info, options, generated_by=current_user, generator=generator,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Unit 권상 보고서 생성 실패: %s", exc)
        raise HTTPException(status_code=500, detail=f"보고서 생성 중 오류가 발생했습니다: {exc}")

    media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if out_format == "pdf":
        try:
            # 데이터 시트(Members/Displacements/Wires)는 인쇄 대상이 아니다 — Report 시트만.
            report_bytes = convert_xlsx_to_pdf(report_bytes, sheet_name="Report")
        except PdfConversionError as exc:
            logger.error("Unit 권상 보고서 PDF 변환 실패: %s", exc)
            raise HTTPException(status_code=503, detail=f"PDF 변환 실패: {exc}")
        file_name = re.sub(r"\.xlsx$", "", file_name, flags=re.IGNORECASE) + ".pdf"
        media_type = "application/pdf"

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(file_name)}",
        "X-Report-Filename": urllib.parse.quote(file_name),
        "X-Report-Format": out_format,
        "X-Report-Warnings": urllib.parse.quote(json.dumps(warnings, ensure_ascii=False)),
        "X-Report-Summary": urllib.parse.quote(json.dumps(summary, ensure_ascii=False)),
    }
    return StreamingResponse(
        io.BytesIO(report_bytes),
        media_type=media_type,
        headers=headers,
    )


# ==================== F06 Parser ====================

@router.post("/analysis/f06parser/request")
async def request_f06parser(
        f06_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    F06 Parser 작업을 요청받아 F06 파일을 저장하고 백그라운드 작업을 실행합니다.
    Displacement, SPC Force, CBAR/CBEAM/CROD Force/Stress를 추출합니다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "F06Parser")
    f06_path = await save_upload(f06_file, work_dir, error_prefix="파일 저장 오류")
    job_id = submit_analysis_job(
        task_execute_f06parser, f06_path, work_dir, employee_id, timestamp, source,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# ==================== 선급 Rule 기반 선체 가속도 Calculation ====================

@router.post("/analysis/hullacceleration/request")
async def request_hull_acceleration(
        pdf_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        constants: Optional[str] = Form(None),
        condition_overrides: Optional[str] = Form(None),
        current_user: str = Depends(require_auth)
):
    """
    선급 Rule 기반 선체 가속도 Calculation 요청.
    Trim & Stability Booklet 류 PDF 를 저장하고 백그라운드로 엔진을 실행하여
    'Summary of Loading Conditions' 표를 JSON/CSV/TXT 로 추출합니다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "HullAcceleration")
    pdf_path = await save_upload(pdf_file, work_dir, error_prefix="파일 저장 오류")
    constants_path = os.path.join(work_dir, "constants.json")
    overrides_path = os.path.join(work_dir, "condition_overrides.json")
    try:
        with open(constants_path, "w", encoding="utf-8") as f:
            json.dump(json.loads(constants) if constants else {}, f, ensure_ascii=False, indent=2)
        if condition_overrides:
            with open(overrides_path, "w", encoding="utf-8") as f:
                json.dump(json.loads(condition_overrides), f, ensure_ascii=False, indent=2)
        else:
            overrides_path = None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"constants JSON 형식이 올바르지 않습니다: {exc}") from exc
    job_id = submit_analysis_job(
        task_execute_hull_acceleration, pdf_path, work_dir, employee_id, timestamp, source, constants_path, overrides_path,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# 선체 가속도 샘플 PDF — 네트워크 공유 폴더의 평문 PDF 를 쓴다(2026-11-16).
# 로컬 디스크(SampleFile/TS)의 PDF 는 회사 DRM 에 감싸져, 서버의 DRM 복호화가 끊기면
# (2026-11-12 재부팅 뒤 145 실제 발생) 샘플이 열리지 않았다. UNC 는 DRM 이 감싸지 않는다.
# 바꾸려면 .env HULL_ACCEL_SAMPLE_PDF. UNC 에 접근할 수 없으면 예전 로컬 폴더로 돌아간다.
_HULL_ACCEL_SAMPLE_PDF_DEFAULT = (
    r"\\storage.hpc.hd.com\a476854\00_PROJECT\AA_300_CF44\[개인 자료]\권혁민 책임연구원"
    r"\UnLock\TS_PDF\3252_TS_7G7000010_FINAL TRIM_STABILITY BOOKLET.pdf"
)


def _hull_accel_sample_pdf() -> Optional[str]:
    """샘플 PDF 경로. 설정(UNC) → 로컬 SampleFile/TS 의 첫 PDF 순. 없으면 None."""
    configured = (os.getenv("HULL_ACCEL_SAMPLE_PDF") or "").strip() or _HULL_ACCEL_SAMPLE_PDF_DEFAULT
    if os.path.isfile(configured):
        return configured
    sample_dir = os.path.join(get_backend_dir(), "SampleFile", "TS")
    if os.path.isdir(sample_dir):
        for name in sorted(os.listdir(sample_dir)):
            path = os.path.join(sample_dir, name)
            if name.lower().endswith(".pdf") and os.path.isfile(path):
                return path
    return None


def _is_hull_accel_sample_pdf(value) -> bool:
    """재실행 입력이 샘플 PDF 자체인지(작업 폴더 밖이라도 그대로 다시 쓴다)."""
    if not isinstance(value, str) or not value:
        return False
    sample = _hull_accel_sample_pdf()
    return bool(sample) and os.path.normcase(os.path.abspath(value)) == os.path.normcase(os.path.abspath(sample))


@router.post("/analysis/hullacceleration/sample-request")
async def request_hull_acceleration_sample(
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        constants: Optional[str] = Form(None),
        condition_overrides: Optional[str] = Form(None),
        current_user: str = Depends(require_auth)
):
    """선급 Rule 기반 선체 가속도 — 내장 샘플 PDF 로 즉시 실행.

    업로드 없이 서버가 아는 샘플 PDF(`_hull_accel_sample_pdf`)로
    일반 업로드와 동일한 task_execute_hull_acceleration 파이프라인을 실행한다.
    (샘플 PDF 가 수십 MB 라 클라이언트 왕복 전송을 피해 서버에서 바로 처리한다.)
    ⚠ 작업 폴더로 복사하지 않고 원본 경로를 엔진에 넘긴다 — 백엔드가 userConnection 에
    `.pdf` 로 쓰면 DRM 이 다시 감싸(70 실측) 복호화가 안 되는 서버에서는 엔진이 못 연다.
    """
    _verify_employee_self(employee_id, current_user)

    sample_pdf = _hull_accel_sample_pdf()
    if not sample_pdf:
        raise HTTPException(
            status_code=404,
            detail="샘플 PDF 를 찾을 수 없습니다. 서버 설정 HULL_ACCEL_SAMPLE_PDF 또는 SampleFile/TS/ 를 확인하세요.",
        )

    work_dir, timestamp = make_work_dir(employee_id, "HullAcceleration")
    sample_name = os.path.basename(sample_pdf)
    pdf_path = sample_pdf

    constants_path = os.path.join(work_dir, "constants.json")
    overrides_path = os.path.join(work_dir, "condition_overrides.json")
    try:
        with open(constants_path, "w", encoding="utf-8") as f:
            json.dump(json.loads(constants) if constants else {}, f, ensure_ascii=False, indent=2)
        if condition_overrides:
            with open(overrides_path, "w", encoding="utf-8") as f:
                json.dump(json.loads(condition_overrides), f, ensure_ascii=False, indent=2)
        else:
            overrides_path = None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"constants JSON 형식이 올바르지 않습니다: {exc}") from exc

    job_id = submit_analysis_job(
        task_execute_hull_acceleration, pdf_path, work_dir, employee_id, timestamp, source, constants_path, overrides_path,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id, "sample_name": sample_name}


@router.get("/analysis/hullacceleration/sample-preview")
def preview_hull_acceleration_sample(current_user: str = Depends(require_auth)):
    """샘플 TS PDF 핵심 페이지 미리보기.

    업로드/실행 없이 샘플 Trim & Stability Booklet 의 대표 페이지
    (표지 + Principal dimensions + Summary of Loading Conditions)만
    PyMuPDF 로 렌더링해 base64 PNG 리스트로 반환한다. 43MB 원본을
    통째로 내려보내지 않으므로 가볍고, FileResponse 의 DRM Content-Length
    함정(stat 암호화 크기 ≠ 복호화 본문)도 없다.
    """
    import base64

    sample_pdf = _hull_accel_sample_pdf()
    if not sample_pdf:
        raise HTTPException(
            status_code=404,
            detail="샘플 PDF 를 찾을 수 없습니다. 서버 설정 HULL_ACCEL_SAMPLE_PDF 또는 SampleFile/TS/ 를 확인하세요.",
        )

    # mtime 기반 메모리 캐시 (반복 열람 시 재렌더 없이 즉시 응답)
    try:
        mtime = os.path.getmtime(sample_pdf)
    except OSError:
        mtime = 0
    cache_key = (sample_pdf, mtime)
    cached = _SAMPLE_PREVIEW_CACHE.get(cache_key)
    if cached:
        return cached

    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise HTTPException(status_code=500, detail="서버에 PyMuPDF가 설치되어 있지 않습니다.")

    import re

    # PDF 텍스트는 줄바꿈/이중공백이 불규칙하므로 반드시 " ".join(...split()) 로
    # 정규화한 뒤 키워드를 비교한다(extract_ship_particulars.py 와 동일 규약 — 정규화
    # 없이 lower() 만 하면 "PRINCIPAL\nDIMENSIONS" 등에서 매칭 실패).
    # ⚠️ 목차(TOC) 함정: 앞부분 목차에도 "Summary of Loading Conditions",
    #    "Principal Dimensions" 제목이 점선 리더(......290)와 함께 나온다. 점선 리더가
    #    있는 페이지는 본문 표가 아니라 목차이므로 제외해야 실제 표 페이지(예: p.290+)를 잡는다.
    SUMMARY_KW = "summary of loading condition"
    DOT_LEADER = re.compile(r"\.{4,}")
    SCAN_LIMIT = 350  # Summary 표가 booklet 중반(실측 p.290~)에 있어 넉넉히 스캔

    try:
        with fitz.open(sample_pdf) as doc:
            page_count = doc.page_count
            if page_count == 0:
                raise HTTPException(status_code=400, detail="빈 PDF입니다.")

            summary_pages: list[int] = []
            particulars_page: int | None = None
            lightship_page: int | None = None
            combined_page: int | None = None
            # 키워드 스캔 — 필요한 페이지를 다 찾으면 조기 종료(전체 806p 스캔 방지)
            for i in range(min(page_count, SCAN_LIMIT)):
                norm = " ".join(doc.load_page(i).get_text().lower().split())
                if not norm:
                    continue
                is_toc = bool(DOT_LEADER.search(norm)) or "table of contents" in norm
                # Summary: 목차에도 제목이 있으므로 점선 리더(TOC) 페이지는 제외하고 본문 표만 선택.
                if SUMMARY_KW in norm and not is_toc and len(summary_pages) < 2:
                    summary_pages.append(i)
                # 제원은 booklet 마다 한 쪽(3314 등: principal dimensions+lightship weight+deadweight)이거나
                #   두 쪽(3252: 치수 쪽 + Lightship/Deadweight 쪽)이다. 한 쪽을 먼저 쓰고, 없을 때만 두 쪽.
                #   목차는 제목만 나열하므로 본문 낱말(breadth, depth / deadweight)까지 요구해 걸러낸다.
                #   제원 표 자체에 점선 리더가 있어(예: "L.B.P. ...... 281.3") is_toc 로는 막지 않는다.
                if (
                    combined_page is None
                    and "principal dimension" in norm
                    and "lightship weight" in norm
                    and "deadweight" in norm
                ):
                    combined_page = i
                if (
                    particulars_page is None
                    and "principal dimension" in norm
                    and "breadth" in norm
                    and "depth" in norm
                    and "table of contents" not in norm
                ):
                    particulars_page = i
                if (
                    lightship_page is None
                    and "lightship weight" in norm
                    and "deadweight" in norm
                    and "table of contents" not in norm
                ):
                    lightship_page = i
                if len(summary_pages) >= 2 and (
                    combined_page is not None
                    or (particulars_page is not None and lightship_page is not None)
                ):
                    break

            # 표시 페이지 구성: 표지 + 제원(한 쪽 우선, 없으면 두 쪽) + Summary (중복 제거 후 페이지 순)
            targets: list[tuple[int, str]] = [(0, "표지")]
            if combined_page is not None:
                targets.append((combined_page, "Principal Dimensions / Lightship"))
            else:
                if particulars_page is not None:
                    targets.append((particulars_page, "Principal Dimensions"))
                if lightship_page is not None:
                    targets.append((lightship_page, "Lightship / Deadweight"))
            for idx, p in enumerate(summary_pages):
                suffix = f" ({idx + 1})" if len(summary_pages) > 1 else ""
                targets.append((p, "Summary of Loading Conditions" + suffix))

            seen: set[int] = set()
            pages_out = []
            for page_idx, label in sorted(targets, key=lambda t: t[0]):
                if page_idx in seen or page_idx >= page_count:
                    continue
                seen.add(page_idx)
                pix = doc.load_page(page_idx).get_pixmap(
                    matrix=fitz.Matrix(2.0, 2.0), alpha=False, colorspace=fitz.csRGB,
                )
                b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")
                pages_out.append({
                    "label": label,
                    "page_number": page_idx + 1,
                    "image": f"data:image/png;base64,{b64}",
                })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"미리보기 생성 실패: {e}")

    result = {
        "sample_name": os.path.basename(sample_pdf),
        "total_pages": page_count,
        "pages": pages_out,
    }
    _SAMPLE_PREVIEW_CACHE.clear()  # 샘플은 1개만 유지 — 오래된 mtime 항목 제거
    _SAMPLE_PREVIEW_CACHE[cache_key] = result
    return result


# ==================== Mooring Fitting Assessment ====================


def _find_mooring_fitting_sample_csvs() -> tuple[str, str]:
    """백엔드 기준 상대경로에서 Mooring Fitting 표준 샘플 CSV 두 개를 찾는다."""
    sample_dir = os.path.abspath(os.path.join(
        _BACKEND_DIR, "SampleFile", "MooringFitting",
    ))
    structure_src = os.path.join(sample_dir, "MooringFittingData.csv")
    load_src = os.path.join(sample_dir, "MooringFittingDataLoad.csv")
    missing = [
        os.path.basename(path)
        for path in (structure_src, load_src)
        if not os.path.isfile(path)
    ]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=(
                "샘플 CSV를 찾을 수 없습니다. 서버 "
                "SampleFile/MooringFitting/ 폴더에 다음 파일을 배치하세요: "
                + ", ".join(missing)
            ),
        )
    return structure_src, load_src


@router.get("/analysis/mooring-fitting/sample-status")
def get_mooring_fitting_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("mooring-fitting", employee_id, db)
    return {
        "remaining": quota["remaining"],
        "limit": SAMPLE_DAILY_LIMIT,
        "is_admin": quota["is_admin"],
    }


@router.post("/analysis/mooring-fitting/run-sample")
async def run_mooring_fitting_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """서버의 표준 Structure/Load CSV로 Mooring Fitting 파이프라인을 즉시 실행한다."""
    quota = _check_sample_quota("mooring-fitting", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    structure_src, load_src = _find_mooring_fitting_sample_csvs()
    work_dir, timestamp = make_work_dir(employee_id, "MooringFitting")
    structure_path = os.path.join(work_dir, "MooringFittingData.csv")
    load_path = os.path.join(work_dir, "MooringFittingDataLoad.csv")
    try:
        shutil.copyfile(structure_src, structure_path)
        shutil.copyfile(load_src, load_path)
    except OSError as exc:
        _cleanup_owned_workspace(work_dir, employee_id)
        raise HTTPException(status_code=500, detail=f"샘플 CSV 복사 실패: {exc}") from exc

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "MooringFitting", "MooringFitting.exe",
    ))
    job_id = submit_analysis_job(
        task_execute_mooring_fitting,
        structure_path, load_path, work_dir, exe_path,
        employee_id, timestamp, SAMPLE_SOURCE_TAG, 1.25,
        queue_message="샘플 CSV 해석 대기 중...",
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("mooring-fitting", employee_id)
    return {
        "job_id": job_id,
        "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


@router.post("/analysis/mooring-fitting/request")
async def request_mooring_fitting(
        structure_file: UploadFile = File(...),
        load_file: UploadFile | None = File(None),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        mf_safety_factor: str = Form("1.25"),
        load_scope: str = Form("all"),
        current_user: str = Depends(require_auth)
):
    """
    Mooring Fitting Assessment 해석 요청.
    Structure CSV 와 Load CSV 를 userConnection 작업 폴더에 표준 파일명
    (MooringFittingData.csv, MooringFittingDataLoad.csv) 으로 저장한 뒤
    MooringFitting.exe build-full <work_dir> --mf-sf=<sf> 를 백그라운드로 실행한다.

    mf_safety_factor: MF(Mooring Fitting) 하중 전용 안전계수(기본 1.25). Winch 하중에는 미적용.
    엔진이 P = SWL × 1000 × SF 로 곱한다. 비정상/≤0 값은 1.25로 폴백(엔진도 2중 검증).
    load_scope: 해석할 하중 범위 all / mf / winch (2026-11-12). mf 이면 Load CSV 가 없어도 된다 —
    엔진이 두 파일을 찾으므로 주석 한 줄짜리 빈 Load CSV 를 대신 둔다.
    """
    _verify_employee_self(employee_id, current_user)
    load_scope = (load_scope or "all").strip().lower()
    if load_scope not in LOAD_SCOPES:
        raise HTTPException(status_code=422, detail="load_scope 는 all, mf, winch 중 하나여야 합니다.")
    if load_file is None and load_scope != "mf":
        raise HTTPException(status_code=422, detail="Winch 하중이 들어 있는 Load CSV 가 필요합니다(MF 만 해석할 때만 생략 가능).")
    try:
        mf_sf = float(mf_safety_factor)
        if mf_sf <= 1e-9:
            mf_sf = 1.25
    except (TypeError, ValueError):
        mf_sf = 1.25
    work_dir, timestamp = make_work_dir(employee_id, "MooringFitting")
    structure_path = await save_upload(
        structure_file, work_dir,
        error_prefix="Structure CSV 저장 오류",
        dest_name="MooringFittingData.csv",
    )
    if load_file is not None:
        load_path = await save_upload(
            load_file, work_dir,
            error_prefix="Load CSV 저장 오류",
            dest_name="MooringFittingDataLoad.csv",
        )
    else:
        load_path = os.path.join(work_dir, "MooringFittingDataLoad.csv")
        with open(load_path, "w", encoding="utf-8") as fh:
            fh.write("//Load CSV 없음 - MF 하중만 해석" + chr(10))

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "MooringFitting", "MooringFitting.exe"
    ))

    job_id = submit_analysis_job(
        task_execute_mooring_fitting,
        structure_path, load_path, work_dir, exe_path,
        employee_id, timestamp, source, mf_sf, load_scope,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# 최종 element 끝점이 원본 부재 선분 위에 있다고 볼 허용 수직거리(mm).
# 파이프라인의 collinearDistTolMm(20) 보다 약간 넉넉히 — 분할/스냅 오차 흡수.
_ELEM_NAME_MATCH_TOL_MM = 25.0


def _build_mooring_element_names(out_dir: str, stage07_data: dict) -> dict:
    """최종 element → 원본 부재(CSV 행) + 재질.

    엔진의 출신 기록(MODEL_EVIDENCE.json)을 먼저 쓴다. 엔진이 분할 조각까지 추적한 값이라
    같은 위치에 겹친 부재도 제 행을 찾는다. 아래 기하 매칭은 좌표만 보므로 겹친 부재가
    서로 다른 행이어도 첫 행으로 몰린다 — 증거 파일이 없는 옛 결과에서만 쓴다.

    초기 FE 모델(STAGE_00.initial.json)의 각 element 는 source.id(=CSV B열 고유명),
    source.lineNumber(=CSV 행번호), source.kind, feCoords(끝점 선분)를 보유한다.
    최종 element(stage07)의 양 끝점이 어떤 원본 선분 위에(허용오차 이내) 놓이는지로
    부재명을 전파한다 → mesh refine / collinear overlap / intersection 으로 쪼개진
    조각까지 모두 원본 부재명을 회수(LINEAGE derivatives 만으로는 미추적되는 부분 포함).
    어느 원본 선분과도 떨어진 연결부(ExtendToBBoxIntersect 등)는 매칭에서 제외된다.

    반환: { "<EID>": {"name": str, "line": int|None, "kind": str|None,
                      "grade": str, "yieldMPa": float, "gradeKnown": bool} }
    """
    import json as _json

    out = _element_names_from_evidence(out_dir)
    if out is None:
        out = _element_names_from_geometry(out_dir, stage07_data)

    # 재질은 CSV 행 대응과 별개로 전 부재에 있다(엔진이 만든 부재는 등급 미확인).
    material_path = os.path.join(out_dir, "MEMBER_MATERIAL.json")
    if os.path.isfile(material_path):
        try:
            with open(material_path, "r", encoding="utf-8") as fh:
                members = _json.load(fh).get("elements") or {}
            for eid, m in members.items():
                out.setdefault(eid, {}).update({
                    "grade": m.get("grade"),
                    "yieldMPa": m.get("yieldMPa"),
                    "gradeKnown": m.get("known"),
                    # 부착판(갑판) 등급 — Studio '부재 추가' 가 참조 부재의 두 등급을 기본값으로 쓴다(2026-11-12).
                    "plateGrade": m.get("plateGrade") or m.get("grade"),
                })
        except Exception as exc:
            logger.warning("[mooring viewer-zip] MEMBER_MATERIAL.json 파싱 실패: %s", exc)
    return out


def _element_names_from_evidence(out_dir: str) -> dict | None:
    """MODEL_EVIDENCE.json 의 출신 기록으로 부재명을 만든다. 파일이 없거나 깨졌으면 None."""
    import json as _json

    path = os.path.join(out_dir, "MODEL_EVIDENCE.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            elements = _json.load(fh).get("elements") or []
    except Exception as exc:
        logger.warning("[mooring viewer-zip] MODEL_EVIDENCE.json 파싱 실패: %s", exc)
        return None

    out = {}
    for el in elements:
        origin = el.get("origin") or {}
        if origin.get("kind") != "derived" or not origin.get("rawId"):
            continue   # 엔진이 만든 부재는 대응 행이 없다 — 억지로 붙이지 않는다
        entry = {"name": str(origin["rawId"])}
        if origin.get("csvLine"):
            entry["line"] = origin["csvLine"]
        if origin.get("rawKind"):
            entry["kind"] = origin["rawKind"]
        out[str(el.get("elementId"))] = entry
    return out


def _element_names_from_geometry(out_dir: str, stage07_data: dict) -> dict:
    """옛 결과용 — 최종 element 양 끝점이 놓인 원본 선분으로 부재명을 찾는다."""
    import json as _json

    init_path = os.path.join(out_dir, "STAGE_00.initial.json")
    if not os.path.isfile(init_path):
        return {}
    try:
        with open(init_path, "r", encoding="utf-8") as fh:
            init = _json.load(fh)
    except Exception as exc:
        logger.warning("[mooring viewer-zip] initial.json 파싱 실패: %s", exc)
        return {}

    # 원본 named 선분 수집: (name, kind, line, ax, ay, az, bx, by, bz)
    segs = []
    for el in (init.get("elements") or []):
        src = el.get("source") or {}
        name = src.get("id") or (el.get("extraData") or {}).get("ID")
        if not name:
            continue
        fc = el.get("feCoords") or {}
        a, b = fc.get("a"), fc.get("b")
        if not (a and b):
            oc = src.get("originalCoords") or {}
            a, b = oc.get("a"), oc.get("b")
        if not (a and b) or len(a) < 3 or len(b) < 3:
            continue
        try:
            segs.append((str(name), src.get("kind"), src.get("lineNumber"),
                         float(a[0]), float(a[1]), float(a[2]),
                         float(b[0]), float(b[1]), float(b[2])))
        except (TypeError, ValueError):
            continue
    if not segs:
        return {}

    npos = {n.get("id"): n for n in (stage07_data.get("nodes") or [])}
    tol2 = _ELEM_NAME_MATCH_TOL_MM * _ELEM_NAME_MATCH_TOL_MM

    def _pt_seg_d2(px, py, pz, ax, ay, az, bx, by, bz):
        """점(p)–선분(a,b) 최단거리². 투영 매개변수 t 는 [0,1] 로 클램프(끝 넘어가면 거리↑)."""
        dx, dy, dz = bx - ax, by - ay, bz - az
        lsq = dx * dx + dy * dy + dz * dz
        if lsq <= 1e-9:
            ex, ey, ez = px - ax, py - ay, pz - az
            return ex * ex + ey * ey + ez * ez
        t = ((px - ax) * dx + (py - ay) * dy + (pz - az) * dz) / lsq
        t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        cx, cy, cz = ax + t * dx, ay + t * dy, az + t * dz
        ex, ey, ez = px - cx, py - cy, pz - cz
        return ex * ex + ey * ey + ez * ez

    out = {}
    for el in (stage07_data.get("elements") or []):
        sn, en = el.get("startNode"), el.get("endNode")
        if sn is None or en is None:
            continue   # 빔(라인) element 만 — 쉘/기타 제외
        na, nb = npos.get(sn), npos.get(en)
        if not na or not nb:
            continue
        ax, ay, az = na.get("x"), na.get("y"), na.get("z")
        bx, by, bz = nb.get("x"), nb.get("y"), nb.get("z")
        if None in (ax, ay, az, bx, by, bz):
            continue
        best = None
        best_d = tol2
        for s in segs:
            da = _pt_seg_d2(ax, ay, az, *s[3:])
            if da > best_d:
                continue
            db = _pt_seg_d2(bx, by, bz, *s[3:])
            d = da if da > db else db   # 두 끝점 모두 선분 위 → 더 먼 쪽 기준
            if d <= best_d:
                best_d = d
                best = s
        if best is None:
            continue
        entry = {"name": best[0]}
        if best[2] is not None:
            entry["line"] = best[2]
        if best[1]:
            entry["kind"] = best[1]
        out[str(el.get("id"))] = entry
    return out


@router.get("/analysis/mooring-fitting/viewer-zip")
def get_mooring_fitting_viewer_zip(
    output_dir: str = Query(..., description="MooringFitting out/ 폴더 절대경로 (userConnection 하위)"),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """out/ 폴더의 Stage_00/07 BDF 를 nastran_bridge 로 변환 후 zip 반환.

    StreamingResponse + BytesIO 조합은 h11 LocalProtocolError 를 유발하므로
    bytes 를 일괄 빌드한 뒤 Response 로 반환한다 (modelflow/result-zip 과 동일 패턴).
    """
    if not _NB_AVAILABLE:
        raise HTTPException(status_code=500, detail="nastran_bridge 모듈 없음")

    try:
        abs_dir = _validate_userconnection_path(output_dir)
        assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")

    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail=f"output_dir 없음: {abs_dir}")

    bdf_map = {
        "stage00.json": "STAGE_00_BuildRaw.bdf",
        "stage07.json": "STAGE_07_FinalValidation.bdf",
    }
    # Studio 의 readJsonFolderRecursive 는 .json 만 읽으므로
    # MF/Winch 하중 리포트 CSV 를 백엔드에서 JSON 으로 변환해 zip 에 동봉한다.
    loads_csv_map = {
        "loads_mf.json":    "Report_LoadCalculation_MF.csv",
        "loads_winch.json": "Report_LoadCalculation_Winch.csv",
    }

    import csv as _csv
    import json as _json

    def _read_csv_rows(path: str) -> list[dict]:
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                return list(_csv.DictReader(fh))
        except Exception as exc:
            logger.warning("[mooring viewer-zip] CSV 읽기 실패: %s — %s", path, exc)
            return []

    buf = io.BytesIO()
    stage07_data = None   # 변환된 최종 모델(노드 좌표+element) — element_names 기하 매칭용
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for json_name, bdf_name in bdf_map.items():
            bdf_path = os.path.join(abs_dir, bdf_name)
            if not os.path.isfile(bdf_path):
                logger.warning("[mooring viewer-zip] BDF 없음, 스킵: %s", bdf_path)
                continue
            try:
                from pathlib import Path as _Path
                data = _nb.convert_bdf(_Path(bdf_path))
                zf.writestr(json_name, _json.dumps(data, ensure_ascii=False))
                if json_name == "stage07.json":
                    stage07_data = data
                logger.info("[mooring viewer-zip] 변환 완료: %s → %s", bdf_name, json_name)
            except Exception as e:
                logger.exception("[mooring viewer-zip] BDF 변환 실패: %s", bdf_path)
                raise HTTPException(status_code=500, detail=f"BDF 변환 실패 ({bdf_name}): {e}")

        # Loads CSV → JSON 동봉 (없으면 스킵)
        for out_name, csv_name in loads_csv_map.items():
            csv_path = os.path.join(abs_dir, csv_name)
            if not os.path.isfile(csv_path):
                logger.info("[mooring viewer-zip] CSV 없음, 스킵: %s", csv_path)
                continue
            rows = clean_load_rows(_read_csv_rows(csv_path))
            payload = {"source": csv_name, "rows": rows}
            # MF 하중에만 안전계수 노출: 리포트 SF 컬럼의 첫 유효 데이터행 값을 top-level 로 끌어올린다.
            # (Studio MF Loads 배지가 payload.safetyFactor 를 우선 읽고, 없으면 rows[].SF 로 폴백).
            if out_name == "loads_mf.json":
                sf_val = None
                for _r in rows:
                    _raw = (_r.get("SF") or "").strip()
                    if _raw:
                        try:
                            sf_val = float(_raw)
                            break
                        except ValueError:
                            continue
                payload["safetyFactor"] = sf_val if sf_val is not None else 1.0
            zf.writestr(out_name, _json.dumps(payload, ensure_ascii=False))
            logger.info("[mooring viewer-zip] CSV 동봉: %s (%d rows)", out_name, len(rows))

        # diagnosis.json — 백엔드가 판정한 원인 진단. Studio 가 부재 클릭 시 원인 문장을 보여준다.
        # 해석 전이면 elementFindings 가 비어 있고 케이스 진단만 들어 있다. 없으면 조용히 스킵.
        _diag_path = os.path.join(abs_dir, "DIAGNOSIS.json")
        if os.path.isfile(_diag_path):
            try:
                with open(_diag_path, "r", encoding="utf-8") as fh:
                    zf.writestr("diagnosis.json", fh.read())
                logger.info("[mooring viewer-zip] 진단 동봉: DIAGNOSIS.json")
            except Exception as exc:
                logger.warning("[mooring viewer-zip] 진단 읽기 실패: %s", exc)

        # report_plan.json — LC별 상위 N 부재. Studio 가 어느 부재에 라벨을 달고
        # 무엇을 캡쳐할지 정하는 근거다. report-plan 을 먼저 돌린 케이스에만 있다.
        _plan_path = os.path.join(abs_dir, "REPORT_PLAN.json")
        if os.path.isfile(_plan_path):
            try:
                with open(_plan_path, "r", encoding="utf-8") as fh:
                    zf.writestr("report_plan.json", fh.read())
                logger.info("[mooring viewer-zip] 보고서 계획 동봉: REPORT_PLAN.json")
            except Exception as exc:
                logger.warning("[mooring viewer-zip] 보고서 계획 읽기 실패: %s", exc)

        # element_names.json — 최종 EID → 원본 부재(CSV B열 고유명 + CSV 행번호).
        # STAGE_00.initial.json 의 named 선분에 기하 매칭. 뷰어에서 부재 선택 시 CSV 대조용.
        # 파일 없거나 실패하면 조용히 스킵(뷰어가 폴백 처리).
        try:
            if stage07_data is not None:
                names = _build_mooring_element_names(abs_dir, stage07_data)
                if names:
                    zf.writestr(
                        "element_names.json",
                        _json.dumps(
                            {"source": "STAGE_00.initial.json", "names": names},
                            ensure_ascii=False,
                        ),
                    )
                    logger.info("[mooring viewer-zip] element_names 동봉: %d개", len(names))
        except Exception as exc:
            logger.warning("[mooring viewer-zip] element_names 생성 실패(스킵): %s", exc)

        # csv_rows.json — Studio 행 편집 칸과 '바뀐 행 CSV' 의 원문.
        # 행 편집은 출신 기록이 있어야 하므로 옛 결과에는 넣지 않는다(편집 구역이 안 뜬다).
        try:
            if stage07_data is not None and os.path.isfile(os.path.join(abs_dir, EVIDENCE_FILE)):
                case_dir = os.path.dirname(os.path.normpath(abs_dir))
                rows = read_csv_rows(case_dir)
                annotate_row_sections(rows, abs_dir, stage07_data)
                # lines = 원문 전체(머리글·MF 줄 포함) — '구조 CSV' 표가 엑셀과 같은 행 번호로 보인다.
                # corrosion = 엔진이 단면 두께에서 뺀 부식 마진 — Studio 가 표시하고 rowDims 에 같은 값을 쓴다.
                zf.writestr("csv_rows.json", _json.dumps(
                    {"rows": rows, "lines": read_csv_lines(case_dir),
                     "corrosion": corrosion_info(abs_dir)}, ensure_ascii=False))
        except OSError as exc:
            logger.warning("[mooring viewer-zip] 구조 CSV 읽기 실패(스킵): %s", exc)

    body = buf.getvalue()
    if not body:
        raise HTTPException(status_code=500, detail="zip 이 비어 있음 — BDF 파일을 확인하세요")

    fname = f"mooring-studio-{os.path.basename(os.path.dirname(abs_dir))}.zip"
    return Response(
        content=body,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/analysis/mooring-fitting/apply-edit")
async def apply_mooring_fitting_edit(
    request: Request,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """intents 를 원본 STAGE_07 BDF 에 적용해 편집 반영 solvable BDF 를 저장한다.

    Body JSON: { folderPath: str, intents: list }
      folderPath = userConnection 하위 MooringFitting out/ 폴더 (원본 STAGE_07 BDF 보유).
    동작(solve 와 동일한 BDF 빌드, Nastran 실행만 생략):
      STAGE_07_FinalValidation.bdf → convert_bdf → apply_edit_json(intents)
      → _build_solvable_edited_bdf → mooring_fitting_edited.bdf 저장.
      stage07.json(디스크 미존재) 의존을 제거하여 mooring out 폴더에서 항상 동작.
    반환: { ok, bdfPath, summary }  → 호출측이 /api/download 로 회수.
    """
    if not _NB_AVAILABLE:
        raise HTTPException(status_code=500, detail="nastran_bridge 모듈 없음")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON body 파싱 실패")

    folder_path = body.get("folderPath")
    intents = body.get("intents")
    if not folder_path or not isinstance(intents, list):
        raise HTTPException(status_code=400, detail="folderPath 와 intents 는 필수")

    try:
        abs_folder = _validate_userconnection_path(folder_path)
        assert_current_user_can_access_path(abs_folder, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")

    bdf_path = os.path.join(abs_folder, "STAGE_07_FinalValidation.bdf")
    if not os.path.isfile(bdf_path):
        raise HTTPException(status_code=404, detail=f"원본 BDF 없음: {bdf_path}")

    from pathlib import Path as _Path

    try:
        base_data = _nb.convert_bdf(_Path(bdf_path))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 변환 실패: {e}")

    try:
        edited, summary, _grades = _apply_mooring_edits(base_data, intents, abs_folder)
    except (SystemExit, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"편집 적용 실패: {e}")
    except Exception as e:
        logger.exception("[mooring apply-edit] 편집 적용 실패")
        raise HTTPException(status_code=500, detail=f"편집 적용 실패: {e}")

    try:
        original_text = _Path(bdf_path).read_text(encoding="utf-8", errors="replace")
        bdf_text = _build_solvable_edited_bdf(original_text, edited)
    except EditRemovesLoadError as e:   # 편집이 하중 노드를 없앤 경우 — 사용자가 고칠 수 있는 문제(2026-12-09)
        logger.warning("[mooring apply-edit] 하중 노드 제거로 멈춤: %s", e)
        raise HTTPException(status_code=400, detail=f"BDF 생성 실패: {e}")
    except Exception as e:
        logger.exception("[mooring apply-edit] solvable BDF 생성 실패")
        raise HTTPException(status_code=500, detail=f"BDF 생성 실패: {e}")

    output_bdf = os.path.join(abs_folder, "mooring_fitting_edited.bdf")
    try:
        _Path(output_bdf).write_text(bdf_text, encoding="utf-8")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 저장 실패: {e}")

    logger.info("[mooring apply-edit] 완료: %s (applied=%d)", output_bdf, summary.get("applied", 0))
    return {"ok": True, "bdfPath": output_bdf, "summary": summary}


# ── Side Passage Studio: Check Plate → 원본 양식 보존 최종 BDF ──────────────
# 스튜디오의 손실 JS 라이터(bdfExport.js: free-field CBAR/PBAR, CONM2/하중/deck 누락) 대신
# 원본 업로드 BDF 를 convert_bdf → convert_json_to_bdf 로 재생성해 양식을 보존한다(라이터 일원화).
# check plate 는 좌표 기반 스펙(cornerCoords)이라 원본 BDF 의 노드 id 체계와 무관하게 반영된다.
_SP_DERIVED_BDF_SUFFIXES = (
    "_lifting.bdf", "_checkplate.bdf", "_edited.bdf", "_edit.bdf", "_solve.bdf",
)


def _find_original_sidepassage_bdf(abs_folder: str, bdf_name: str | None) -> str | None:
    """SidePassage 폴더에서 '원본' 업로드 BDF 경로를 고른다.

    bdf_name(파일명) 이 주어지고 실제 존재하면 그걸 신뢰한다. 없으면 폴더의 .bdf 중
    파생본(_lifting/_checkplate/_edited…)을 제외한 것을 우선 후보로 삼고 사전순 첫 항목을 쓴다.
    """
    if isinstance(bdf_name, str) and bdf_name.strip():
        cand = os.path.join(abs_folder, os.path.basename(bdf_name.strip()))
        if os.path.isfile(cand):
            return cand
    try:
        bdfs = [f for f in os.listdir(abs_folder) if f.lower().endswith(".bdf")]
    except OSError:
        return None
    originals = [f for f in bdfs
                 if not any(f.lower().endswith(s) for s in _SP_DERIVED_BDF_SUFFIXES)]
    pick = sorted(originals or bdfs)
    return os.path.join(abs_folder, pick[0]) if pick else None


@router.post("/analysis/sidepassage/checkplate-export")
async def export_sidepassage_checkplate(
    request: Request,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """Side Passage Studio Check Plate → 원본 BDF 양식을 보존한 최종 BDF 생성.

    Body JSON: { folderPath: str, checkPlates: list, bdfName?: str }
      folderPath = userConnection 하위 SidePassage 폴더(원본 업로드 BDF 보유).
      checkPlates = 스튜디오가 만든 check plate 스펙 목록(cornerCoords/gridLines/thickness…).
      bdfName(선택) = 원본 BDF 파일명. 없으면 파생본 제외 후 추정.
    동작: 원본 BDF → convert_bdf(deck/CONM2/PBEAML 보존) → data["checkPlates"]=specs →
          convert_json_to_bdf(8칸 고정필드 재생성 + CQUAD4/PSHELL/RBE2 추가).
    반환: { ok, bdfPath, stats }  → 호출측이 /api/download 로 회수.
    """
    if not _NB_AVAILABLE:
        raise HTTPException(status_code=500, detail="nastran_bridge 모듈 없음")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON body 파싱 실패")

    folder_path = body.get("folderPath")
    check_plates = body.get("checkPlates")
    bdf_name = body.get("bdfName")
    edit_intents = body.get("editIntents")  # Studio 편집 의도(RBE2 추가/삭제 등) — 선택
    if not folder_path or not isinstance(check_plates, list):
        raise HTTPException(status_code=400, detail="folderPath 와 checkPlates 는 필수")

    try:
        abs_folder = _validate_userconnection_path(folder_path)
        assert_current_user_can_access_path(abs_folder, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")
    if not os.path.isdir(abs_folder):
        raise HTTPException(status_code=404, detail=f"폴더 없음: {abs_folder}")

    bdf_path = _find_original_sidepassage_bdf(abs_folder, bdf_name)
    if not bdf_path or not os.path.isfile(bdf_path):
        raise HTTPException(status_code=404, detail="원본 BDF 를 찾을 수 없습니다.")

    from pathlib import Path as _Path
    try:
        data = _nb.convert_bdf(_Path(bdf_path))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 변환 실패: {e}")

    # Studio 편집 의도(RBE2 추가/삭제·그룹 삭제 등)를 check plate 보다 먼저 반영한다.
    # ModelBuilder/Mooring 의 apply-edit-intent 와 동일한 apply_edit_json 을 사용 →
    # 사용자가 Studio 에서 만든 RBE 가 data["rigids"] 에 들어가 최종 BDF 에 RBE2 로 출력된다.
    # (편집 의도가 없으면 빈 intents 로 no-op. apply_edit_json 은 오류 시 SystemExit 을 던지므로 변환.)
    if isinstance(edit_intents, dict) and _nb.is_edit_json(edit_intents):
        try:
            data, _edit_summary = _nb.apply_edit_json(data, edit_intents)
        except SystemExit as e:
            raise HTTPException(status_code=400, detail=f"편집 적용 실패: {e}")
        except Exception as e:
            logger.exception("[sidepassage checkplate] 편집 적용 실패")
            raise HTTPException(status_code=500, detail=f"편집 적용 실패: {e}")

    # 절점 공유 RBE 정규화 — 서로 다른 RBE2 가 한 Node 에서 만나면 안 된다(사용자 규칙).
    # 편집으로 추가된 충돌은 add_rigid_from_params 가 막지만, 입력 BDF 에 이미 들어있던
    # 공유(이전 저장본 재사용 등)까지 강제 해소한다. check plate RBE2 추가 '전' 에 수행해 셸 스티치는 보존.
    try:
        merged_rbe = _nb.normalize_rigid_node_sharing(data)
        if merged_rbe:
            logger.info("[sidepassage checkplate] 절점 공유 RBE %d개 병합(절점 공유 강제 해소)", merged_rbe)
    except Exception:
        logger.exception("[sidepassage checkplate] RBE 절점공유 정규화 실패(무시)")

    # check plate 스펙 부착 → convert_json_to_bdf 내부 materialize_check_plates 가 셸/빔분할/RBE2 반영.
    specs = [s for s in check_plates if isinstance(s, dict)]
    data["checkPlates"] = specs
    try:
        bdf_text = _nb.convert_json_to_bdf(data)
    except Exception as e:
        logger.exception("[sidepassage checkplate] BDF 생성 실패")
        raise HTTPException(status_code=500, detail=f"BDF 생성 실패: {e}")

    base = os.path.splitext(os.path.basename(bdf_path))[0]
    out_path = os.path.join(abs_folder, f"{base}_checkplate.bdf")
    try:
        _Path(out_path).write_text(bdf_text, encoding="utf-8")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 저장 실패: {e}")

    def _count(card: str) -> int:
        return sum(1 for ln in bdf_text.splitlines()
                   if ln[:8].strip().upper().rstrip("*") == card)
    stats = {
        "quadCount": _count("CQUAD4"),
        "triCount": _count("CTRIA3"),
        "beamCount": _count("CBEAM") + _count("CBAR"),
        "rbe2Count": _count("RBE2"),
        "checkPlates": len(specs),
    }
    logger.info("[sidepassage checkplate] 완료: %s (quad=%d, rbe2=%d)",
                out_path, stats["quadCount"], stats["rbe2Count"])
    return {"ok": True, "bdfPath": out_path, "stats": stats}


@router.post("/analysis/module-unit/export-bdf")
async def export_module_unit_bdf(
    request: Request,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """Module Unit Studio "Save" → 편집 반영 최종 모델 JSON → convert_json_to_bdf → BDF 파일.

    Body JSON: { jsonPath: str }
      jsonPath = userConnection 하위 편집 모델(_edited.json) 절대경로
                 (= module-stability/upload 가 돌려준 remotePath).
    동작: json.load(jsonPath) → _nb.convert_json_to_bdf(data) → "<base>.bdf" 작성.
    반환: { ok, bdfPath, stats }  → 호출측이 /api/download 로 회수.
    """
    if not _NB_AVAILABLE:
        raise HTTPException(status_code=500, detail="nastran_bridge 모듈 없음")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON body 파싱 실패")

    json_path = body.get("jsonPath")
    if not json_path or not isinstance(json_path, str):
        raise HTTPException(status_code=400, detail="jsonPath 는 필수")

    try:
        abs_path = _validate_userconnection_path(json_path)
        assert_current_user_can_access_path(abs_path, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")
    if not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail=f"편집 모델 JSON 없음: {abs_path}")

    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"JSON 로드 실패: {e}")

    try:
        bdf_text = _nb.convert_json_to_bdf(data)
    except Exception as e:
        logger.exception("[module-unit export-bdf] BDF 생성 실패")
        raise HTTPException(status_code=500, detail=f"BDF 생성 실패: {e}")

    from pathlib import Path as _Path
    base = os.path.splitext(os.path.basename(abs_path))[0]
    out_path = os.path.join(os.path.dirname(abs_path), f"{base}.bdf")
    try:
        _Path(out_path).write_text(bdf_text, encoding="utf-8")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 저장 실패: {e}")

    def _count(card: str) -> int:
        return sum(1 for ln in bdf_text.splitlines()
                   if ln[:8].strip().upper().rstrip("*") == card)
    stats = {
        "gridCount": _count("GRID"),
        "beamCount": _count("CBEAM") + _count("CBAR"),
        "rbe2Count": _count("RBE2"),
        "conm2Count": _count("CONM2"),
    }
    logger.info("[module-unit export-bdf] 완료: %s (grid=%d, beam=%d, rbe2=%d)",
                out_path, stats["gridCount"], stats["beamCount"], stats["rbe2Count"])
    return {"ok": True, "bdfPath": out_path, "stats": stats}


# ── Mooring 구조해석: 편집 반영 solvable BDF 생성 ──────────────────────────
# 편집 출력(convert_json_to_bdf)은 하중·구속·SUBCASE 가 없어 solve 불가하므로,
# 원본 solvable BDF 의 case control/하중/구속은 그대로 두고 element/RBE2 만 편집 반영한다.

# 8-컬럼 fixed small-field 기준 카드 분류용 집합
_SOLVE_ELEMENT_CARDS = {"CBEAM", "CBAR", "CROD", "CONROD", "CBUSH", "CTUBE", "CBEND",
                        "CQUAD4", "CTRIA3", "CHEXA", "CPENTA", "CTETRA"}
_SOLVE_RIGID_CARDS = {"RBE2", "RBE3", "RBAR", "RROD", "RTRPLT", "RSPLINE"}
# 단일 노드(필드 index 2)를 참조하는 하중/구속 카드 — 삭제 노드를 참조하면 제거
_SOLVE_SINGLE_NODE_CARDS = {"FORCE", "FORCE1", "FORCE2", "MOMENT", "MOMENT1", "MOMENT2", "SPC", "SPCD"}
# PID 가 필드 index 2(cols 16:24)에 오는 beam 계열 카드 — changeElementProperty/보강 PID 패치 대상.
# CONROD(재료 직접참조)·shell(CQUAD4/CTRIA3 의 field2 는 PID 가 아님 또는 노드)은 제외해 오패치 방지.
_PID_AT_FIELD2 = {"CBEAM", "CBAR", "CROD", "CTUBE", "CBEND", "CBUSH"}


class EditRemovesLoadError(ValueError):
    """편집이 하중 노드를 없애 하중이 해석에서 빠지게 되는 경우 — 사용자가 고칠 문제라 400(2026-12-09).
    그 밖의 ValueError 는 코드 결함 신호라 500 + traceback 으로 남긴다(커밋 전 리뷰)."""


def _build_solvable_edited_bdf(original_bdf_text: str, edited: dict) -> str:
    """원본 solvable BDF 에 편집(edited model)을 텍스트 수준으로 반영해 solvable deck 을 만든다.

    solve 가능성 보장 원칙:
      - executive/case control(SOL 101, CEND, SUBCASE, SPC=, LOAD=) 은 원본 그대로 유지.
      - GRID/element 카드는 편집 후 생존(surviving) id 만 유지 → deleteGroup 반영.
      - 하중(FORCE/MOMENT)·구속(SPC) 단일노드 카드는 생존 노드 참조분만 유지 → dangling 방지.
      - rigid 카드(RBE2 등)는 전부 제거 후 edited.rigids 로부터 재생성 → add/delete/editDependents 반영.
      - 그 외(PBEAML/MAT1/PARAM 등)는 원본 그대로 유지.
    """
    as_int = _nb.as_int
    surv_nodes = {as_int(n.get("id")) for n in (edited.get("nodes") or []) if as_int(n.get("id")) is not None}
    surv_elems = {as_int(e.get("id")) for e in (edited.get("elements") or []) if as_int(e.get("id")) is not None}
    # 노드 연결(RBE)로 종속노드가 된 노드 — 기존 SPC 제거 대상(m-set+SPC 충돌 FATAL 2101 방지)
    cleared_spc = {as_int(n) for n in (edited.get("clearedSpcNodes") or []) if as_int(n) is not None}

    lines = original_bdf_text.splitlines()
    begin_idx = None
    for i, line in enumerate(lines):
        if line.strip().upper().startswith("BEGIN BULK"):
            begin_idx = i
            break
    if begin_idx is None:
        raise ValueError("원본 BDF 에 BEGIN BULK 가 없습니다 — solvable deck 아님")
    end_idx = len(lines)
    for i in range(begin_idx + 1, len(lines)):
        if lines[i].strip().upper().startswith("ENDDATA"):
            end_idx = i
            break

    header = lines[:begin_idx + 1]          # SOL/CEND/case control + 'BEGIN BULK'
    bulk = lines[begin_idx + 1:end_idx]

    def field(line: str, n: int) -> str:
        return line[n * 8:(n + 1) * 8].strip()

    def is_continuation(line: str) -> bool:
        head = line[0:8].strip()
        return head == "" or head.startswith("+") or head.startswith("*")

    out: list[str] = []
    orig_elem_blocks: dict[int, list[str]] = {}   # 원본 element 블록(EID→블록) — 보강 복제 시 그대로 복사
    orig_node_ids: set[int] = set()               # 원본 GRID id — 편집으로 추가된 신규 노드(중심노드) 판별용
    orig_prop_ids: set[int] = set()               # 원본 PBEAML id — 행 편집으로 생긴 새 단면 판별용
    # 편집 모델의 element(EID→dict) — 생존 element 의 PID 변경(changeElementProperty)을 deck 에 패치하기 위함.
    edited_elems_by_id = {
        as_int(e.get("id")): e
        for e in (edited.get("elements") or [])
        if as_int(e.get("id")) is not None
    }

    def _patch_pid(head: str, new_pid: int) -> str:
        """8-col 고정필드 head 라인의 PID 필드(index 2, cols 16:24)를 new_pid 로 교체."""
        return head[:16] + str(new_pid).ljust(8)[:8] + head[24:]

    def _patch_field(head: str, index: int, text: str) -> str:
        """8-col 고정필드 head 라인의 index 번째 칸(cols 8*index : 8*index+8)을 오른쪽 정렬 text 로 교체."""
        head = head.ljust(8 * (index + 1))
        return head[:8 * index] + text[-8:].rjust(8) + head[8 * index + 8:]

    def _patch_beam(head: str, elem: dict, *, orientation: bool = False) -> str:
        """beam 카드 head 의 PID·GA·GB(와 방향 벡터)를 편집 모델 값으로 맞춘다(부재 나누기·새 부재, 2026-11-12)."""
        for index, key in ((2, "propertyId"), (3, "startNode"), (4, "endNode")):
            value = as_int(elem.get(key))
            current = as_int(field(head, index))
            # 칸을 못 읽으면(쉼표·큰 필드 형식) 고치지 않는다 — 8칸 덮어쓰기로 카드를 깨뜨리지 않게(커밋 전 리뷰).
            if value is not None and current is not None and current != value:
                head = _patch_field(head, index, str(value))
        vec = elem.get("orientation")
        if orientation and isinstance(vec, (list, tuple)) and len(vec) == 3:
            for k, v in enumerate(vec):
                head = _patch_field(head, 5 + k, _nb.fixed_real(_nb.as_float(v, 0.0)))
        return head

    i = 0
    while i < len(bulk):
        line = bulk[i]
        if not line.strip():
            i += 1
            continue
        if is_continuation(line):
            i += 1
            continue
        name = line[0:8].strip().upper().rstrip("*")
        block = [line]
        j = i + 1
        while j < len(bulk) and is_continuation(bulk[j]):
            block.append(bulk[j])
            j += 1
        i = j

        if name in _SOLVE_RIGID_CARDS:
            continue                         # 재생성
        if name in _SOLVE_ELEMENT_CARDS:
            eid = as_int(field(line, 1))
            if eid is not None:
                orig_elem_blocks[eid] = block
            if eid in surv_elems:
                # 생존 element 의 단면(PID) 변경분과 부재 나누기로 바뀐 끝 노드(GA·GB)를 deck 에 반영.
                ej = edited_elems_by_id.get(eid)
                if name in _PID_AT_FIELD2 and ej is not None:
                    patched = _patch_beam(block[0], ej)
                    if patched != block[0]:
                        out.append(patched)
                        out.extend(block[1:])
                        continue
                out.extend(block)
            continue
        if name == "PBEAML":
            pid = as_int(field(line, 1))
            if pid is not None:
                orig_prop_ids.add(pid)
        if name == "GRID":
            nid = as_int(field(line, 1))
            if nid is not None:
                orig_node_ids.add(nid)
            if nid in surv_nodes:
                out.extend(block)
            continue
        if name in _SOLVE_SINGLE_NODE_CARDS:
            gid = as_int(field(line, 2))
            # 노드 연결(RBE)된 종속 노드의 SPC/SPCD 카드는 제거(m-set+SPC 충돌 방지).
            if name in ("SPC", "SPCD") and gid is not None and gid in cleared_spc:
                continue
            if gid is None or gid in surv_nodes:
                out.extend(block)
                continue
            # 하중 카드가 편집으로 없어진 노드를 가리키면 조용히 빼지 않고 멈춘다 — 빼면 판정이 가벼워진다
            # (2026-12-09 부재 삭제 도입 때. 구속 SPC 는 노드와 함께 없어져도 하중이 줄지 않으므로 뺀다).
            if name not in ("SPC", "SPCD"):
                raise EditRemovesLoadError(
                    f"편집으로 하중이 걸린 노드 N{gid} 가 모델에서 없어져 {name} 하중이 해석에서 빠지게 됩니다. "
                    "그 노드를 지운 수정(부재 삭제, 그룹 삭제, RBE 삭제)을 확인하세요."
                )
            continue
        out.extend(block)                    # 그 외 verbatim

    # 편집으로 추가된 노드(원본 BDF 에 없던 GRID — 예: 노드 연결 중심노드) 출력. bulk 순서는 무관.
    # 원본 deck 과 동일한 고정필드(8칸) 양식으로 출력 — HyperMesh 등 프리프로세서가 free-field 카드를
    # 화면에 그리지 못하는 문제 방지(좌표는 real8 로 소수점 포함 8칸 실수).
    for node in (edited.get("nodes") or []):
        nid = as_int(node.get("id"))
        if nid is None or nid in orig_node_ids:
            continue
        out.append(_nb.bdf_line_fixed(
            "GRID", nid, "",
            _nb.as_float(node.get("x"), 0.0),
            _nb.as_float(node.get("y"), 0.0),
            _nb.as_float(node.get("z"), 0.0),
        ))

    # CSV 행 편집으로 생긴 단면. 원본 deck 과 같은 고정필드 양식(치수 뒤 NSM 0).
    for prop in (edited.get("properties") or []):
        pid = as_int(prop.get("id"))
        if pid is None or pid in orig_prop_ids or str(prop.get("card") or "").upper() != "PBEAML":
            continue
        out.append(_nb.bdf_line_fixed("PBEAML", pid, as_int(prop.get("materialId")), "",
                                      _nb.property_kind_to_bdf(prop.get("kind"))))
        out.append(_nb.bdf_line_fixed("", *[_nb.as_float(v, 0.0) for v in prop.get("dims") or []], 0.0))

    # 편집으로 추가된 element(원본 BDF 라인 없음) — 출처 원본 블록을 새 EID 로 복제 출력.
    #   reinforceOf = 보강 복제(같은 노드·방향, 참된 이중부재) · splitOf = 부재 나누기 조각 · addedFrom = 노드끼리 새 부재.
    # 출처가 다시 편집으로 생긴 요소면 사슬을 따라 원본 블록까지 간다. 노드·PID(·새 부재는 방향)는 편집 모델 값으로 맞춘다.
    orig_elem_ids = set(orig_elem_blocks.keys())

    def _source_block(elem: dict) -> tuple[list | None, bool]:
        # 원래 부재 번호가 있으면 그 블록 — 중간 조각이 지워져도 찾는다. 방향 벡터는 늘 편집 모델 값으로 맞춘다.
        origin = as_int(elem.get("originElementId"))
        if origin in orig_elem_blocks:
            return orig_elem_blocks[origin], True
        seen: set[int] = set()
        cur = elem
        added = False
        while cur is not None:
            for key in ("reinforceOf", "splitOf", "addedFrom"):
                src_id = as_int(cur.get(key))
                if src_id is not None:
                    added = added or key == "addedFrom"
                    break
            else:
                return None, added
            if src_id in orig_elem_blocks:
                return orig_elem_blocks[src_id], added
            if src_id in seen:
                return None, added
            seen.add(src_id)
            cur = edited_elems_by_id.get(src_id)
        return None, added

    for elem in (edited.get("elements") or []):
        eid = as_int(elem.get("id"))
        if eid is None or eid in orig_elem_ids:
            continue                         # 원본에 있던 element(생존분은 위 루프에서 처리)
        ga = as_int(elem.get("startNode"))
        gb = as_int(elem.get("endNode"))
        if ga not in surv_nodes or gb not in surv_nodes:
            continue                         # 끊긴 노드 참조 방지
        src_block, is_added = _source_block(elem)
        if not src_block:
            # 출처 없는 새 요소를 조용히 빼면 화면에 있는 부재가 해석에서 빠진다 — 멈춘다.
            raise ValueError(f"편집으로 추가된 요소 {eid} 의 출처 부재를 찾지 못해 해석 BDF 에 넣을 수 없습니다.")
        head = src_block[0]
        head = head[:8] + str(eid).ljust(8)[:8] + head[16:]        # 카드명 유지 + EID 필드 교체
        # 노드·단면(새 부재는 방향 벡터까지)을 편집 모델 값으로 맞춘다(beam 계열만).
        name = src_block[0][0:8].strip().upper().rstrip("*")
        if name in _PID_AT_FIELD2:
            head = _patch_beam(head, elem, orientation=is_added)
        out.append(head)
        out.extend(src_block[1:])                                   # 연속행(offset/pin 등) 그대로

    for rigid in sorted(edited.get("rigids") or [], key=lambda r: as_int(r.get("id")) or 0):
        rid = as_int(rigid.get("id"))
        if rid is None:
            continue
        indep = as_int(rigid.get("independentNode"))
        cm = rigid.get("cm") or "123456"
        deps = [n for n in (as_int(v) for v in (rigid.get("dependentNodes") or [])) if n is not None]
        if not deps:
            continue
        # 원본 deck 과 동일한 고정필드(8칸) 양식으로 RBE2 출력 — HyperMesh 가 화면에 표시하도록.
        # (free-field 콤마 양식은 Nastran 은 풀지만 일부 프리프로세서가 렌더링하지 못함)
        out.extend(_nb.rbe2_fixed_lines(rid, indep, cm, deps))

    return "\n".join([*header, *out, "ENDDATA"]) + "\n"


def _record_edit_history(edited: dict, model_edits: list, summary: dict, base_ids=None) -> None:
    """보고서 1.2 Scope 가 새 단면 부재와 지운 부재를 밝히게 편집 모델에 남긴다(2026-12-09).

    엔진 ReportDataCollector.ReadUserMembers 가 mooring_solve.model.json 의 부재 sectionKind 와
    맨 위 deletedElements 를 읽는다. 원본 모델(편집 없음)은 건드리지 않는다.
    base_ids 가 있으면 지운 부재는 원본 모델 부재만 남긴다 — 같은 편집에서 넣고 지운 새 부재나
    보강 복제는 입력 CSV 에 없던 번호라 보고서에 '지운 부재'로 쓰면 안 된다(커밋 전 리뷰 2026-12-09).
    """
    kinds = {}
    for i in model_edits:
        p = i.get("params") or {}
        ns = p.get("newSection")
        if i.get("kind") == "addElement" and isinstance(ns, dict) and ns.get("kind") and p.get("elementId") is not None:
            kinds[int(p["elementId"])] = str(ns["kind"]).upper()
    for e in edited.get("elements") or []:
        k = kinds.get(e.get("id"))
        if k:
            e["sectionKind"] = k
    deleted = sorted({int(x) for x in (summary.get("deletedElements") or [])
                      if base_ids is None or int(x) in base_ids})
    if deleted:
        edited["deletedElements"] = deleted


def _apply_mooring_edits(base_data: dict, intents: list, out_dir: str) -> tuple[dict, dict, dict]:
    """편집 intent 적용. 모델 편집은 nastran_bridge, CSV 행 편집은 mooring_row_edit 가 맡는다.

    행 편집은 삭제·보강이 끝난 모델에 적용해야 남은 부재만 고친다.
    반환: (편집 모델, 요약, 등급 덮어쓰기). 입력 오류는 SystemExit/ValueError.
    """
    import copy as _copy

    row_edits = [i for i in intents if is_row_edit(i)]
    model_edits = [i for i in intents if not is_row_edit(i)]

    # 옛 bridge 는 모르는 kind 를 건너뛰고 '성공' 한다 — 화면의 부재가 해석에서 빠지므로 멈춘다(커밋 전 리뷰).
    if any(i.get("kind") in ("splitElement", "addElement") for i in model_edits) \
            and not hasattr(_nb, "split_element_from_params"):
        raise ValueError("부재 분할·부재 추가는 새 nastran_bridge.py 가 필요합니다. 서버 InHouse 파일을 교체해야 합니다(bridge 교체 필요).")
    if any(i.get("kind") == "deleteElement" for i in model_edits) and not hasattr(_nb, "delete_elements_from_params"):
        raise ValueError("부재 삭제는 새 nastran_bridge.py 가 필요합니다. 서버 InHouse 파일을 교체해야 합니다(bridge 교체 필요).")

    edited, summary = base_data, {"applied": 0}
    base_ids = {e.get("id") for e in base_data.get("elements") or []}
    # 새 단면으로 부재 추가(2026-12-09) — 새 PBEAML 을 먼저 넣고 propertyId 로 바꿔 bridge 에 넘긴다.
    if any(i.get("kind") == "addElement" and (i.get("params") or {}).get("newSection") for i in model_edits):
        base_data = _copy.deepcopy(base_data)
        model_edits = apply_new_sections(base_data, model_edits, out_dir)
        edited = base_data
    if model_edits:
        edited, summary = _nb.apply_edit_json(
            _copy.deepcopy(base_data), {"schemaVersion": "1.0", "intents": model_edits}
        )
    _record_edit_history(edited, model_edits, summary, base_ids)
    # 부재 나누기 조각·새 부재의 등급(엔진 재질표에 없는 번호) — 행 편집 등급이 있으면 그쪽이 이긴다.
    overrides = new_member_grade_overrides(edited, base_ids, model_edits, out_dir)
    if not row_edits:
        return edited, summary, overrides

    if edited is base_data:
        edited = _copy.deepcopy(base_data)
    removed = base_ids - {e.get("id") for e in edited.get("elements") or []}
    removed_pids = {e.get("id"): e.get("propertyId") for e in base_data.get("elements") or [] if e.get("id") in removed}
    row_summary = apply_row_edits(edited, row_edits, out_dir, removed, removed_pids)
    summary["applied"] = summary.get("applied", 0) + row_summary["rows"]
    summary["csvRows"] = row_summary["rows"]
    summary["csvRowSkippedElements"] = row_summary["skippedElements"]
    summary["csvRowsDeleted"] = row_summary.get("deletedRows", 0)
    return edited, summary, {**overrides, **row_summary["gradeOverrides"]}


@router.post("/analysis/mooring-fitting/solve")
async def solve_mooring_fitting(
    request: Request,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """Studio 편집 모델 구조해석.

    Body JSON: { output_dir: str, intents?: list, yieldStrength?: float, gammaM?: float }
      output_dir = userConnection 하위 MooringFitting out/ 폴더 (원본 STAGE_07 BDF 보유).
      yieldStrength = 항복강도 σy [MPa] (기본 315, AH32). gammaM = 재료계수 γM (기본 1.0).
    동작: 원본 BDF → convert_bdf → apply_edit_json(intents) → 편집 반영 solvable BDF +
          편집 모델 JSON 저장 → MooringFitting.exe solve-bdf 백그라운드 실행 (von Mises + Usage 판정).
    반환: { job_id }  → 이후 /analysis/status/{job_id} 폴링, result_info.nastranResultJson 회수.
    """
    if not _NB_AVAILABLE:
        raise HTTPException(status_code=500, detail="nastran_bridge 모듈 없음")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON body 파싱 실패")

    output_dir = body.get("output_dir") or body.get("outputDir")
    intents = body.get("intents") or []
    if not output_dir:
        raise HTTPException(status_code=400, detail="output_dir 는 필수입니다")
    if not isinstance(intents, list):
        raise HTTPException(status_code=400, detail="intents 는 list 여야 합니다")

    # 평가 파라미터 — Usage = σeff/(σy/γM). 비정상/누락 값은 기본값으로 폴백.
    def _pos_float(val, default: float) -> float:
        try:
            f = float(val)
            return f if f > 1e-9 else default
        except (TypeError, ValueError):
            return default

    yield_strength = _pos_float(body.get("yieldStrength"), 315.0)
    gamma_m = _pos_float(body.get("gammaM"), 1.0)

    try:
        abs_dir = _validate_userconnection_path(output_dir)
        assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail=f"output_dir 없음: {abs_dir}")

    bdf_path = os.path.join(abs_dir, "STAGE_07_FinalValidation.bdf")
    if not os.path.isfile(bdf_path):
        raise HTTPException(status_code=404, detail=f"원본 BDF 없음: {bdf_path}")

    import json as _json
    import time as _time
    from pathlib import Path as _Path

    try:
        base_data = _nb.convert_bdf(_Path(bdf_path))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"BDF 변환 실패: {e}")

    try:
        edited, edit_summary, grade_overrides = _apply_mooring_edits(base_data, intents, abs_dir)
    except (SystemExit, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"편집 적용 실패: {e}")
    except Exception as e:
        logger.exception("[mooring solve] 편집 적용 실패")
        raise HTTPException(status_code=500, detail=f"편집 적용 실패: {e}")

    try:
        original_text = _Path(bdf_path).read_text(encoding="utf-8", errors="replace")
        solve_bdf_text = _build_solvable_edited_bdf(original_text, edited)
    except EditRemovesLoadError as e:   # 편집이 하중 노드를 없앤 경우 — 사용자가 고칠 수 있는 문제(2026-12-09)
        logger.warning("[mooring solve] 하중 노드 제거로 멈춤: %s", e)
        raise HTTPException(status_code=400, detail=f"solvable BDF 생성 실패: {e}")
    except Exception as e:
        logger.exception("[mooring solve] solvable BDF 생성 실패")
        raise HTTPException(status_code=500, detail=f"solvable BDF 생성 실패: {e}")

    solve_bdf_path   = os.path.join(abs_dir, "mooring_solve.bdf")
    solve_model_path = os.path.join(abs_dir, "mooring_solve.model.json")
    result_json_path = os.path.join(abs_dir, "mooring_solve.result.json")
    try:
        _Path(solve_bdf_path).write_text(solve_bdf_text, encoding="utf-8")
        _Path(solve_model_path).write_text(_json.dumps(edited, ensure_ascii=False), encoding="utf-8")
        write_grade_overrides(solve_bdf_path, grade_overrides)
        for stale in (result_json_path, os.path.join(abs_dir, SOLVE_SUMMARY_FILE)):
            if os.path.isfile(stale):
                os.remove(stale)          # stale 결과·요약 제거(이번 해석이 실패하면 WorkBench 판정이 옛 결과를 쓰지 않게)
        stale_op2 = os.path.join(abs_dir, "mooring_solve.op2")
        if os.path.isfile(stale_op2):
            os.remove(stale_op2)          # 이번 해석이 실패하면 이전 OP2 가 받아지지 않게
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"solve 입력 저장 실패: {e}")

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "MooringFitting", "MooringFitting.exe"
    ))
    timestamp = _time.strftime("%Y%m%d_%H%M%S")
    job_id = submit_analysis_job(
        task_solve_mooring_fitting,
        solve_bdf_path, solve_model_path, result_json_path, exe_path,
        abs_dir, current_user, timestamp, "Studio",
        yield_strength, gamma_m,
    )
    logger.info("[mooring solve] job 제출: %s (intents=%d, applied=%d, σy=%s, γM=%s)",
                job_id, len(intents), edit_summary.get("applied", 0), yield_strength, gamma_m)
    return {"job_id": job_id, "editSummary": edit_summary,
            "assessment": {"yieldStrength": yield_strength, "gammaM": gamma_m}}


@router.get("/analysis/mooring-fitting/solve-summary")
def mooring_solve_summary(
    output_dir: str,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """마지막 Studio 구조해석 요약 — WorkBench 판정이 해석 결과 기준으로 바뀌게 한다. 해석이 없으면 summary=None."""
    try:
        abs_dir = _validate_userconnection_path(output_dir)
        assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail=f"output_dir 없음: {abs_dir}")
    return {"summary": read_solve_summary(abs_dir)}


@router.get("/analysis/mooring-fitting/op2")
def download_mooring_op2(
    output_dir: str,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """마지막 Studio 구조해석의 OP2 를 내려준다(BDF 의 PARAM,POST,-1 산출물)."""
    case_dir = _mooring_case_dir(output_dir, current_user, db)
    op2_path = os.path.join(case_dir, "out", "mooring_solve.op2")
    data = _read_userconnection_file(op2_path, current_user, db, "OP2")
    return _attachment_response(data, "mooring_solve.op2", "application/octet-stream")


# ==================== Mooring Fitting — 보고서 ====================

# xlsx 는 회사 DRM 이 디스크에 쓰인 파일을 at-rest 로 감싼다(+4096B, 'HHID' 매직).
# FileResponse 는 Content-Length 를 stat(=암호화 크기)로 잡는데 본문은 read()(=복호화)로
# 나가므로 길이가 어긋나 ERR_CONTENT_LENGTH_MISMATCH 가 난다(viewers.py 에서 겪은 장애).
# 따라서 보고서는 반드시 read() 한 바이트로 Response 를 만들어 서빙한다.
_XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _mooring_case_dir(output_dir: str, current_user: str, db: Session) -> str:
    """
    프론트가 아는 것은 out/ 폴더인데 엔진의 report verb 는 '케이스 폴더'를 받는다.
    out/ 을 검증한 뒤 그 부모를 돌려준다.
    """
    try:
        abs_dir = _validate_userconnection_path(output_dir)
        assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {e}")

    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail=f"output_dir 없음: {abs_dir}")

    case_dir = os.path.dirname(os.path.normpath(abs_dir))
    if not os.path.isdir(case_dir):
        raise HTTPException(status_code=404, detail=f"케이스 폴더 없음: {case_dir}")
    return case_dir


# Studio 구조해석(solve-bdf)이 남기는 응력 CSV. 보고서는 이 결과로만 만든다.
# build-full 만 돌린 모델에는 응력이 없어, 없는 상태로 보고서를 내면 Usage 0.000 ·
# 전 부재 Pass 라는 거짓 합격이 된다. 그래서 '없으면 만들지 않는다'를 여기서 강제한다.
_STUDIO_SOLVE_CALCVERIFY = "mooring_solve_CalcVerify.csv"


def _require_studio_solve(case_dir: str) -> None:
    """Studio 구조해석 결과가 없으면 409 — 보고서는 그 결과로만 만든다."""
    if os.path.isfile(os.path.join(case_dir, "out", _STUDIO_SOLVE_CALCVERIFY)):
        return
    raise HTTPException(
        status_code=409,
        detail="구조해석 결과가 없습니다. Studio 에서 구조해석을 먼저 수행한 뒤 보고서를 만드세요.",
    )


def _report_criteria(payload: dict) -> tuple[int, float, float]:
    """
    보고서 판정 파라미터(top / σy / γM)를 payload 에서 읽는다.

    `or` 기본값은 0 을 '미지정'으로 삼켜 버린다 — top=0 은 기본값이 아니라 잘못된 입력이다.
    γM 은 Studio 화면 판정과 같은 허용응력(σy/γM)을 보고서에도 쓰기 위한 것으로,
    없으면 1.0 이라 종전 동작과 같다.
    """
    raw_top = payload.get("top")
    raw_yield = payload.get("yield_strength")
    raw_gamma = payload.get("gamma_m")
    try:
        top = 20 if raw_top is None else int(raw_top)
        yield_strength = 315.0 if raw_yield is None else float(raw_yield)
        gamma_m = 1.0 if raw_gamma is None else float(raw_gamma)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="top / yield_strength / gamma_m 이 숫자가 아닙니다.")
    if top <= 0 or yield_strength <= 0 or gamma_m <= 0:
        raise HTTPException(status_code=400, detail="top / yield_strength / gamma_m 은 양수여야 합니다.")
    return top, yield_strength, gamma_m


def _mooring_exe_path() -> str:
    return os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "MooringFitting", "MooringFitting.exe"
    ))


@router.post("/analysis/mooring-fitting/report")
def create_mooring_fitting_report(
    payload: dict = Body(...),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """
    강도검토 보고서 xlsx 를 만든다 (MooringFitting.exe report).

    실측 ~5초라 백그라운드 job 이 아니라 동기 실행이다. 파일 자체는 내려보내지 않고
    페이지 수·경고만 돌려준다 — 경고(예: 결과 CSV 가 BDF 보다 오래됨)를 사용자가
    받기 전에 보게 하려는 것. 실제 내려받기는 report-download 가 맡는다.
    """
    output_dir = (payload.get("output_dir") or "").strip()
    if not output_dir:
        raise HTTPException(status_code=400, detail="output_dir 이 필요합니다.")

    case_dir = _mooring_case_dir(output_dir, current_user, db)
    _require_studio_solve(case_dir)

    figures_dir = None
    if payload.get("use_studio_figures"):
        candidate = os.path.join(case_dir, "out", "figures_studio")
        if os.path.isdir(candidate):
            figures_dir = candidate

    top, yield_strength, gamma_m = _report_criteria(payload)

    try:
        result = build_report(
            case_dir,
            _mooring_exe_path(),
            figures_dir=figures_dir,
            top=top,
            yield_strength=yield_strength,
            gamma_m=gamma_m,
            hull_no=str(payload.get("hull_no") or ""),
            dwg_no=str(payload.get("dwg_no") or ""),
            report_date=str(payload.get("report_date") or ""),
            title=str(payload.get("title") or ""),
            fitting=str(payload.get("fitting") or ""),
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="보고서 생성 시간이 초과되었습니다.")
    except ReportEngineError as e:
        # exit 2 = 선행 조건 미충족(구조해석 결과 없음 등) — 서버 잘못이 아니라 순서 문제다.
        raise HTTPException(status_code=409 if e.returncode == 2 else 500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    logger.info("[mooring report] %s (%s pages)", result["xlsx_path"], result["pages"])
    return {
        "fileName": os.path.basename(result["xlsx_path"]),
        "pages": result["pages"],
        "warnings": result["warnings"],
        "usedStudioFigures": bool(figures_dir),
        "log": result["log"],
    }


@router.get("/analysis/mooring-fitting/report-download")
def download_mooring_fitting_report(
    output_dir: str = Query(..., description="MooringFitting out/ 폴더 절대경로"),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """생성된 보고서 xlsx 를 바이트로 내려보낸다 (DRM Content-Length 불일치 회피)."""
    case_dir = _mooring_case_dir(output_dir, current_user, db)
    xlsx_path = os.path.join(case_dir, "out", REPORT_FILE_NAME)
    if not os.path.isfile(xlsx_path):
        raise HTTPException(status_code=404, detail="보고서가 아직 생성되지 않았습니다.")

    with open(xlsx_path, "rb") as fh:
        data = fh.read()

    return Response(
        content=data,
        media_type=_XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{REPORT_FILE_NAME}"'},
    )


# Studio 캡쳐 파일명 화이트리스트 — 엔진 MooringReportBuilder.PrepareFigures 가 찾는 이름.
# 정규식으로 고정해 파일명에 경로 조각(../)이 섞여 들어오는 것을 원천 차단한다.
_REPORT_FIGURE_NAME = re.compile(r"^(model|boundary|loads|lc_\d{1,6})\.png$")
_PNG_MAGIC = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])   # PNG 시그니처
_MAX_FIGURE_BYTES = 8 * 1024 * 1024
_STUDIO_FIGURES_DIRNAME = "figures_studio"


@router.post("/analysis/mooring-fitting/report-figures")
def upload_mooring_fitting_report_figures(
    payload: dict = Body(...),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """
    Studio 가 찍은 3D 뷰 PNG 를 out/figures_studio/ 에 저장한다.

    report 는 --figures 로 이 폴더를 받으면 엔진 렌더보다 우선해서 쓴다.
    이름이 곧 용도이므로(model/boundary/loads/lc_<subcase>) 화이트리스트로만 받는다.
    """
    output_dir = (payload.get("output_dir") or "").strip()
    if not output_dir:
        raise HTTPException(status_code=400, detail="output_dir 이 필요합니다.")

    figures = payload.get("figures")
    if not isinstance(figures, list) or not figures:
        raise HTTPException(status_code=400, detail="figures 가 비어 있습니다.")

    case_dir = _mooring_case_dir(output_dir, current_user, db)
    fig_dir = os.path.join(case_dir, "out", _STUDIO_FIGURES_DIRNAME)

    decoded: list[tuple[str, bytes]] = []
    for item in figures:
        name = str((item or {}).get("name") or "")
        if not _REPORT_FIGURE_NAME.match(name):
            raise HTTPException(status_code=400, detail=f"허용되지 않은 그림 이름: {name}")

        raw = str((item or {}).get("data") or "")
        if "," in raw and raw.startswith("data:"):
            raw = raw.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail=f"{name}: base64 디코딩 실패")

        if not blob.startswith(_PNG_MAGIC):
            raise HTTPException(status_code=400, detail=f"{name}: PNG 가 아닙니다.")
        if len(blob) > _MAX_FIGURE_BYTES:
            raise HTTPException(status_code=400, detail=f"{name}: 그림이 너무 큽니다.")
        decoded.append((name, blob))

    os.makedirs(fig_dir, exist_ok=True)
    for name, blob in decoded:
        with open(os.path.join(fig_dir, name), "wb") as fh:
            fh.write(blob)

    logger.info("[mooring report] Studio 캡쳐 %d장 저장 -> %s", len(decoded), fig_dir)
    return {"saved": len(decoded), "dir": fig_dir}


@router.post("/analysis/mooring-fitting/report-plan")
def create_mooring_fitting_report_plan(
    payload: dict = Body(...),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """
    Studio 캡쳐 대상(LC별 상위 N 부재)을 정해 out/REPORT_PLAN.json 을 만들고 내용을 돌려준다.

    Studio 는 이 계획을 읽어 어느 부재에 라벨을 달고 어떤 뷰를 찍을지 결정한다.
    """
    output_dir = (payload.get("output_dir") or "").strip()
    if not output_dir:
        raise HTTPException(status_code=400, detail="output_dir 이 필요합니다.")

    case_dir = _mooring_case_dir(output_dir, current_user, db)
    _require_studio_solve(case_dir)

    top, yield_strength, gamma_m = _report_criteria(payload)

    try:
        result = build_report_plan(case_dir, _mooring_exe_path(), top=top,
                                   yield_strength=yield_strength, gamma_m=gamma_m)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="보고서 계획 생성 시간이 초과되었습니다.")
    except ReportEngineError as e:
        raise HTTPException(status_code=409 if e.returncode == 2 else 500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    try:
        with open(result["plan_path"], "r", encoding="utf-8") as fh:
            plan = json.load(fh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"보고서 계획을 읽지 못했습니다: {e}")

    return {"plan": plan, "log": result["log"]}


# ==================== Simple Beam Assessment ====================

@router.post("/analysis/beam/request")
async def request_beam_analysis(
        beam_file: UploadFile = File(...),
        employee_id: str = Form(...),
        source: str = Form("Workbench"),
        current_user: str = Depends(require_auth)
):
    """
    Simple Beam Assessment 해석을 요청받아 JSON 파일을 저장하고 백그라운드 작업을 실행합니다.
    """
    _verify_employee_self(employee_id, current_user)
    work_dir, timestamp = make_work_dir(employee_id, "SimpleBeam")
    input_json_path = await save_upload(beam_file, work_dir)
    job_id = submit_analysis_job(
        task_execute_beam, input_json_path, work_dir, employee_id, timestamp, source,
        owned_work_dir=work_dir,
    )
    return {"job_id": job_id}


# ==================== HiTESS Model Builder (Cmb.Cli build-full) ====================

@router.post("/analysis/modelflow/request")
async def request_modelflow_analysis(
    stru_file: Optional[UploadFile] = File(None),
    pipe_file: Optional[UploadFile] = File(None),
    equip_file: Optional[UploadFile] = File(None),
    employee_id: str = Form(...),
    source: str = Form("Workbench"),
    current_user: str = Depends(require_auth),
    mesh_size: float = Form(500.0),
    ubolt_full_fix: bool = Form(False),
    run_nastran: bool = Form(False),
    nastran_path: Optional[str] = Form(None),
    leg_z_tol: Optional[float] = Form(None),
    mesh_size_structure: Optional[float] = Form(None),
    mesh_size_pipe: Optional[float] = Form(None),
    hull_no: Optional[str] = Form(None),
):
    """Cmb.Cli build-full 한 번 호출로 phase JSON/BDF + InputAudit + StageSummary 생성.

    옵션은 README §5.1 매핑 그대로:
      mesh_size            → --mesh-size <MM>
      mesh_size_structure  → --mesh-size-structure <MM>
      mesh_size_pipe       → --mesh-size-pipe <MM>
      ubolt_full_fix       → --ubolt-full-fix
      run_nastran          → --run-nastran (+ --nastran-path / --leg-z-tol)
      hull_no              → --hull-no (선택. 비우면 CSV 파일명 앞 4자리, BDF 첫 줄 주석으로 남는다)
    """
    _verify_employee_self(employee_id, current_user)

    # Structural / Piping 중 하나만 있어도 실행 가능(둘 다 없으면 거절).
    has_stru = bool(stru_file and stru_file.filename)
    has_pipe = bool(pipe_file and pipe_file.filename)
    if not has_stru and not has_pipe:
        raise HTTPException(
            status_code=400,
            detail="Structural 또는 Piping CSV 파일 중 하나 이상이 필요합니다.",
        )

    work_dir, timestamp = make_work_dir(employee_id, "HiTessModelBuilder")

    stru_path = None
    if has_stru:
        stru_path = await save_upload(stru_file, work_dir, error_prefix="파일 저장 오류")

    pipe_path = None
    if has_pipe:
        pipe_path = await save_upload(pipe_file, work_dir, error_prefix="배관 파일 저장 오류")

    equip_path = None
    if equip_file and equip_file.filename:
        equip_path = await save_upload(equip_file, work_dir, error_prefix="장비 파일 저장 오류")

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "HiTessModeBuilder", "Cmb.Cli.exe"
    ))

    job_id = submit_analysis_job(
        task_execute_modelflow,
        stru_path, pipe_path, equip_path, work_dir, exe_path,
        employee_id, timestamp, source,
        mesh_size, ubolt_full_fix, run_nastran, nastran_path, leg_z_tol,
        mesh_size_structure, mesh_size_pipe, hull_no,
        queue_message="해석 대기 중...",
        owned_work_dir=work_dir,
    )

    return {"job_id": job_id}


@router.get("/analysis/modelflow/sample-status")
def get_modelflow_sample_status(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    quota = _check_sample_quota("modelflow", employee_id, db)
    return {"remaining": quota["remaining"], "limit": SAMPLE_DAILY_LIMIT, "is_admin": quota["is_admin"]}


#: sample-preview 응답 1개 파일에 담는 최대 행 수(헤더 포함).
#: 현재 사내 샘플은 1,300행 미만이라 걸리지 않는 안전밸브다. 초과하면 truncated=True.
MODELFLOW_SAMPLE_PREVIEW_MAX_ROWS = 5000


def _find_modelflow_sample_csvs():
    """SampleFile/ModelBuilder/ 에서 stru/pipe/equip 샘플 CSV 경로를 찾는다.

    run-sample 과 sample-preview 가 **항상 같은 파일**을 집도록 한 곳에 모아둔다.
    각 종류는 파일명 키워드로 판별하며, 없으면 None 을 돌려준다(호출부가 판단).
    """
    sample_dir = os.path.abspath(os.path.join(_BACKEND_DIR, "SampleFile", "ModelBuilder"))
    if not os.path.isdir(sample_dir):
        raise HTTPException(status_code=404, detail="샘플 폴더가 없습니다.")

    stru_src, pipe_src, equip_src = None, None, None
    for fname in sorted(os.listdir(sample_dir)):
        if not fname.lower().endswith(".csv"):
            continue
        low = fname.lower()
        if "stru" in low and stru_src is None:
            stru_src = os.path.join(sample_dir, fname)
        elif "pipe" in low and pipe_src is None:
            pipe_src = os.path.join(sample_dir, fname)
        elif ("equip" in low or "equp" in low) and equip_src is None:
            equip_src = os.path.join(sample_dir, fname)
    return stru_src, pipe_src, equip_src


def _modelflow_sample_preview_entry(path: Optional[str]):
    """샘플 CSV 1개를 미리보기 응답 항목(dict)으로 변환. 경로가 없으면 None."""
    if not path:
        return None
    rows = _read_csv_preview_rows(path)
    total_rows = len(rows)
    truncated = total_rows > MODELFLOW_SAMPLE_PREVIEW_MAX_ROWS
    return {
        "filename": os.path.basename(path),
        "rows": rows[:MODELFLOW_SAMPLE_PREVIEW_MAX_ROWS] if truncated else rows,
        "totalRows": total_rows,
        "truncated": truncated,
    }


@router.get("/analysis/modelflow/sample-preview")
def preview_modelflow_sample(current_user: str = Depends(require_auth)):
    """HiTESS Model Builder 샘플 CSV(stru/pipe/equip) 미리보기.

    해석을 돌리지 않고도 사내 표준 입력 CSV 의 컬럼 구성과 값을 확인할 수 있게 한다.
    (Truss Model Builder 의 /analysis/truss/sample-preview 와 동일한 역할)
    """
    stru_src, pipe_src, equip_src = _find_modelflow_sample_csvs()
    if not stru_src and not pipe_src and not equip_src:
        raise HTTPException(status_code=404, detail="샘플 CSV를 찾을 수 없습니다.")
    return {
        "stru": _modelflow_sample_preview_entry(stru_src),
        "pipe": _modelflow_sample_preview_entry(pipe_src),
        "equip": _modelflow_sample_preview_entry(equip_src),
    }


@router.post("/analysis/modelflow/run-sample")
async def run_modelflow_sample(
        employee_id: str = Depends(require_auth),
        db: Session = Depends(database.get_db),
):
    """HiTESS Model Builder — 사내 표준 샘플 CSV(stru/pipe/equip)로 즉시 build-full 실행.
    옵션은 기본값(mesh_size=200.0, run_nastran=False)으로 고정 — 빠른 데모 목적.
    """
    quota = _check_sample_quota("modelflow", employee_id, db)
    if not quota["allowed"]:
        raise HTTPException(status_code=429, detail=quota["reason"])

    stru_src, pipe_src, equip_src = _find_modelflow_sample_csvs()
    if not stru_src:
        raise HTTPException(status_code=404, detail="샘플 구조(stru) CSV를 찾을 수 없습니다.")

    work_dir, timestamp = make_work_dir(employee_id, "HiTessModelBuilder")
    stru_path = os.path.join(work_dir, os.path.basename(stru_src))
    shutil.copyfile(stru_src, stru_path)
    pipe_path = None
    if pipe_src:
        pipe_path = os.path.join(work_dir, os.path.basename(pipe_src))
        shutil.copyfile(pipe_src, pipe_path)
    equip_path = None
    if equip_src:
        equip_path = os.path.join(work_dir, os.path.basename(equip_src))
        shutil.copyfile(equip_src, equip_path)

    exe_path = os.path.abspath(os.path.join(_BACKEND_DIR, "InHouseProgram", "HiTessModeBuilder", "Cmb.Cli.exe"))

    job_id = submit_analysis_job(
        task_execute_modelflow,
        stru_path, pipe_path, equip_path, work_dir, exe_path,
        employee_id, timestamp, SAMPLE_SOURCE_TAG,
        200.0,   # mesh_size
        False,   # ubolt_full_fix
        False,   # run_nastran (빠른 데모)
        None, None, None, None,
        queue_message="해석 대기 중...",
        owned_work_dir=work_dir,
    )
    if not quota["is_admin"]:
        _consume_sample_quota("modelflow", employee_id)
    return {
        "job_id": job_id, "source": SAMPLE_SOURCE_TAG,
        "remaining": SAMPLE_DAILY_LIMIT if quota["is_admin"] else 0,
        "is_admin": quota["is_admin"],
    }


# ==================== apply-edit-intent (Studio 편집 결과 적용) ====================

class ApplyEditPayload(BaseModel):
    output_dir: str
    strict: bool = False
    run_nastran: bool = True            # Edit BDF 에 Nastran 자동 실행 (기본 ON)
    nastran_path: Optional[str] = None  # 미지정 시 _DEFAULT_NASTRAN_PATH 사용
    parse_f06: bool = True              # F06Parser 자동 실행


def _validate_userconnection_path(p: str) -> str:
    """userConnection/ 외부 경로 차단. 절대경로로 정규화 후 반환."""
    abs_p = os.path.abspath(p)
    if not _is_within_dir(_ALLOWED_DOWNLOAD_BASE, abs_p):
        raise HTTPException(status_code=400, detail="허용되지 않은 경로")
    return abs_p


@router.get("/analysis/modelflow/edit-status")
def get_edit_status(
    output_dir: str = Query(..., description="build-full timestamp 폴더의 절대경로"),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """폴더 안 *_edit.json 존재 여부 + edited/ 산출물 존재 여부를 한 번에 반환.

    프론트는 Studio 종료 후 이 엔드포인트를 호출해 자동 적용 트리거 여부를 결정.
    """
    abs_dir = _validate_userconnection_path(output_dir)
    assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail="output_dir 없음")

    edit_json = detect_edit_json(abs_dir)
    edited = detect_edited_artifacts(abs_dir)
    edit_json_mtime = os.path.getmtime(edit_json) if edit_json else None
    edited_bdf_mtime = (
        os.path.getmtime(edited["edited_bdf_path"])
        if edited.get("edited_bdf_path") else None
    )
    # 편집본이 최신 _edit.json 보다 오래됐으면 재적용이 필요한 상태
    needs_apply = (
        edit_json_mtime is not None and (
            edited_bdf_mtime is None or edited_bdf_mtime < edit_json_mtime
        )
    )
    # Nastran F06 FATAL/ERROR 진단 (있으면 sample 텍스트도 포함)
    f06_diag = scan_f06_diagnostics(edited.get("edited_f06_path")) if edited.get("edited_f06_path") else {"available": False}

    return {
        "has_edit_json":   edit_json is not None,
        "edit_json_path":  edit_json,
        "edit_json_mtime": edit_json_mtime,
        "has_edited":      edited.get("edited_bdf_path") is not None,
        "edited_dir":      edited.get("edited_dir"),
        "edited_bdf_path": edited.get("edited_bdf_path"),
        "edited_json_path": edited.get("edited_json_path"),
        "apply_trace_path": edited.get("apply_trace_path"),
        "edited_bdf_mtime": edited_bdf_mtime,
        "needs_apply":     needs_apply,
        "edited_f06_path":          edited.get("edited_f06_path"),
        "f06_diagnostics":          f06_diag,
    }


@router.get("/analysis/modelflow/result-zip")
def get_result_zip(
    output_dir: str = Query(..., description="userConnection 하위 build-full timestamp 폴더의 절대경로"),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """output_dir 의 모든 파일을 zip 으로 묶어 반환.

    백엔드와 사용자 PC 가 다른 머신일 때, 사용자 PC 가 결과 폴더를 직접 fs 로 못 읽으므로
    이 엔드포인트로 zip 을 받아 사용자 PC 로컬에 풀어 Studio 의 initialFolder 로 사용한다.

    StreamingResponse + BytesIO 조합은 BytesIO 가 줄 단위로 이터레이트되어
    바이너리 zip 의 chunk 가 어긋나며 h11 LocalProtocolError 를 유발하므로,
    bytes 를 일괄 빌드한 뒤 Response 로 한 번에 회신한다.
    """
    try:
        abs_dir = _validate_userconnection_path(output_dir)
        assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("[result-zip] path validation 실패: %r", output_dir)
        raise HTTPException(status_code=400, detail=f"경로 검증 실패: {type(e).__name__}: {e}")

    if not os.path.isdir(abs_dir):
        logger.error("[result-zip] output_dir 없음: %s", abs_dir)
        raise HTTPException(status_code=404, detail=f"output_dir 없음: {abs_dir}")

    # arcname 계산은 os.path.relpath() 를 피하고 prefix 제거로 처리.
    # relpath 내부의 abspath() 가 Windows 예약 디바이스명(NUL/CON/PRN/AUX/COM*/LPT*) 을
    # 만나면 '\\.\nul' 같은 디바이스 경로로 변환돼 ValueError 가 발생하기 때문.
    abs_dir_norm = os.path.normpath(abs_dir)
    prefix_len = len(abs_dir_norm) + 1  # 끝 separator 포함

    skipped: list[str] = []
    buf = io.BytesIO()
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(abs_dir):
                for f in files:
                    full = os.path.join(root, f)
                    full_norm = os.path.normpath(full)

                    if _is_within_dir(abs_dir_norm, full_norm):
                        arcname = full_norm[prefix_len:]
                    else:
                        # os.walk 가 abs_dir 외부를 반환하는 일은 거의 없지만 방어적 처리
                        arcname = f
                    if not arcname:
                        continue

                    try:
                        zf.write(full, arcname)
                    except OSError as e:
                        # 잠긴 파일/접근 거부 — 스킵하고 zip 은 계속 빌드
                        skipped.append(f"{arcname} ({e})")
                        continue
                    except ValueError as e:
                        # 예약 디바이스명 등 zipfile 내부 abspath 실패
                        skipped.append(f"{arcname} (ValueError: {e})")
                        continue
                    except Exception as e:
                        skipped.append(f"{arcname} ({type(e).__name__}: {e})")
                        continue
    except Exception as e:
        logger.exception("[result-zip] zip 빌드 실패: abs_dir=%s", abs_dir)
        raise HTTPException(
            status_code=500,
            detail=f"zip 빌드 실패: {type(e).__name__}: {e}",
        )

    if skipped:
        logger.warning("[result-zip] 스킵된 파일 %d 개 (앞 5건): %s", len(skipped), skipped[:5])

    body = buf.getvalue()
    if not body:
        logger.error("[result-zip] 빈 zip — abs_dir=%s, skipped=%d", abs_dir, len(skipped))
        raise HTTPException(status_code=500, detail="zip 이 비어 있음 (모든 파일 스킵됨)")

    fname = f"result-{os.path.basename(abs_dir)}.zip"
    logger.info("[result-zip] 응답 준비 완료: %s (size=%d bytes)", fname, len(body))
    return Response(
        content=body,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=\"{fname}\""},
    )


@router.post("/analysis/modelflow/upload-edit")
def upload_edit_file(
    target_dir: str = Form(..., description="userConnection 하위 백엔드 output_dir 절대경로"),
    file: UploadFile = File(..., description="Studio 가 작성한 *_edit.json"),
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """사용자 PC 로컬에서 Studio 가 작성한 *_edit.json 을 백엔드 output_dir 로 업로드.

    apply-edit-intent 는 백엔드 로컬 파일을 읽으므로, Studio 가 사용자 PC 의 로컬 추출
    폴더에 *_edit.json 을 쓴 경우 이 엔드포인트로 백엔드에 먼저 올려야 적용 가능하다.
    """
    abs_dir = _validate_userconnection_path(target_dir)
    assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail="target_dir 없음")

    fname = os.path.basename(file.filename or "")
    if not fname.endswith("_edit.json"):
        raise HTTPException(status_code=400, detail="파일명이 _edit.json 으로 끝나야 합니다.")
    # 추가 보안: 경로 구분자 차단
    if "/" in fname or "\\" in fname:
        raise HTTPException(status_code=400, detail="파일명에 경로 구분자 불가")

    dest = os.path.join(abs_dir, fname)
    with open(dest, "wb") as out:
        shutil.copyfileobj(file.file, out)

    return {"saved": dest, "size": os.path.getsize(dest)}


class DiscardEditPayload(BaseModel):
    output_dir: str


@router.post("/analysis/modelflow/discard-edit")
def discard_edit(
    payload: DiscardEditPayload,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """Studio 가 '수정 내역 0건' 으로 저장했을 때 이전 회차의 편집 상태를 걷어낸다.

    *_edit.json / edited/ 가 남아 있으면 후속 해석 전달·다운로드가 계속 옛 편집본(예: 기본값인
    '배관 유체 비움' BDF)을 쓴다. 0건 저장의 의미는 '원본 그대로' 이므로 둘을 치운다.
    지우지 않고 output_dir/_superseded/<시각>/ 로 옮긴다 — 탐색 glob(*_edit.json, edited/)에서
    빠지면서도 필요하면 되살릴 수 있다.
    """
    abs_dir = _validate_userconnection_path(payload.output_dir)
    assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail="output_dir 없음")

    targets = [
        f for f in glob.glob(os.path.join(abs_dir, "*_edit.json")) if os.path.isfile(f)
    ]
    edited_dir = os.path.join(abs_dir, "edited")
    if os.path.isdir(edited_dir):
        targets.append(edited_dir)
    if not targets:
        return {"moved": [], "superseded_dir": None}

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    superseded_dir = os.path.join(abs_dir, "_superseded", stamp)
    os.makedirs(superseded_dir, exist_ok=True)
    moved = []
    for src in targets:
        shutil.move(src, os.path.join(superseded_dir, os.path.basename(src)))
        moved.append(os.path.basename(src))
    logger.info("[discard-edit] %s → %s: %s", abs_dir, superseded_dir, moved)
    return {"moved": moved, "superseded_dir": superseded_dir}


@router.post("/analysis/modelflow/apply-edit")
def request_apply_edit(
    payload: ApplyEditPayload,
    current_user: str = Depends(require_auth),
    db: Session = Depends(database.get_db),
):
    """Studio 가 작성한 *_edit.json 을 base 모델에 적용하여 edited/ 폴더 생성."""
    abs_dir = _validate_userconnection_path(payload.output_dir)
    assert_current_user_can_access_path(abs_dir, current_user, db, _ALLOWED_DOWNLOAD_BASE)
    if not os.path.isdir(abs_dir):
        raise HTTPException(status_code=404, detail="output_dir 없음")

    if detect_edit_json(abs_dir) is None:
        raise HTTPException(status_code=404, detail="*_edit.json 을 찾을 수 없음")

    exe_path = os.path.abspath(os.path.join(
        _BACKEND_DIR, "InHouseProgram", "HiTessModeBuilder", "Cmb.Cli.exe"
    ))
    job_id = submit_analysis_job(
        task_execute_apply_edit,
        abs_dir, exe_path, payload.strict,
        payload.run_nastran, payload.nastran_path, payload.parse_f06,
        queue_message="편집 적용 대기 중...",
        metadata=JobMetadata(
            employee_id=current_user,
            program_name="HiTessModelBuilder",
        ),
    )
    return {"job_id": job_id}


# ==================== Group Module Unit ====================

_GROUPMODULE_EXE = os.path.abspath(os.path.join(
    _BACKEND_DIR, "InHouseProgram", "GroupModuleAnalysis", "ModuleGroupUnitAnalysis.exe"
))


class CogRequest(BaseModel):
    bdf_path: str


@router.post("/analysis/groupmodule/cog")
def compute_cog(
    payload: CogRequest,
    db: Session = Depends(database.get_db),
    current_user: str = Depends(require_auth),
):
    """BDF 파일에서 무게중심(COG)과 총 질량을 계산합니다.
    ModuleGroupUnitAnalysis.exe cog <bdf_path> 를 동기 실행하여 stdout JSON을 반환합니다.
    """
    import subprocess, json as _json

    decoded = os.path.abspath(urllib.parse.unquote(payload.bdf_path))
    if not _is_within_dir(_ALLOWED_DOWNLOAD_BASE, decoded):
        raise HTTPException(status_code=403, detail="접근 권한이 없는 BDF 경로입니다.")
    assert_current_user_can_access_path(
        decoded,
        current_user,
        db,
        _ALLOWED_DOWNLOAD_BASE,
    )
    if not os.path.isfile(decoded):
        raise HTTPException(status_code=404, detail="BDF 파일을 찾을 수 없습니다.")
    if not os.path.isfile(_GROUPMODULE_EXE):
        raise HTTPException(status_code=500, detail="ModuleGroupUnitAnalysis.exe를 찾을 수 없습니다.")

    try:
        proc = subprocess.run(
            [_GROUPMODULE_EXE, "cog", decoded],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        cog_data = _json.loads(stdout)
        return cog_data
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="COG 계산 시간 초과 (60초)")
    except _json.JSONDecodeError as e:
        raise HTTPException(status_code=500, detail=f"COG 결과 파싱 실패: {str(e)}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"COG 계산 실패: {str(e)}")
