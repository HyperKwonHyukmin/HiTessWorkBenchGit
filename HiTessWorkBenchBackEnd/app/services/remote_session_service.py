"""Windows Remote Desktop session discovery helpers."""
import concurrent.futures
import json
import os
import platform
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path


REMOTE_SESSION_PREFIXES = ("rdp-tcp",)
_BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_IP_OWNER_LIST_PATH = _BACKEND_DIR / "config" / "remote_ip_owners.txt"
IP_OWNER_LIST_PATH = Path(os.environ.get("REMOTE_IP_OWNER_LIST", str(DEFAULT_IP_OWNER_LIST_PATH)))

# 세션 감지(query user)는 매 호출 최신으로 하고, 비싼 IP 조회(powershell 3종)만 짧게 캐싱한다.
# → 배지 on/off·활성 상태는 실시간에 가깝게, 서버 부하는 낮게 유지.
_IP_LOOKUP_TTL = 45.0
_ip_lookup_lock = threading.Lock()
_ip_lookup_cache = {"ts": 0.0, "data": None}

# 보안 로그(4624) IP 조회는 서버에서 매우 무겁고 관리자 권한이 필요하다.
# 필요 시 환경변수로 끌 수 있게 옵션화한다(기본 ON — 1149/TCP 3389 조회는 항상 수행).
_SECURITY_LOG_LOOKUP_ENABLED = (
    os.environ.get("REMOTE_DISABLE_SECURITY_LOG_LOOKUP", "").strip().lower()
    not in {"1", "true", "yes", "on"}
)

# CREATE_NO_WINDOW: 백그라운드 subprocess 실행 시 콘솔 창이 깜빡이지 않게 한다(비-Windows 는 0).
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ⚠️ 무-로그 급사 방어(2026-07-10 실측): _gather_ip_lookups 가 ThreadPoolExecutor 로
# powershell 을 2~3개 '동시에' spawn 하면 Windows 의 CreateProcess(핸들 상속·STARTUPINFO
# 설정)가 스레드 간 경합해 native access violation 이 터지고, uvicorn 프로세스 전체가
# 파이썬 트레이스백 없이 즉사한다(크래시 로그: 3개 워커 스레드가 동시에
# subprocess._execute_child 에서 access violation). 프로세스 '생성 순간'만 직렬화하면
# (통신/대기는 락 밖에서 계속 병렬) 경합이 사라지면서 벽시계 지연은 거의 없다.
_SPAWN_LOCK = threading.Lock()


def parse_query_user_output(output: str):
    """Parse `query user` / `quser` output into session dictionaries."""
    sessions = []
    for raw_line in output.splitlines()[1:]:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">"):
            line = line[1:].strip()

        parts = re.split(r"\s+", line)
        if len(parts) < 5:
            continue

        username = parts[0]
        if len(parts) >= 6 and parts[2].isdigit():
            session_name = parts[1]
            session_id = parts[2]
            state = parts[3]
            idle_time = parts[4]
            logon_time = " ".join(parts[5:])
        elif parts[1].isdigit():
            session_name = ""
            session_id = parts[1]
            state = parts[2]
            idle_time = parts[3]
            logon_time = " ".join(parts[4:])
        else:
            continue

        state_normalized = state.lower()
        is_remote = session_name.lower().startswith(REMOTE_SESSION_PREFIXES)
        is_active = state_normalized in {"active", "활성"}
        sessions.append({
            "username": username,
            "session_name": session_name,
            "session_id": int(session_id),
            "state": state,
            "is_active": is_active,
            "idle_time": idle_time,
            "logon_time": logon_time,
            "is_remote": is_remote,
            "ip_address": None,
            "ip_logon_time": None,
        })
    return sessions


def parse_rdp_logon_events(output: str):
    """Parse JSON emitted from the PowerShell Security 4624 lookup."""
    if not output.strip():
        return {}
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return {}

    rows = payload if isinstance(payload, list) else [payload]
    by_username = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        username = (row.get("Username") or "").strip()
        ip_address = (row.get("IpAddress") or "").strip()
        if not username or not ip_address or ip_address in {"-", "::1", "127.0.0.1"}:
            continue
        by_username.setdefault(username.lower(), {
            "ip_address": ip_address,
            "ip_logon_time": row.get("TimeCreated"),
        })
    return by_username


def parse_rdp_client_ip_rows(output: str):
    """Parse JSON rows that contain RemoteAddress/IpAddress fields."""
    if not output.strip():
        return []
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return []

    rows = payload if isinstance(payload, list) else [payload]
    addresses = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ip_address = (row.get("RemoteAddress") or row.get("IpAddress") or "").strip()
        if not ip_address or ip_address in {"-", "::1", "127.0.0.1", "0.0.0.0", "::"}:
            continue
        if ip_address not in addresses:
            addresses.append(ip_address)
    return addresses


def parse_terminal_services_events(output: str):
    """Parse JSON emitted from the TerminalServices 1149 lookup."""
    if not output.strip():
        return {}
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return {}

    rows = payload if isinstance(payload, list) else [payload]
    by_username = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        username = (row.get("Username") or "").strip()
        ip_address = (row.get("IpAddress") or "").strip()
        if not username or not ip_address or ip_address in {"-", "::1", "127.0.0.1"}:
            continue
        by_username.setdefault(username.lower(), {
            "ip_address": ip_address,
            "ip_logon_time": row.get("TimeCreated"),
        })
    return by_username


def parse_ip_owner_list(text: str):
    """Parse `IP : owner` lines into an IP-to-owner dictionary."""
    owners = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            ip_address, owner = line.split(":", 1)
        else:
            parts = re.split(r"\s+", line, maxsplit=1)
            if len(parts) != 2:
                continue
            ip_address, owner = parts
        ip_address = ip_address.strip()
        owner = owner.strip()
        if ip_address and owner:
            owners[ip_address] = owner
    return owners


def load_ip_owner_map(path=IP_OWNER_LIST_PATH):
    try:
        return parse_ip_owner_list(Path(path).read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError:
        return parse_ip_owner_list(Path(path).read_text(encoding="cp949", errors="replace"))
    except FileNotFoundError:
        return {}


def _kill_process_tree(proc):
    """자식(손자) 프로세스까지 포함해 프로세스 트리 전체를 강제 종료한다.

    Windows 에서는 taskkill /T 로 손자 powershell 까지 죽여야 stdout 파이프가 닫혀
    communicate() 가 매달리지 않는다. proc.kill()(TerminateProcess) 은 직계 자식만 죽인다.
    """
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            # taskkill 도 CreateProcess 이므로 동시 spawn 경합을 피해 직렬화한다.
            with _SPAWN_LOCK:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=5,
                    creationflags=_CREATE_NO_WINDOW,
                )
            return
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def _run_command(args, timeout=5):
    """명령을 실행하고 stdout 을 반환한다. (Windows subprocess timeout 매달림 방지)

    subprocess.run(shell=True, timeout=...) 은 Windows 에서 timeout 시 래퍼 cmd.exe 만
    죽이고 자식 powershell 이 stdout 파이프를 물고 살아남아, per-call timeout 이 실제
    벽시계 시간을 못 끊고 호출이 20초+ 매달린다(→ 프론트 axios 20s timeout 초과).
    여기서는 shell 없이 Popen 으로 직접 띄우고, timeout 시 taskkill /T 로 프로세스 트리
    전체를 확실히 종료해 per-call timeout 을 실효화한다. args 는 리스트로 전달한다.
    """
    # CreateProcess 순간만 직렬화 — 동시 spawn access violation 방지(_SPAWN_LOCK 주석 참조).
    # communicate()(실제 대기)는 락 밖에서 수행하므로 powershell 3종은 여전히 병렬로 돈다.
    with _SPAWN_LOCK:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        # 트리 종료 후 파이프를 짧게 회수(닫힌 파이프라 즉시 반환). 그래도 안 끝나면 마지막 kill.
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    if proc.returncode != 0:
        raise RuntimeError((stderr or stdout or "command failed").strip())
    return stdout


def _run_powershell(script, timeout):
    """PowerShell 스크립트를 shell 없이 직접 실행한다(cmd.exe 래퍼 제거 → timeout 실효화)."""
    return _run_command(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
    )


def _query_windows_sessions():
    try:
        output = _run_command(["query", "user"], timeout=5)
    except Exception:
        output = _run_command(["quser"], timeout=5)
    return parse_query_user_output(output)


def _query_recent_rdp_ips(days=1):
    # 서버 보안 로그(4624)는 매우 커서 스캔·XML 파싱이 비싸다.
    # 범위를 1일·100건으로 제한해 지배적 병목을 줄인다(활성 세션 IP는 TCP 3389로 보완).
    start_time = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    script = (
        "$events = Get-WinEvent -FilterHashtable "
        f"@{{LogName='Security'; Id=4624; StartTime=[datetime]'{start_time}'}} "
        "-MaxEvents 100 -ErrorAction Stop; "
        "$rows = foreach ($event in $events) { "
        "$xml = [xml]$event.ToXml(); $data = @{}; "
        "foreach ($d in $xml.Event.EventData.Data) { $data[$d.Name] = $d.'#text' }; "
        "if ($data.LogonType -eq '10' -and $data.TargetUserName -and "
        "$data.IpAddress -and $data.IpAddress -ne '-') { "
        "[PSCustomObject]@{Username=$data.TargetUserName; IpAddress=$data.IpAddress; "
        "TimeCreated=$event.TimeCreated.ToString('s')} } }; "
        "$rows | ConvertTo-Json -Compress"
    )
    output = _run_powershell(script, timeout=8)
    return parse_rdp_logon_events(output)


def _query_terminal_services_rdp_ips(days=3):
    start_time = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    script = (
        "$events = Get-WinEvent -FilterHashtable "
        "@{LogName='Microsoft-Windows-TerminalServices-RemoteConnectionManager/Operational'; "
        f"Id=1149; StartTime=[datetime]'{start_time}'}} "
        "-MaxEvents 300 -ErrorAction SilentlyContinue; "
        "$rows = foreach ($event in $events) { "
        "$xml = [xml]$event.ToXml(); "
        "$node = $xml.Event.UserData.EventXML; "
        "$user = $node.Param1; $ip = $node.Param3; "
        "if (-not $user -or -not $ip) { "
        "$data = @($xml.Event.EventData.Data | ForEach-Object { $_.'#text' }); "
        "$user = $data[0]; $ip = $data[2] }; "
        "if ($user -and $ip -and $ip -ne '-') { "
        "[PSCustomObject]@{Username=$user; IpAddress=$ip; "
        "TimeCreated=$event.TimeCreated.ToString('s')} } }; "
        "$rows | ConvertTo-Json -Compress"
    )
    output = _run_powershell(script, timeout=8)
    return parse_terminal_services_events(output)


def _query_active_rdp_client_ips():
    script = (
        "$rows = Get-NetTCPConnection -LocalPort 3389 -State Established "
        "-ErrorAction SilentlyContinue | Where-Object { $_.RemoteAddress -and "
        "$_.RemoteAddress -notin @('127.0.0.1','::1','0.0.0.0','::') } | "
        "Select-Object RemoteAddress; "
        "$rows | ConvertTo-Json -Compress"
    )
    output = _run_powershell(script, timeout=5)
    return parse_rdp_client_ip_rows(output)


def _gather_ip_lookups(force=False):
    """4624/1149/3389 IP 조회를 병렬 실행하고 짧게 캐싱한다(비싼 powershell 호출 절약).

    반환: (ips_by_username_4624, ips_by_username_1149, active_rdp_client_ips, errors)
    force=True 면 캐시를 무시하고 즉시 재조회한다(수동 '원격 확인' 버튼용).
    """
    now = time.monotonic()
    with _ip_lookup_lock:
        cached = _ip_lookup_cache["data"]
        if cached is not None and not force and (now - _ip_lookup_cache["ts"]) < _IP_LOOKUP_TTL:
            return cached

    errors = []

    def _safe_lookup(key, fn):
        try:
            return key, fn(), None
        except Exception as exc:
            return key, None, f"{key}: {exc}"

    # IP 조회(4624/1149/3389)는 서로 독립적이라 병렬로 실행한다(합산 → 최댓값).
    # 4624(보안 로그)는 무거워 옵션(_SECURITY_LOG_LOOKUP_ENABLED)으로 켜고 끈다.
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        futures = [
            executor.submit(_safe_lookup, "terminalservices_1149", _query_terminal_services_rdp_ips),
            executor.submit(_safe_lookup, "tcp_3389", _query_active_rdp_client_ips),
        ]
        if _SECURITY_LOG_LOOKUP_ENABLED:
            futures.append(executor.submit(_safe_lookup, "security_4624", _query_recent_rdp_ips))
        for future in concurrent.futures.as_completed(futures):
            key, value, err = future.result()
            if err:
                errors.append(err)
            else:
                results[key] = value

    data = (
        results.get("security_4624") or {},
        results.get("terminalservices_1149") or {},
        results.get("tcp_3389") or [],
        errors,
    )
    with _ip_lookup_lock:
        _ip_lookup_cache["ts"] = time.monotonic()
        _ip_lookup_cache["data"] = data
    return data


# 원격 접속 IP 를 WorkBench 접속 기록으로 사람 이름에 맞출 때 볼 기간.
# 145 는 공용 Windows 계정(cf40admin, cf40user)으로 들어오므로 quser 이름만으로는 누구인지 모른다(2026-11-30).
_WORKBENCH_IP_LOOKBACK_DAYS = 180


def workbench_names_by_ip(db, ips):
    """IP → WorkBench 사용자 이름. 그 IP 에서 가장 최근에 WorkBench 에 접속한 사람으로 고른다.

    접속 상태(user_presence)와 접속 이력(access_sessions)을 최근 180일 안에서 함께 모아 마지막 접속 시각만으로 고른다.
    presence 를 무조건 앞세우면 로그아웃 없이 닫혀 남은 옛 행이 그 뒤에 같은 PC 를 쓴 사람을 이긴다(2026-11-30 리뷰).
    공용 PC 이거나 IP 가 바뀌었으면 틀릴 수 있어, 손으로 적은 remote_ip_owners.txt 가 늘 우선이다.
    """
    from app import models

    wanted = sorted({ip for ip in ips if ip})
    if db is None or not wanted:
        return {}
    latest = {}  # ip -> (시각, 사번)
    since = datetime.now() - timedelta(days=_WORKBENCH_IP_LOOKBACK_DAYS)

    def _keep(ip, seen, employee_id):
        if not employee_id:
            return
        cur = latest.get(ip)
        if cur is None or (seen and (cur[0] is None or seen > cur[0])):
            latest[ip] = (seen, employee_id)

    # 열을 골라 읽는다 — access_sessions 의 JSON 칸(page_seconds)이 ORDER BY 정렬에 끼면 MySQL 정렬 버퍼 500.
    for ip, employee_id, seen in (
        db.query(models.UserPresence.last_ip, models.UserPresence.employee_id, models.UserPresence.last_seen)
        .filter(models.UserPresence.last_ip.in_(wanted), models.UserPresence.last_seen >= since)
        .all()
    ):
        _keep(ip, seen, employee_id)

    for ip, employee_id, seen in (
        db.query(models.AccessSession.ip, models.AccessSession.employee_id, models.AccessSession.last_seen_at)
        .filter(models.AccessSession.ip.in_(wanted), models.AccessSession.started_at >= since)
        .all()
    ):
        _keep(ip, seen, employee_id)

    if not latest:
        return {}
    employee_ids = {employee_id for _, employee_id in latest.values()}
    names = dict(
        db.query(models.User.employee_id, models.User.name)
        .filter(models.User.employee_id.in_(employee_ids))
        .all()
    )
    return {ip: (names.get(employee_id) or employee_id) for ip, (_, employee_id) in latest.items()}


def apply_workbench_names(status, db):
    """remote_ip_owners.txt 에 없는 원격 접속 IP 의 이름을 WorkBench 접속 기록으로 채운다(제자리 수정 후 반환)."""
    if not isinstance(status, dict) or db is None:
        return status
    sessions = [s for s in (status.get("remote_sessions") or []) if isinstance(s, dict)]
    clients = [c for c in (status.get("active_rdp_clients") or []) if isinstance(c, dict)]
    ips = [s.get("ip_address") for s in sessions if not s.get("ip_owner")]
    ips += [c.get("ip_address") for c in clients if not c.get("ip_owner")]
    try:
        names = workbench_names_by_ip(db, ips)
    except Exception:
        # 이름 찾기는 덧붙이는 정보다 — DB 가 실패해도 원격 접속 상태는 그대로 돌려준다.
        return status
    for session in sessions:
        name = names.get(session.get("ip_address"))
        if name and not session.get("ip_owner"):
            session["ip_owner"] = name
            session["ip_owner_source"] = "workbench"
            session["display_name"] = name
    for client in clients:
        name = names.get(client.get("ip_address"))
        if name and not client.get("ip_owner"):
            client["ip_owner"] = name
            client["ip_owner_source"] = "workbench"
    return status


def get_remote_session_status(include_ip=True, force_refresh=False):
    """Return current Windows RDP session status for the WorkBench host."""
    if platform.system().lower() != "windows":
        return {
            "supported": False,
            "has_remote_user": False,
            "remote_sessions": [],
            "all_sessions": [],
            "ip_lookup_status": "unsupported_os",
            "error": "Remote session lookup is only supported on Windows hosts.",
        }

    try:
        sessions = _query_windows_sessions()
    except Exception as exc:
        return {
            "supported": True,
            "has_remote_user": False,
            "has_active_remote_user": False,
            "remote_sessions": [],
            "all_sessions": [],
            "active_rdp_client_ips": [],
            "ip_lookup_status": "not_attempted",
            "error": f"Remote session lookup failed: {exc}",
            "checked_at": datetime.now().isoformat(timespec="seconds"),
        }

    ip_lookup_status = "not_requested"
    active_rdp_client_ips = []
    ip_owner_map = load_ip_owner_map()

    if include_ip:
        # 세션은 매번 최신(query user), 비싼 IP 조회는 캐시(수동 새로고침 시 force로 무시).
        ips_by_username, terminal_ips_by_username, active_rdp_client_ips, lookup_errors = \
            _gather_ip_lookups(force=force_refresh)

        # 4624(우선) → 1149(보완) 순서로 IP를 채운다(기존 우선순위 유지).
        for session in sessions:
            event = ips_by_username.get(session["username"].lower())
            if event:
                session.update(event)

        for session in sessions:
            if session.get("ip_address"):
                continue
            event = terminal_ips_by_username.get(session["username"].lower())
            if event:
                session.update(event)

        remote_session_candidates = [session for session in sessions if session["is_remote"]]
        sessions_missing_ip = [
            session for session in remote_session_candidates if not session.get("ip_address")
        ]
        if len(sessions_missing_ip) == 1 and len(active_rdp_client_ips) == 1:
            sessions_missing_ip[0]["ip_address"] = active_rdp_client_ips[0]
            sessions_missing_ip[0]["ip_logon_time"] = "current_tcp_connection"

        ip_lookup_status = "ok" if not lookup_errors else f"partial: {'; '.join(lookup_errors)}"

    remote_sessions = [session for session in sessions if session["is_remote"]]
    for session in remote_sessions:
        ip_address = session.get("ip_address")
        ip_owner = ip_owner_map.get(ip_address) if ip_address else None
        session["ip_owner"] = ip_owner
        session["display_name"] = ip_owner or session.get("username") or "원격 사용자"

    active_remote_sessions = [session for session in remote_sessions if session["is_active"]]
    active_rdp_clients = [
        {"ip_address": ip_address, "ip_owner": ip_owner_map.get(ip_address)}
        for ip_address in active_rdp_client_ips
    ]
    return {
        "supported": True,
        "has_remote_user": len(remote_sessions) > 0,
        "has_active_remote_user": len(active_remote_sessions) > 0,
        "remote_sessions": remote_sessions,
        "all_sessions": sessions,
        "active_rdp_client_ips": active_rdp_client_ips,
        "active_rdp_clients": active_rdp_clients,
        "ip_lookup_status": ip_lookup_status,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }
