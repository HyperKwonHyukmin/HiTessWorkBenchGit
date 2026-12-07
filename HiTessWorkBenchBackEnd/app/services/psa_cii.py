"""PSA 평가보고서 — CAESAR II 중립 파일(.cii)에서 배관 모델을 읽어 그림용 형상과 짝짓기 정보를 만든다 (2026-11-25).

쓰는 곳: 화면 '보고서 그림' 단계의 3D 화면(CAESAR 모양으로 그려 캡처) — routers/psa_report.py 의 /cii-match, /cii-model.
형식 근거: CAESAR II User's Guide 'Neutral file' 절(Version 14) + 3441 TD01 의 Input Echo 좌표 보고와 638 절점 대조(1 mm 안).

- 요소 한 개 = 실수 53개(9줄, 2X 6G13.6) + 문자열 3줄(요소 이름, Line 번호, 색) + 보조 자료 포인터 15개(6+6+3).
  옛 형식(인터페이스 7.x, 다른 프로그램이 내보낸 것)은 문자열 줄 없이 포인터 13개(6+6+1).
- 포인터 순서: BEND, RIGID, EXPJT, RESTRANT, DISPLMNT, FORCMNT, UNIFORM, WIND, OFFSETS, ALLOWBLS, SIF&TEES, NODENAME, REDUCERS, FLANGES, EQUIPMNT.
- 좌표: COORDS 의 시작 절점 좌표 + 요소 DX, DY, DZ 를 연결 순서대로 더한다. COORDS 가 없는 끊긴 조각은 원점에서 시작한다(확인 필요, Compressor Room).
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional

# 지지 종류 코드(RESTRANT TYPE) — 설명서 표. 그림에는 방향과 앵커 여부만 쓴다.
RESTRAINT_TYPES = {
    1: "ANC", 2: "X", 3: "Y", 4: "Z", 5: "RX", 6: "RY", 7: "RZ", 8: "GUI", 9: "LIM",
    10: "XSNB", 11: "YSNB", 12: "ZSNB", 13: "+X", 14: "+Y", 15: "+Z", 16: "-X", 17: "-Y", 18: "-Z",
    19: "+RX", 20: "+RY", 21: "+RZ", 22: "-RX", 23: "-RY", 24: "-RZ", 25: "+LIM", 26: "-LIM",
    27: "XROD", 28: "YROD", 29: "ZROD", 36: "X2", 37: "Y2", 38: "Z2", 54: "XSPR", 55: "YSPR", 56: "ZSPR",
}
# Rigid 종류(3441 Input Echo 와 대조: 1 Valve, 2 Flange, 4 Flange Valve. 3 Flange Pair 는 남은 이름으로 추정)
RIGID_TYPES = {1: "Valve", 2: "Flange", 3: "Flange Pair", 4: "Flange Valve"}
MAX_CII_BYTES = 30 * 1024 * 1024


class CiiError(ValueError):
    """CAESAR II 중립 파일로 읽을 수 없음."""


def _nums(line: str) -> List[float]:
    s = line[2:]
    out = []
    for i in range(0, len(s), 13):
        f = s[i:i + 13].strip()
        if f:
            out.append(float(f))
    return out


def _ints(line: str) -> List[int]:
    return [int(x) for x in line.split()]


def _text(line: str) -> str:
    m = re.match(r"\s*(\d+) ?(.*)$", line)
    if not m:
        return ""
    n = int(m.group(1))
    return m.group(2)[:n] if n else ""


def _sections(lines: List[str]) -> Dict[str, List[str]]:
    heads = [(i, ln[2:].strip()) for i, ln in enumerate(lines) if ln.startswith("#$")]
    out: Dict[str, List[str]] = {}
    for k, (i, name) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        out[name] = lines[i + 1:end]
    return out


def parse_cii(path: str) -> dict:
    """CII 한 파일 → { version, zup, elements, bends, rigids, restraints, reducers, coords, nodes(좌표) }."""
    if os.path.getsize(path) > MAX_CII_BYTES:
        raise CiiError("CII 파일이 너무 큽니다(30MB 초과).")
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"HHIDRMC"):
        raise CiiError("회사 DRM 으로 암호화되어 읽을 수 없습니다.")
    lines = raw.decode("latin-1").splitlines()
    sec = _sections(lines)
    if "ELEMENTS" not in sec or "CONTROL" not in sec:
        raise CiiError("CAESAR II 중립 파일이 아닙니다(#$ ELEMENTS, #$ CONTROL 없음).")
    try:
        ver = (sec.get("VERSION") or [""])[0].split()
        rversion = float(ver[1]) if len(ver) > 1 else 0.0
        control = [x for ln in sec["CONTROL"] for x in _ints(ln)]
        elements = _parse_elements(sec["ELEMENTS"])
        bends = [_nums(b[0]) + _nums(b[1]) + _nums(b[2]) for b in _blocks(sec.get("BEND"), 3)]
        rigids = [_nums(b[0]) for b in _blocks(sec.get("RIGID"), 1)]
        restraints = _parse_restraints(sec.get("RESTRANT"), old=rversion < 9)
        reducers = [_nums(b[0]) + _nums(b[1]) for b in _blocks(sec.get("REDUCERS"), 2)]
        units = [ln.strip() for ln in (sec.get("UNITS") or [])[4:]]
        materials = _materials(sec.get("MISCEL_1"), len(elements))
        extras = _parse_extras(sec, old=rversion < 9)
        coords = []
        for ln in (sec.get("COORDS") or [])[1:]:
            if ln.strip():
                coords.append((int(ln[2:15]), [float(ln[15 + 13 * i:28 + 13 * i]) for i in range(3)]))
    except (ValueError, IndexError) as exc:
        raise CiiError(f"CII 형식을 읽지 못했습니다: {exc}") from exc
    if not elements:
        raise CiiError("요소가 없습니다.")
    nodes, pieces = _coordinates(elements, coords)
    return {
        "version": ver[:2], "zup": control[17] if len(control) > 17 else 1,
        "elements": elements, "bends": bends, "rigids": rigids, "restraints": restraints,
        "reducers": reducers, "coords": coords, "nodes": nodes, "pieces": pieces,
        "units": units, "materials": materials, "extras": extras,
    }


def _parse_extras(sec: Dict[str, List[str]], old: bool) -> dict:
    """정보 표(services/psa_cii_info.py)에만 쓰는 구역: 강제 변위, 집중 하중, 등분포 하중, Tee(SIF).

    묶음 크기는 3441 TD01(새 형식)을 Input Echo 와 대조한 값: DISPLMNT, FORCMNT = 절점 2개 x 10줄
    (절점 번호 + 벡터 9개 x 6값), UNIFORM = 6줄, SIF&TEES = 14줄(절점 2개 x 42값).
    옛 형식은 묶음 크기를 확인하지 않아 읽지 않는다(ok=False). 못 읽어도 그림과 짝짓기는 그대로 되게 오류를 삼킨다.
    """
    out: dict = {"ok": False, "disp": [], "forc": [], "unif": [], "sif": []}
    if old:
        return out
    try:
        for key, name in (("disp", "DISPLMNT"), ("forc", "FORCMNT")):
            for b in _blocks(sec.get(name), 20):
                for half in (b[:10], b[10:]):
                    v = [x for ln in half for x in _nums(ln)]
                    if v and v[0] > 0:
                        out[key].append(v)
        out["unif"] = [[x for ln in b for x in _nums(ln)] for b in _blocks(sec.get("UNIFORM"), 6)]
        for b in _blocks(sec.get("SIF&TEES"), 14):
            v = [x for ln in b for x in _nums(ln)]
            for half in (v[:42], v[42:]):
                if half and half[0] > 0:
                    out["sif"].append(half)
    except (ValueError, IndexError):
        return {"ok": False, "disp": [], "forc": [], "unif": [], "sif": []}
    out["ok"] = True
    return out


def _materials(body: Optional[List[str]], count: int) -> List[int]:
    """MISCEL_1 첫 부분 = 요소 순서대로 재질 번호(6개씩). 못 읽으면 빈 목록."""
    vals: List[float] = []
    for ln in body or []:
        if len(vals) >= count:
            break
        try:
            vals += _nums(ln)
        except ValueError:
            return []
    return [int(v) for v in vals[:count]] if len(vals) >= count else []


def _blocks(body: Optional[List[str]], size: int) -> List[List[str]]:
    body = body or []
    return [body[i:i + size] for i in range(0, len(body) - size + 1, size)]


def _parse_elements(body: List[str]) -> List[dict]:
    els = []
    p = 0
    while p + 9 <= len(body):
        r: List[float] = []
        for j in range(9):
            r += _nums(body[p + j])
        p += 9
        if len(body[p].split()) >= 6:  # 옛 형식: 문자열 줄 없이 포인터 6+6+1
            ptr = _ints(body[p]) + _ints(body[p + 1]) + _ints(body[p + 2])
            p += 3
            ptr = ptr[:11] + [0] + ptr[11:]  # NODENAME 자리를 비워 새 형식 순서에 맞춘다(추정)
            name = line_no = ""
        else:
            name = _text(body[p])
            line_no = _text(body[p + 1])
            ptr = _ints(body[p + 3]) + _ints(body[p + 4]) + _ints(body[p + 5])
            p += 6
        ptr += [0] * (15 - len(ptr))
        els.append({"r": r, "name": name, "line": line_no, "ptr": ptr})
    return els


def _parse_restraints(body: Optional[List[str]], old: bool) -> List[List[float]]:
    """지지 묶음 → 지지마다 [NODE, TYPE, STIF, GAP, MU, CNODE, COSX, COSY, COSZ]. 빈 칸(NODE 0)은 뺀다."""
    out = []
    if old:  # 옛 형식: 한 묶음 = 지지 4개 x 2줄(Tag, GUID 없음)
        for b in _blocks(body, 8):
            out += [_nums(b[s * 2]) + _nums(b[s * 2 + 1]) for s in range(4)]
    else:  # 한 묶음 = 지지 6개 x 4줄(실수 2줄 + Tag, GUID)
        for b in _blocks(body, 24):
            out += [_nums(b[s * 4]) + _nums(b[s * 4 + 1]) for s in range(6)]
    return [v for v in out if v and v[0] > 0]


def _coordinates(elements: List[dict], coords: list) -> tuple[dict, int]:
    adj: Dict[int, list] = defaultdict(list)
    for e in elements:
        f, t = int(e["r"][0]), int(e["r"][1])
        d = e["r"][2:5]
        adj[f].append((t, d))
        adj[t].append((f, [-x for x in d]))
    xyz: Dict[int, List[float]] = {}

    def walk(start: int) -> None:
        stack = [start]
        while stack:
            a = stack.pop()
            for b, d in adj[a]:
                if b not in xyz:
                    xyz[b] = [xyz[a][i] + d[i] for i in range(3)]
                    stack.append(b)

    pieces = 0
    for n, v in coords:
        if n in adj and n not in xyz:
            xyz[n] = list(v)
            walk(n)
            pieces += 1
    for e in elements:
        f = int(e["r"][0])
        if f not in xyz:
            xyz[f] = [0.0, 0.0, 0.0]
            walk(f)
            pieces += 1
    return xyz, pieces


def cii_model(parsed: dict, name: str = "") -> dict:
    """화면 3D 그림용 형상. 좌표는 mm. 요소 { f, t, od, od2?(리듀서 끝), bendR?(TO 끝 엘보), rigid?(종류 코드), expjt? }."""
    els = []
    for e in parsed["elements"]:
        r, pt = e["r"], e["ptr"]
        d = {"f": int(r[0]), "t": int(r[1]), "od": r[5]}
        if pt[0] and pt[0] <= len(parsed["bends"]):
            d["bendR"] = parsed["bends"][pt[0] - 1][0]
        if pt[1] and pt[1] <= len(parsed["rigids"]):
            rg = parsed["rigids"][pt[1] - 1]
            d["rigid"] = int(rg[1]) if len(rg) > 1 else 0
        if pt[2]:
            d["expjt"] = 1
        if pt[12] and pt[12] <= len(parsed["reducers"]):
            d["od2"] = parsed["reducers"][pt[12] - 1][0]
        els.append(d)
    rest = []
    for v in parsed["restraints"]:
        code = int(v[1])
        rest.append({"n": int(v[0]), "type": RESTRAINT_TYPES.get(code, str(code)),
                     "dir": [v[6], v[7], v[8]] if len(v) > 8 else [0, 0, 0]})
    return {"name": name, "zup": parsed["zup"], "nodes": {str(k): v for k, v in parsed["nodes"].items()},
            "els": els, "rest": rest, "pieces": parsed["pieces"]}


# ── CII → PSA 입력값(Process Condition, 6장 Analysis model) ─────────────────
# 재질 번호 → 이름. CII 에는 CAESAR 재질 DB 번호만 있다. 3441 Input Echo 로 확인한 것만 둔다(모르는 번호는 채우지 않음).
MATERIAL_NAMES = {165: "A312 TP316L"}
# ASME B36.19 스테인리스 강관 (외경 mm, {Schedule: 두께 mm}). 보고서 두께 칸은 'Sch. 10s' 처럼 Schedule 로 적는다.
_B3619 = [
    (21.3, {"5s": 1.65, "10s": 2.11, "40s": 2.77, "80s": 3.73}), (26.7, {"5s": 1.65, "10s": 2.11, "40s": 2.87, "80s": 3.91}),
    (33.4, {"5s": 1.65, "10s": 2.77, "40s": 3.38, "80s": 4.55}), (42.2, {"5s": 1.65, "10s": 2.77, "40s": 3.56, "80s": 4.85}),
    (48.3, {"5s": 1.65, "10s": 2.77, "40s": 3.68, "80s": 5.08}), (60.3, {"5s": 1.65, "10s": 2.77, "40s": 3.91, "80s": 5.54}),
    (73.0, {"5s": 2.11, "10s": 3.05, "40s": 5.16, "80s": 7.01}), (88.9, {"5s": 2.11, "10s": 3.05, "40s": 5.49, "80s": 7.62}),
    (101.6, {"5s": 2.11, "10s": 3.05, "40s": 5.74, "80s": 8.08}), (114.3, {"5s": 2.11, "10s": 3.05, "40s": 6.02, "80s": 8.56}),
    (141.3, {"5s": 2.77, "10s": 3.40, "40s": 6.55, "80s": 9.53}), (168.3, {"5s": 2.77, "10s": 3.40, "40s": 7.11, "80s": 10.97}),
    (219.1, {"5s": 2.77, "10s": 3.76, "40s": 8.18, "80s": 12.70}), (273.0, {"5s": 3.40, "10s": 4.19, "40s": 9.27, "80s": 12.70}),
    (323.8, {"5s": 3.96, "10s": 4.57, "40s": 9.53, "80s": 12.70}), (355.6, {"5s": 3.96, "10s": 4.78, "40s": 9.53, "80s": 12.70}),
    (406.4, {"5s": 4.19, "10s": 4.78, "40s": 9.53, "80s": 12.70}), (457.0, {"5s": 4.19, "10s": 4.78, "40s": 9.53, "80s": 12.70}),
    (508.0, {"5s": 4.78, "10s": 5.54, "40s": 9.53, "80s": 12.70}), (559.0, {"5s": 4.78, "10s": 5.54, "40s": 9.53, "80s": 12.70}),
    (610.0, {"5s": 5.54, "10s": 6.35, "40s": 9.53, "80s": 12.70}), (762.0, {"5s": 6.35, "10s": 7.92}),
]
AMBIENT_C = 21.0  # 보고서 기준 주위 온도 — 온도가 하나뿐일 때 최저/최고를 가르는 기준


def pipe_schedule(od: float, wall: float) -> Optional[str]:
    """외경, 두께(mm) → 'Sch. 10s' 같은 표기. B36.19 표에 없으면 None."""
    for d, sch in _B3619:
        if abs(od - d) <= 1.0:
            for name, t in sch.items():
                if abs(wall - t) <= 0.03:
                    return f"Sch. {name}"
    return None


def _fmt(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


def cii_inputs(parsed: dict) -> dict:
    """CII 에서 읽을 수 있는 PSA 입력값. 단위가 SI(°C, bar, kg/m³, mm)가 아닌 항목은 뺀다(notes 에 이유).

    { minTemp, maxTemp, pressure: 숫자 글자, density: [글자 1~2개], fluid, insulation, material, wallThickness, notes: [] }
    길이로 가중한다(재질, 두께, 단열은 가장 긴 것).
    """
    els = parsed["elements"]
    units = parsed.get("units") or []
    lab = lambda i: (units[i] if len(units) > i else "").lower()  # noqa: E731
    notes: List[str] = []
    out: dict = {"notes": notes}
    length = [math.sqrt(sum(x * x for x in e["r"][2:5])) for e in els]
    total = sum(length) or 1.0

    if lab(8).startswith("c"):
        temps = sorted({round(t, 3) for e in els for t in e["r"][9:18] if t})
        if len(temps) >= 2:
            out["minTemp"], out["maxTemp"] = _fmt(temps[0]), _fmt(temps[-1])
        elif temps:
            out["minTemp" if temps[0] < AMBIENT_C else "maxTemp"] = _fmt(temps[0])
    else:
        notes.append(f"온도 단위가 °C 가 아님({units[8] if len(units) > 8 else '?'})")
    if "bar" in lab(10):
        pres = [p for e in els for p in e["r"][18:27] if p]
        if pres:
            out["pressure"] = _fmt(max(pres))
    else:
        notes.append(f"압력 단위가 bar 가 아님({units[10] if len(units) > 10 else '?'})")
    if "kg/cu.m" in lab(14):
        share: Dict[float, float] = defaultdict(float)
        for e, ln in zip(els, length):
            if e["r"][31] > 0:
                share[round(e["r"][31], 3)] += ln
        dens = sorted((d for d, s in share.items() if s / total >= 0.01), reverse=True)
        if dens:
            out["density"] = [_fmt(d) for d in dens[:2]]
            kinds = {"LNG" if d >= 300 else "NG" for d in dens[:2]}  # 액체 LNG 약 500, 기체 NG 약 25 kg/m³
            out["fluid"] = "LNG & NG" if len(kinds) == 2 else kinds.pop()
    else:
        notes.append(f"유체 밀도 단위가 kg/m³ 가 아님({units[14] if len(units) > 14 else '?'})")
    insulated = sum(ln for e, ln in zip(els, length) if e["r"][7] > 0) / total
    out["insulation"] = "A" if insulated >= 0.7 else "N/A" if insulated <= 0.3 else "N/A & A"

    mats = parsed.get("materials") or []
    if len(mats) == len(els):
        by: Dict[int, float] = defaultdict(float)
        for m, ln in zip(mats, length):
            by[m] += ln
        top = max(by, key=lambda k: by[k])
        if top in MATERIAL_NAMES:
            out["material"] = MATERIAL_NAMES[top]
        else:
            notes.append(f"재질 번호 {top} 의 이름을 몰라 재질은 채우지 않음")
    if "mm" in lab(21) and "mm" in lab(22):
        sch: Dict[str, float] = defaultdict(float)
        for e, ln in zip(els, length):
            s = pipe_schedule(e["r"][5], e["r"][6])
            if s:
                sch[s] += ln
        if sch:
            top_s = max(sch, key=lambda k: sch[k])
            out["wallThickness"] = top_s
            if sch[top_s] / total < 0.95:
                notes.append(f"두께는 가장 긴 {top_s}({round(sch[top_s] / total * 100)}%), 나머지는 다른 두께")
    hull = _hull_deflection(parsed, notes)
    if hull:
        out["hull"] = hull
    accel = _uniform_accel(parsed, notes)
    if accel:
        out["accel"] = accel
    return out


FREE_DISP = 9999.0  # DISPLMNT 의 9.999990E+03 = 값 미지정(자유), 0 = 0 으로 고정
_AXIS = "XYZ"


def _hull_deflection(parsed: dict, notes: List[str]) -> Optional[dict]:
    """선체 휨(mm/m) = 지지(RESTRANT) CNODE 의 강제 변위 DX[mm] / 지지 Node 의 글로벌 X[m].

    Vector 1 = Hogging, 2 = Sagging, 3 = Sun, 4 = Cold. 3441 TD 의 CII 10개가 보고서 Table 2.4 와 같은 값을 냈다(2026-12-04).
    Node 하나가 아니라 모든 지지의 최빈값(소수 둘째 자리)을 쓴다 — 끊긴 조각은 좌표를 원점에서 시작해 X 가 틀린 Node 가 있고
    (3441 COMP 226쌍 중 28쌍만 맞는 X), 같은 Line 에도 다른 비율의 Node 가 섞여 있다(TD01 126쌍 중 1쌍).
    반환 { hog, sag, sun?, cold?, nodes(최빈값이 나온 쌍 수), total } 또는 None(강제 변위 없음, 옛 형식).
    """
    ex = parsed.get("extras") or {}
    if not ex.get("ok"):
        return None
    disp = {int(v[0]): v[1:] for v in ex.get("disp") or [] if len(v) >= 25}
    nodes = parsed.get("nodes") or {}
    votes: Counter = Counter()
    seen = set()
    for r in parsed.get("restraints") or []:
        if len(r) < 6:
            continue
        node, cnode = int(r[0]), int(r[5])
        if cnode <= 0 or cnode not in disp or (node, cnode) in seen:
            continue
        seen.add((node, cnode))
        x = (nodes.get(node) or [0.0])[0]
        if abs(x) < 1000.0:  # 1 m 안쪽은 비율이 크게 흔들린다(원점 근처, 끊긴 조각)
            continue
        dx = [disp[cnode][i * 6] for i in range(4)]
        if abs(dx[0]) >= FREE_DISP or abs(dx[1]) >= FREE_DISP:
            continue
        votes[tuple(None if abs(d) >= FREE_DISP else round(d / (x / 1000.0), 2) + 0.0 for d in dx)] += 1
    if not votes:
        return None
    # 같은 수로 갈리면(3441 TD06-3: 0.81 과 0.83 이 2쌍씩) 모든 쌍의 Hogging 중앙값에 가까운 쪽
    top_n = max(votes.values())
    hogs = sorted(k[0] for k, n in votes.items() for _ in range(n))
    mid = hogs[len(hogs) // 2]
    (hog, sag, sun, cold), count = min(((k, n) for k, n in votes.items() if n == top_n), key=lambda kn: abs(kn[0][0] - mid))
    if not hog and not sag:
        return None
    total = sum(votes.values())
    out = {"hog": hog, "sag": sag, "nodes": count, "total": total}
    if (sun or cold) and sun is not None and cold is not None:
        out["sun"], out["cold"] = sun, cold
    if count / total < 0.5:
        notes.append(f"선체 휨은 지지 {total}쌍 중 {count}쌍의 값(가장 많은 값), 다른 값이 많아 확인 필요")
    return out


def _uniform_accel(parsed: dict, notes: List[str]) -> Optional[dict]:
    """가속도(g) = UNIFORM 의 U1 X, U2 Y, U3 Z. 숫자 36개를 4개씩(X, Y, Z, 단위 플래그 1 = g) 끊으면 U1~U9 이다.

    U1~U3 이 제 축이 아닌 방향에 값을 가지면(3441 TD04: U3 = Y 0.579) 해석 모델을 확인해야 하므로 채우지 않고 notes 에 적는다.
    묶음(요소마다 다를 수 있음)이 여럿이면 가장 많은 값. 반환 { x, y, z, blocks, total } 또는 None.
    """
    ex = parsed.get("extras") or {}
    blocks = ex.get("unif") or [] if ex.get("ok") else []
    if not blocks:
        return None
    if not parsed.get("zup", 1):
        notes.append("수직축이 Y 인 모델이라 가속도(Z = 수직)는 채우지 않음")
        return None
    votes: Counter = Counter()
    problems: List[str] = []
    for b in blocks:
        vecs = [b[4 * k:4 * k + 4] for k in range(min(9, len(b) // 4))]
        if len(vecs) < 3 or not any(any(v[:3]) for v in vecs[:3]):
            continue
        if any(any(v[:3]) and v[3] != 1 for v in vecs[:3]):
            problems.append("U1~U3 이 g 단위가 아님(힘/길이)")
            continue
        wrong = [f"U{k + 1} 이 {_AXIS[k]} 가 아니라 {_AXIS[j]} 방향({_fmt4(vecs[k][j])} g)"
                 for k in range(3) for j in range(3) if j != k and abs(vecs[k][j]) > 1e-9]
        if wrong:
            problems.append(", ".join(wrong))
            continue
        votes[tuple(round(vecs[k][k], 4) + 0.0 for k in range(3))] += 1
    for p in dict.fromkeys(problems):
        notes.append(f"가속도 확인 필요: {p}, 채우지 않음")
    if not votes:
        return None
    (x, y, z), count = votes.most_common(1)[0]
    total = sum(votes.values())
    if len(votes) > 1:
        others = ", ".join(f"{_fmt4(a)}/{_fmt4(b)}/{_fmt4(c)}" for (a, b, c), _ in votes.most_common()[1:])
        notes.append(f"가속도 묶음 {total}개 중 {count}개의 값을 씀(다른 값: {others})")
    return {"x": x, "y": y, "z": z, "blocks": count, "total": total}


def _fmt4(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def cii_meta(parsed: dict, file_name: str) -> dict:
    """짝짓기용 — Job 이름(= 파일 이름에서 확장자 뺀 것, CAESAR 가 내보낸 엑셀 머리글 'Job Name' 과 같다)과 지지 절점."""
    return {
        "file": file_name,
        "job": os.path.splitext(os.path.basename(file_name))[0],
        "elements": len(parsed["elements"]),
        "supports": sorted({int(v[0]) for v in parsed["restraints"]}),
        "pieces": parsed["pieces"],
        "inputs": cii_inputs(parsed),
    }


def norm_job(job: str) -> str:
    return re.sub(r"\s+", " ", str(job or "")).strip().lower()


def match_ciis(ciis: List[dict], lines: Dict[str, List[dict]]) -> Dict[str, dict]:
    """Line 결과 엑셀마다 맞는 CII 를 고른다.

    ciis  = [cii_meta …]
    lines = { 서버 폴더(Line): [{ job, supports: [절점] } — 그 Line 의 Restraint 엑셀 후보마다] }
    규칙: ① 엑셀의 Job 이름 = CII 파일 이름 ② 아니면 지지 절점 집합이 완전히 같고 그런 CII 가 하나뿐
          ③ 둘 다 아니면 고르지 않는다(후보만 돌려줌 — 화면에서 고름).
    반환 { 폴더: { file, by: 'job'|'supports'|None, candidates: [file…] } }
    """
    out: Dict[str, dict] = {}
    for target, sheets in lines.items():
        by_job = []
        by_sup = []
        for c in ciis:
            for s in sheets:
                if s.get("job") and norm_job(s["job"]) == norm_job(c["job"]):
                    by_job.append(c["file"])
                    break
            else:
                for s in sheets:
                    sup = set(s.get("supports") or [])
                    if sup and sup == set(c["supports"]):
                        by_sup.append(c["file"])
                        break
        by_job = sorted(set(by_job))
        by_sup = sorted(set(by_sup))
        if len(by_job) == 1:
            out[target] = {"file": by_job[0], "by": "job", "candidates": by_job}
        elif not by_job and len(by_sup) == 1:
            out[target] = {"file": by_sup[0], "by": "supports", "candidates": by_sup}
        else:
            out[target] = {"file": None, "by": None, "candidates": by_job or by_sup}
    return out
