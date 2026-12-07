"""서버 콘솔과 관리 프로그램 사이의 파일 약속(계획 81).

145 의 서버 콘솔(창 하나)이 WorkBench 와 LogBook 관리 프로그램(server_manager.py)을 함께 보고 다룬다.
둘은 포트를 열지 않고 각 백엔드의 logs/control/ 폴더의 파일로만 주고받는다.

- 관리 프로그램 → 콘솔: status.json(3초마다 통째로 바꿔 쓴다).
- 콘솔 → 관리 프로그램: req-<시각>-<난수>.json 요청 파일. 관리 프로그램이 taken-*.json 으로 바꿔 달아
  선점하고, 실행한 뒤 지운다. 결과는 status.json 의 requests 목록으로 돌아간다.

★ 이 파일은 WorkBench 저장소(HiTessWorkBenchBackEnd/serverguard/control.py)와 **같은 내용**이어야 한다.
  한쪽만 고치면 콘솔이 한 서버의 상태를 잘못 읽는다. 약속을 바꾸면 PROTOCOL 을 올린다.
이 모듈은 표준 라이브러리만 쓴다(콘솔, 관리 프로그램, 와치독이 모두 부른다).
"""
import json
import os
import secrets
import time
from pathlib import Path

PROTOCOL = 1
CONTROL_SUBDIR = "control"
STATUS_FILENAME = "status.json"
REQUEST_MAX_AGE_SEC = 120          # 관리 프로그램이 꺼져 있던 사이에 쌓인 요청이 한참 뒤에 실행되지 않게
STATUS_STALE_SEC = 15              # status.json 이 이만큼 안 바뀌면 콘솔은 '응답 없음'으로 본다
REPLACE_RETRIES = 5
REPLACE_RETRY_SEC = 0.1

ACTIONS = ("update", "restart", "stop_all", "start_all", "show_window", "hide_window", "quit")

# take_requests 가 붙이는 판정
RUN = "run"
EXPIRED = "expired"                # 너무 오래됨
OTHER_INSTANCE = "other_instance"  # 다른(이전) 관리 프로그램에 보낸 요청
BROKEN = "broken"                  # 읽을 수 없는 파일
UNKNOWN_ACTION = "unknown_action"


def control_dir(log_dir):
    return Path(log_dir) / CONTROL_SUBDIR


def instance_id(pid, started_at):
    """관리 프로그램 한 번의 실행을 가리키는 이름. PID 는 재활용되므로 시작 시각을 붙인다."""
    return f"{int(pid)}-{int(started_at)}"


def _replace_with_retry(src, dst, *, retries=REPLACE_RETRIES, delay=REPLACE_RETRY_SEC, sleep=time.sleep):
    """os.replace 를 몇 번 다시 해 본다. 읽는 쪽이 대상 파일을 열고 있으면 Windows 에서 잠깐 실패한다."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return True
        except FileNotFoundError:
            return False                # 원본이 이미 없다(다른 쪽이 가져감)
        except OSError:
            if attempt == retries - 1:
                return False
            sleep(delay)
    return False


def _write_json_atomic(path, data):
    """같은 폴더의 고유 임시 파일에 다 쓰고 닫은 뒤 바꿔 단다. 실패하면 False(예외를 내지 않는다)."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        if _replace_with_retry(tmp, path):
            return True
    except Exception:
        pass
    try:
        tmp.unlink()
    except Exception:
        pass
    return False


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


# ── 상태 ────────────────────────────────────────────────────────────────
def write_status(log_dir, data, *, now=None):
    """status.json 을 통째로 바꿔 쓴다. 실패하면 False(다음 주기에 다시 쓴다)."""
    record = dict(data)
    record["protocol"] = PROTOCOL
    record["written_at"] = now if now is not None else time.time()
    return _write_json_atomic(control_dir(log_dir) / STATUS_FILENAME, record)


def read_status(log_dir):
    """status.json 을 읽는다. 없거나 쓰는 중이거나 깨졌으면 None."""
    return _read_json(control_dir(log_dir) / STATUS_FILENAME)


def status_age(status, *, now=None):
    """마지막으로 쓴 뒤 지난 초. 알 수 없으면 None."""
    if not status:
        return None
    written = status.get("written_at")
    if not isinstance(written, (int, float)):
        return None
    return (now if now is not None else time.time()) - written


# ── 요청 ────────────────────────────────────────────────────────────────
def put_request(log_dir, action, instance, *, now=None, **args):
    """요청 파일 하나를 놓고 요청 id 를 돌려준다. 놓지 못하면 None."""
    now = now if now is not None else time.time()
    req_id = f"{int(now * 1000):013d}-{secrets.token_hex(3)}"
    data = {"id": req_id, "action": action, "instance": instance, "at": now, "args": args}
    ok = _write_json_atomic(control_dir(log_dir) / f"req-{req_id}.json", data)
    return req_id if ok else None


def take_requests(log_dir, instance, *, now=None):
    """놓인 요청을 오래된 순으로 선점해 [(요청, 판정)] 을 돌려준다.

    선점 = req-*.json 을 taken-*.json 으로 바꿔 달기. 바꿔 달지 못한 것(다른 쪽이 가져갔거나 잠김)은 다음 주기로 넘긴다.
    판정이 RUN 이 아닌 요청은 여기서 바로 지운다. RUN 인 요청은 실행한 뒤 finish() 로 지운다.
    """
    now = now if now is not None else time.time()
    folder = control_dir(log_dir)
    try:
        names = sorted(p.name for p in folder.glob("req-*.json"))
    except Exception:
        return []
    taken = []
    for name in names:
        src = folder / name
        dst = folder / ("taken-" + name[len("req-"):])
        if not _replace_with_retry(src, dst, retries=1):
            continue
        req = _read_json(dst)
        if req is None:
            verdict = BROKEN
            req = {"id": name[len("req-"):-len(".json")], "action": "?"}
        elif req.get("action") not in ACTIONS:
            verdict = UNKNOWN_ACTION
        elif req.get("instance") != instance:
            verdict = OTHER_INSTANCE
        elif not isinstance(req.get("at"), (int, float)) or now - req["at"] > REQUEST_MAX_AGE_SEC:
            verdict = EXPIRED
        else:
            verdict = RUN
        req["_path"] = str(dst)
        if verdict != RUN:
            finish(req)
        taken.append((req, verdict))
    return taken


def finish(req):
    """실행을 마친(또는 버린) 요청의 taken 파일을 지운다."""
    try:
        Path(req["_path"]).unlink()
    except Exception:
        pass


def abandon_taken(log_dir):
    """시작할 때 남아 있는 taken-*.json(이전 실행이 처리 도중 죽음)을 지우고 그 요청들을 돌려준다.

    실행 도중 죽었을 수 있어 다시 실행하지 않는다. 호출자는 '중단됨'으로 기록한다.
    """
    folder = control_dir(log_dir)
    left = []
    try:
        paths = sorted(folder.glob("taken-*.json"))
    except Exception:
        return left
    for path in paths:
        req = _read_json(path) or {"id": path.stem[len("taken-"):], "action": "?"}
        try:
            path.unlink()
        except Exception:
            continue
        left.append(req)
    return left


# ── 관리 프로그램 찾기 ──────────────────────────────────────────────────
MANAGER_SCRIPT = "server_manager.py"


def _norm(path):
    return os.path.normcase(os.path.normpath(str(path)))


def is_manager_of(cmdline, cwd, script_path):
    """이 명령줄이 script_path(어느 백엔드의 server_manager.py)를 실행한 것인지.

    True/False, 판정할 수 없으면 None. 이름만 보면 145 에서 WorkBench 와 LogBook 관리 프로그램을
    서로 헷갈린다(둘 다 server_manager.py). 명령줄의 스크립트가 상대 경로면 그 프로세스의 cwd 로 푼다.
    cwd 를 모르면(권한 없음) None.
    """
    if not cmdline:
        return None
    target = _norm(script_path)
    for arg in cmdline[1:]:
        if not str(arg).lower().endswith(MANAGER_SCRIPT):
            continue
        p = Path(arg)
        if not p.is_absolute():
            if not cwd:
                return None
            p = Path(cwd) / p
        if _norm(p) == target:
            return True
    return False
