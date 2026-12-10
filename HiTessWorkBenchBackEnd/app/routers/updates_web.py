"""기능 업데이트 안내(HTML) — 사내 누구나 로그인 없이 여는 공개 페이지 한 장(2026-11-12).

안내는 한 페이지에 쌓인다(누적). 페이지는 하나이고, 들어온 주소(/updates/<안내 id>)의 안내를 첫 화면으로 보인다.
왼쪽 목록에서 고르면 주소도 그 안내로 바뀐다(옛 방식 #<안내 id> 도 받는다).

주소
  GET  /updates                → /updates/ 로 이동(307, 그림 상대 경로 때문에)
  GET  /updates/               → index.html(공통 틀 — 내용은 updates.json 을 읽어 그린다), 첫 화면 = 최신 안내
  GET  /updates/<안내 id>      → 같은 index.html, 첫 화면 = 그 안내(없는 id 면 최신)
                                 안내 1건 = 기능 1개(2026-11-26). 나뉜 옛 안내 주소는 formerId 로 찾아 나뉜 안내를 알린다.
  GET  /updates/updates.json   → 안내 목록(최신이 앞)
  GET  /updates/{파일}         → 그림·글꼴
  POST /updates/beacon         → 브라우저에서 본 기록(로그인 없음, IP 해시)
  POST /api/updates/beacon     → 앱 안에서 본 기록(로그인, 사번)
  GET  /api/admin/update-stats → 안내별 조회 통계(뉴스레터 통계와 같은 사람만)

폴더 = `UpdateWeb/`(git 추적 — 145 는 git pull 로 반영). 새 안내 = updates.json 맨 앞에 한 항목 + img/ 그림.
관리자가 직접 쓴 안내(2026-12-10, LogBook 계획 88) = `UpdateWeb/manual/entries.json`(items) + `manual/img/`(git 밖, .gitignore).
  hitess.hd.com/notes(LogBook 저장소 portal/manual_notes.py)가 WorkBench 관리자에게 쓰게 하고 이 폴더에 저장한다.
  updates.json 과 합쳐 읽는다(같은 id 면 git 글, 같은 날이면 손글이 앞). 그림 src 는 img/<n-…> 이고 UpdateWeb/img 에 없으면 manual/img 에서 찾는다.
⚠ 파일은 read() 바이트로 보내고 Content-Length 를 약속하지 않는다(회사 DRM 크기 불일치 함정).
"""
import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app import database
from app.dependencies import require_auth
from app.services import update_page_stats

router = APIRouter(tags=["updates-web"])

UPDATE_WEB_DIR = Path(__file__).resolve().parent.parent.parent / "UpdateWeb"

_ENTRY_RE = re.compile(r"^[0-9a-z][0-9a-z-]{0,63}$")
_SECTION_RE = re.compile(r"^[a-z][0-9a-z-]{0,31}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TAG_MAX_LEN, _TAG_MAX_COUNT = 16, 6
_ASSET_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
    ".svg": "image/svg+xml", ".gif": "image/gif",
    ".woff2": "font/woff2", ".woff": "font/woff",
}
# 이름 글자와 / 만 — `//호스트/공유/x` 같은 UNC 경로가 resolve() 에서 서버를 그 호스트로 접속시키지 않게(뉴스레터와 같은 규칙).
_SAFE_ASSET_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_DRM_MAGIC = b"HHIDRMC"
_NOT_FOUND = "업데이트 안내를 찾을 수 없습니다."
_NO_CACHE = {"Cache-Control": "no-cache"}


def _read(path: Path) -> bytes:
    data = path.read_bytes()
    if data.startswith(_DRM_MAGIC):
        raise HTTPException(status_code=500, detail=f"안내 파일이 DRM 에 감싸져 있습니다: {path.name}")
    return data


def _load_data() -> dict:
    path = UPDATE_WEB_DIR / "updates.json"
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(_read(path).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            loaded = {}
        data = loaded if isinstance(loaded, dict) else {}
    manual = _manual_entries()
    if manual:
        entries = data.get("entries")
        entries = entries if isinstance(entries, list) else []
        # 같은 id 면 git 글만 남기고, 손글을 앞에 둔다(날짜로 안정 정렬하면 같은 날 쓴 손글이 git 글 앞 — 새 안내 표시가 놓치지 않게)
        git_ids = {e.get("id") for e in entries if isinstance(e, dict)}
        data = {**data, "entries": [m for m in manual if not (isinstance(m, dict) and m.get("id") in git_ids)] + entries}
    return data


MANUAL_DIR_NAME = "manual"


def _manual_entries() -> list:
    """관리자가 hitess.hd.com/notes 에서 직접 쓴 안내(manual/entries.json 의 items). 없거나 못 읽으면 빈 목록 —
    손글 파일 하나 때문에 git 안내까지 안 보이면 안 된다. 모양 검사는 load_entries 가 git 글과 같이 한다."""
    path = UPDATE_WEB_DIR / MANUAL_DIR_NAME / "entries.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(_read(path).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, OSError, HTTPException):
        return []
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _clean_tags(raw, limit: int = _TAG_MAX_COUNT) -> list[str]:
    """태그(검색과 묶어 보기용, 2026-11-26) — 짧은 글자만, 겹치면 하나로, 안내 하나에 많아야 6개."""
    out = []
    for t in raw if isinstance(raw, list) else []:
        if isinstance(t, str) and 0 < len(t.strip()) <= _TAG_MAX_LEN and t.strip() not in out:
            out.append(t.strip())
    return out[:limit]


def load_tag_list(data: dict | None = None) -> list[str]:
    """태그 목록(updates.json 의 tagList) — 페이지 왼쪽 태그 단추의 순서. 안내에 태그를 달 때 여기서 고른다."""
    return _clean_tags((data if data is not None else _load_data()).get("tagList"), limit=200)


def load_entries(data: dict | None = None) -> list[dict]:
    """updates.json 의 안내 목록(최신이 앞). 모양이 틀린 항목은 빼고 나머지만 — 한 항목 실수로 페이지 전체가 깨지지 않게."""
    data = data if data is not None else _load_data()
    items = data.get("entries")
    out, seen = [], set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        entry_id = item.get("id")
        if not (isinstance(entry_id, str) and _ENTRY_RE.match(entry_id)) or entry_id in seen:
            continue
        if not _DAY_RE.match(str(item.get("date") or "")):
            continue
        sections = [s for s in item.get("sections") or []
                    if isinstance(s, dict) and isinstance(s.get("id"), str) and _SECTION_RE.match(s["id"])]
        seen.add(entry_id)
        out.append({**item, "sections": sections, "tags": _clean_tags(item.get("tags"))})
    out.sort(key=lambda e: e["date"], reverse=True)   # 같은 날은 파일 순서(안정 정렬)
    return out


def _entry_sections() -> dict:
    return {e["id"]: {s["id"] for s in e["sections"]} for e in load_entries()}


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _payload(request: Request) -> dict:
    try:
        body = await request.body()
        data = json.loads(body[:4096] or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@router.api_route("/updates", methods=["GET", "HEAD"], include_in_schema=False)
def updates_redirect():
    return RedirectResponse("/updates/", status_code=307, headers=_NO_CACHE)


@router.api_route("/updates/", methods=["GET", "HEAD"], include_in_schema=False)
def updates_page():
    page = UPDATE_WEB_DIR / "index.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return HTMLResponse(_read(page), headers=_NO_CACHE)


@router.api_route("/updates/updates.json", methods=["GET", "HEAD"], include_in_schema=False)
def updates_json():
    data = _load_data()
    return JSONResponse({"entries": load_entries(data), "tags": load_tag_list(data)}, headers=_NO_CACHE)


@router.post("/updates/beacon", include_in_schema=False)
async def updates_beacon(request: Request, db: Session = Depends(database.get_db)):
    payload = await _payload(request)
    # 동기 DB 작업은 스레드에서 — async 안에서 바로 부르면 DB 가 느릴 때 9091 전체가 멈춘다.
    await run_in_threadpool(update_page_stats.record, db, _entry_sections(), payload, _client_ip(request), None)
    return Response(status_code=204)


@router.post("/api/updates/beacon", include_in_schema=False)
async def updates_beacon_signed_in(request: Request, employee_id: str = Depends(require_auth),
                                   db: Session = Depends(database.get_db)):
    """앱 안에서 본 기록 — 페이지(iframe)가 postMessage 로 넘긴 값을 앱이 로그인과 함께 보낸다."""
    payload = await _payload(request)
    await run_in_threadpool(update_page_stats.record, db, _entry_sections(), payload, None, employee_id)
    return Response(status_code=204)


@router.get("/api/admin/update-stats", include_in_schema=False)
def update_stats_view(employee_id: str = Depends(require_auth), db: Session = Depends(database.get_db)):
    """뉴스레터 통계와 같은 사람만. 다른 사람은 403 대신 200 {allowed:false}(화면 진단 경고가 쌓이지 않게)."""
    if (employee_id or "").upper() not in update_page_stats.stats_viewers():
        return {"allowed": False}
    data = update_page_stats.build_stats(db, load_entries())
    data["allowed"] = True
    return data


@router.api_route("/updates/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def updates_asset(asset_path: str):
    # 안내 주소(/updates/<안내 id>)도 같은 페이지 한 장을 준다 — 페이지가 주소를 읽어 그 안내를 첫 화면으로 보인다.
    # 그림·글꼴 상대 경로(img/…)가 /updates/img/… 로 풀리도록 끝에 / 가 붙은 주소는 / 없는 주소로 보낸다.
    # 없는 안내 id(지운 안내의 옛 링크 등)도 페이지를 준다 — 페이지가 최신 안내로 대신 보여 준다(죽은 링크 방지).
    entry_id = asset_path.rstrip("/")
    if _ENTRY_RE.match(entry_id):   # 안내 id 규칙에는 '.' 이 없어 그림·글꼴 파일과 겹치지 않는다
        if asset_path.endswith("/"):
            return RedirectResponse(f"/updates/{entry_id}", status_code=307, headers=_NO_CACHE)
        return updates_page()
    if not _SAFE_ASSET_RE.match(asset_path or ""):
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    folder = UPDATE_WEB_DIR.resolve()
    target = (folder / asset_path).resolve()
    if folder in target.parents and not target.is_file() and asset_path.startswith("img/n-"):
        target = (folder / MANUAL_DIR_NAME / asset_path).resolve()   # 직접 쓴 안내의 그림(manual/img)
    if folder not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    media_type = _ASSET_TYPES.get(target.suffix.lower())
    if media_type is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return Response(_read(target), media_type=media_type, headers={"Cache-Control": "public, max-age=86400"})
