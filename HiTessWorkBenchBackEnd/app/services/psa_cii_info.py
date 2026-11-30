"""PSA 평가보고서 — CII 모델 정보(화면 요약, 엑셀 13시트) (2026-11-26).

화면 '보고서 그림' 단계의 Line 별 [CII 정보] 와 [엑셀로 받기]. 읽기는 services/psa_cii.py parse_cii 를 그대로 쓴다.
시트 구성은 2026-11-24 3441 TD01 을 엑셀로 바꿔 Input Echo 와 대조했던 표(요약, 절점, 요소, 단면, 지지, 강제 변위,
집중 하중, 등분포 하중, 엘보, Rigid, 리듀서, Tee(SIF), 코드표)를 따른다. 엑셀은 메모리에서 만든다(회사 DRM 회피).
"""
from __future__ import annotations

import io
import math
from collections import Counter, defaultdict
from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .psa_cii import MATERIAL_NAMES, RESTRAINT_TYPES, RIGID_TYPES, cii_inputs, pipe_schedule

FREE = 9999.99  # 강제 변위의 '자유' 표시 값
SIF_TYPES = {
    1: "Reinforced Fabricated Tee", 2: "Unreinforced Fabricated Tee", 3: "Welding Tee", 4: "Sweepolet", 5: "Weldolet",
    6: "Extruded Welding Tee", 7: "Girth Butt Weld", 8: "Socket Weld (No Undercut)", 9: "Socket Weld (As Welded)",
    10: "Tapered Transition", 11: "Threaded Joint", 12: "Double Welded Slip-On", 13: "Lap Joint Flange",
    14: "Bonney Forge Sweepolet", 15: "Bonney Forge Latrolet", 16: "Bonney Forge Insert Weldolet", 17: "Full Encirclement Tee",
}
BEND_TYPES = {0: "용접", 1: "Single Flange", 2: "Double Flange"}
# CAESAR 단위 이름 → 보기 좋은 이름(모르는 것은 끝 점만 뗀다)
_UNIT_NAMES = {"mm.": "mm", "n.": "N", "n.m.": "N.m", "c": "°C", "f": "°F", "bars": "bar", "kpa": "kPa", "kg/cu.m.": "kg/m³",
               "n./cm.": "N/cm", "n./mm.": "N/mm", "n./sq.mm.": "N/mm²", "kg.": "kg", "g's": "g"}


def _unit(units: List[str], i: int, default: str) -> str:
    s = (units[i] if len(units) > i else "").strip()
    return _UNIT_NAMES.get(s.lower(), s.rstrip(".")) if s else default


def _rd(x: Optional[float], n: int = 3):
    return None if x is None else round(x, n)


def _length(e: dict) -> float:
    return math.sqrt(sum(x * x for x in e["r"][2:5]))


def cii_units(parsed: dict) -> Dict[str, str]:
    u = parsed.get("units") or []
    return {"len": _unit(u, 2, "mm"), "force": _unit(u, 3, "N"), "moment": _unit(u, 5, "N.m"), "temp": _unit(u, 8, "°C"),
            "pres": _unit(u, 10, "bar"), "dens": _unit(u, 14, "kg/m³"), "stif": _unit(u, 15, "N/cm")}


def _shares(pairs, total: float) -> List[dict]:
    """[(값, 길이)] → 길이 비중이 큰 순 [{value, share(%)}]"""
    acc: Dict[float, float] = defaultdict(float)
    for v, ln in pairs:
        acc[v] += ln
    return [{"value": v, "share": round(s / total * 100, 1)} for v, s in sorted(acc.items(), key=lambda kv: -kv[1])]


def cii_summary(parsed: dict, file_name: str) -> dict:
    """화면에 펼쳐 보는 요약. 수는 CII 에 적힌 그대로, 비중은 배관 길이 기준(%)."""
    els = parsed["elements"]
    U = cii_units(parsed)
    lens = [_length(e) for e in els]
    total = sum(lens) or 1.0
    deg: Counter = Counter()
    for e in els:
        deg[int(e["r"][0])] += 1
        deg[int(e["r"][1])] += 1
    temps = sorted({round(t, 3) for e in els for t in e["r"][9:18] if t})
    pres = [p for e in els for p in e["r"][18:27] if p]
    hydro = [e["r"][35] for e in els if len(e["r"]) > 35 and e["r"][35]]
    sec: Dict[tuple, list] = defaultdict(lambda: [0, 0.0])
    for e, ln in zip(els, lens):
        k = (round(e["r"][5], 2), round(e["r"][6], 2))
        sec[k][0] += 1
        sec[k][1] += ln
    mats = parsed.get("materials") or []
    rig = Counter(RIGID_TYPES.get(int(parsed["rigids"][e["ptr"][1] - 1][1]), "기타") for e in els
                  if e["ptr"][1] and e["ptr"][1] <= len(parsed["rigids"]) and len(parsed["rigids"][e["ptr"][1] - 1]) > 1)
    ex = parsed.get("extras") or {}
    uni = []
    if ex.get("unif"):
        u = ex["unif"][0]
        for k in range(min(9, len(u) // 4)):
            x, y, z, kind = u[4 * k:4 * k + 4]
            if x or y or z:
                uni.append({"vector": k + 1, "x": _rd(x), "y": _rd(y), "z": _rd(z), "unit": "g" if kind == 1 else "힘/길이"})
    return {
        "file": file_name,
        "version": " ".join(parsed.get("version") or []),
        "unitSystem": (parsed.get("units") or [""])[0],
        "units": U,
        "vertical": "Z" if parsed.get("zup") else "Y",
        "elements": len(els),
        "nodes": len(parsed["nodes"]),
        "length": round(total, 1),
        "pieces": parsed.get("pieces", 1),
        "ends": sum(1 for v in deg.values() if v == 1),
        "branches": sum(1 for v in deg.values() if v >= 3),
        "temps": [temps[0], temps[-1]] if temps else [],
        "pressure": _rd(max(pres)) if pres else None,
        "hydro": _rd(max(hydro)) if hydro else None,
        "densities": _shares([(round(e["r"][31], 3), ln) for e, ln in zip(els, lens) if e["r"][31] > 0], total),
        "insulation": _shares([(round(e["r"][7], 1), ln) for e, ln in zip(els, lens)], total),
        "materials": [{**m, "name": MATERIAL_NAMES.get(int(m["value"]), "")} for m in _shares(
            [(int(m), ln) for m, ln in zip(mats, lens)], total)] if len(mats) == len(els) else [],
        "sections": [{"od": k[0], "wall": k[1], "sch": pipe_schedule(k[0], k[1]) or "", "count": v[0], "length": round(v[1], 1),
                      "share": round(v[1] / total * 100, 1)} for k, v in sorted(sec.items(), key=lambda kv: -kv[1][1])],
        "supports": [{"type": t, "count": c} for t, c in Counter(
            RESTRAINT_TYPES.get(int(v[1]), f"코드 {int(v[1])}") for v in parsed["restraints"]).most_common()],
        "supportNodes": len({int(v[0]) for v in parsed["restraints"]}),
        "parts": {
            "bends": sum(1 for e in els if e["ptr"][0]),
            "rigids": dict(rig),
            "reducers": sum(1 for e in els if e["ptr"][12]),
            "expjts": sum(1 for e in els if e["ptr"][2]),
            "tees": len(ex.get("sif") or []),
        },
        "loads": {"ok": bool(ex.get("ok")), "disp": len(ex.get("disp") or []), "forc": len(ex.get("forc") or []), "uniform": uni},
        "inputs": cii_inputs(parsed),
    }


# ── 엑셀 ────────────────────────────────────────────────
_HEAD_FONT = Font(bold=True, color="FFFFFF")
_HEAD_FILL = PatternFill("solid", fgColor="002554")


def _sheet(wb: Workbook, title: str, headers: List[str], rows: List[list], first: bool = False, widths=None):
    ws = wb.active if first else wb.create_sheet()
    assert ws is not None
    ws.title = title
    ws.append(headers)
    for c in ws[1]:
        c.font = _HEAD_FONT
        c.fill = _HEAD_FILL
        c.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(headers, 1):
        if widths:
            w = widths[i - 1]
        else:
            w = max([len(str(h)) * 1.6] + [len(str(r[i - 1])) for r in rows[:300] if i - 1 < len(r) and r[i - 1] is not None]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(max(w, 8), 60)
    return ws


def _bend_angle(els: List[dict], i: int, by_from: Dict[int, List[int]]) -> Optional[float]:
    """엘보 꺾임각(이 요소와 다음 요소 방향 사이). 다음 요소가 하나가 아니면 None."""
    nxt = by_from.get(int(els[i]["r"][1]), [])
    if len(nxt) != 1:
        return None
    a, b = els[i]["r"][2:5], els[nxt[0]]["r"][2:5]
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if not na or not nb:
        return None
    c = max(-1.0, min(1.0, sum(a[k] * b[k] for k in range(3)) / na / nb))
    return round(math.degrees(math.acos(c)), 2)


def cii_workbook(parsed: dict, file_name: str) -> bytes:
    """CII 모델 정보 엑셀(13시트) 바이트."""
    s = cii_summary(parsed, file_name)
    U = s["units"]
    L, F, M, T, P, D = U["len"], U["force"], U["moment"], U["temp"], U["pres"], U["dens"]
    els = parsed["elements"]
    ex = parsed.get("extras") or {}
    mats = parsed.get("materials") or []
    wb = Workbook()
    pct = lambda items, unit="": ", ".join(f"{it['value']}{unit} ({it['share']}%)" for it in items) or "-"  # noqa: E731
    summary = [
        ("원본 파일", file_name, ""),
        ("파일 형식", f"CAESAR II 중립 파일 {s['version']}", ""),
        ("단위계", s["unitSystem"], f"길이 {L}, 힘 {F}, 온도 {T}, 압력 {P}, 밀도 {D}"),
        ("수직축", s["vertical"], ""),
        ("요소 수", s["elements"], "개"), ("절점 수", s["nodes"], "개"),
        ("배관 총길이", s["length"], L), ("끊긴 조각", s["pieces"], "개(1 이면 한 덩어리)"),
        ("끝단 절점", s["ends"], "개"), ("분기 절점(3개 이상 연결)", s["branches"], "개"),
        ("온도 T1~T9", " ~ ".join(str(t) for t in s["temps"]) or "-", T),
        ("압력 P1~P9 최대", s["pressure"] if s["pressure"] is not None else "-", P),
        ("수압시험 압력 최대", s["hydro"] if s["hydro"] is not None else "-", P),
        ("유체 밀도(길이 비중)", pct(s["densities"]), D),
        ("단열 두께(길이 비중)", pct(s["insulation"]), L),
        ("재질 번호(길이 비중)", ", ".join(f"{m['value']}{' ' + m['name'] if m['name'] else ''} ({m['share']}%)" for m in s["materials"]) or "-",
         "CII 에는 CAESAR 재질 DB 번호만 있다"),
        ("엘보", s["parts"]["bends"], "개"),
        ("Rigid", ", ".join(f"{k} {v}" for k, v in s["parts"]["rigids"].items()) or 0, "개"),
        ("리듀서", s["parts"]["reducers"], "개"), ("신축이음", s["parts"]["expjts"], "개"), ("Tee (SIF)", s["parts"]["tees"], "개"),
        ("지지", f"{sum(x['count'] for x in s['supports'])}개 ({s['supportNodes']}개 절점)", ", ".join(f"{x['type']} {x['count']}" for x in s["supports"])),
        ("강제 변위 절점", s["loads"]["disp"], "개"), ("집중 하중 절점", s["loads"]["forc"], "개"),
        ("등분포 하중", ", ".join(f"벡터{u['vector']}: {u['x']}, {u['y']}, {u['z']} {u['unit']}" for u in s["loads"]["uniform"]) or "-", ""),
        ("CII 에 없는 것", "하중 경우 조합, 해석 결과, 재료 이름과 물성 값", ""),
    ]
    if not s["loads"]["ok"]:
        summary.append(("읽지 않은 구역", "강제 변위, 집중 하중, 등분포 하중, Tee", "옛 형식 CII 라 묶음 크기를 확인하지 않음"))
    _sheet(wb, "요약", ["항목", "값", "비고"], [list(x) for x in summary], first=True, widths=[30, 80, 50])

    deg: Counter = Counter()
    for e in els:
        deg[int(e["r"][0])] += 1
        deg[int(e["r"][1])] += 1
    _sheet(wb, "절점", ["절점", f"X ({L})", f"Y ({L})", f"Z ({L})", "연결 요소 수"],
           [[n, _rd(v[0], 1), _rd(v[1], 1), _rd(v[2], 1), deg[n]] for n, v in sorted(parsed["nodes"].items())])

    bends, rigids, reducers = parsed["bends"], parsed["rigids"], parsed["reducers"]
    get = lambda lst, p: lst[p - 1] if p and p <= len(lst) else None  # noqa: E731
    rows = []
    for i, e in enumerate(els):
        r, p = e["r"], e["ptr"]
        b, g, red = get(bends, p[0]), get(rigids, p[1]), get(reducers, p[12])
        rows.append([i + 1, int(r[0]), int(r[1]), _rd(r[2], 1), _rd(r[3], 1), _rd(r[4], 1), _rd(_length(e), 1), _rd(r[5], 2), _rd(r[6], 2),
                     _rd(r[7], 1), _rd(r[30], 1), _rd(r[31], 1), _rd(r[32], 2), _rd(r[8], 2), _rd(r[9], 1), _rd(r[10], 1), _rd(r[18], 2),
                     _rd(r[35], 2) if len(r) > 35 else None, mats[i] if len(mats) == len(els) else None,
                     _rd(b[0], 1) if b else None, f"{_rd(red[0], 1)} x {_rd(red[1], 2)}" if red and len(red) > 1 else None,
                     f"{RIGID_TYPES.get(int(g[1]), int(g[1]))} {_rd(g[0], 2)} {F}" if g and len(g) > 1 else None,
                     "O" if p[3] else None, "O" if p[4] else None, "O" if p[5] else None, "O" if p[10] else None, e.get("name") or None])
    _sheet(wb, "요소", ["순번", "From", "To", f"DX ({L})", f"DY ({L})", f"DZ ({L})", f"길이 ({L})", f"외경 ({L})", f"두께 ({L})",
                        f"단열 두께 ({L})", "단열 밀도", f"유체 밀도 ({D})", "밀 공차 (%)", f"부식 여유 ({L})", f"T1 ({T})", f"T2 ({T})",
                        f"P1 ({P})", f"수압 ({P})", "재료 번호", f"엘보 반경 ({L})", "리듀서 끝 (외경 x 두께)", "Rigid",
                        "지지", "강제 변위", "집중 하중", "SIF", "요소 이름"], rows)

    _sheet(wb, "단면", [f"외경 ({L})", f"두께 ({L})", "Schedule", "요소 수", f"길이 합 ({L})", "길이 비중 (%)"],
           [[x["od"], x["wall"], x["sch"] or None, x["count"], x["length"], x["share"]] for x in s["sections"]])

    _sheet(wb, "지지", ["절점", "종류", "종류 코드", f"강성 ({U['stif']})", f"틈새 ({L})", "마찰계수", "Cnode", "방향 X", "방향 Y", "방향 Z"],
           [[int(v[0]), RESTRAINT_TYPES.get(int(v[1]), f"코드 {int(v[1])}"), int(v[1]), "강체" if v[2] >= 1e11 else _rd(v[2], 1),
             _rd(v[3], 2) or None, _rd(v[4], 3), int(v[5]) if v[5] else None] + [_rd(x, 3) for x in (v[6:9] if len(v) > 8 else [None] * 3)]
            for v in parsed["restraints"]])

    note = [["옛 형식 CII 라 이 구역은 읽지 않았습니다."]] if not ex.get("ok") else []
    drows = []
    for n in ex.get("disp") or []:
        for k in range(9):
            v = n[1 + 6 * k:7 + 6 * k]
            if len(v) == 6 and not all(abs(x - FREE) < 0.01 for x in v):
                drows.append([int(n[0]), k + 1] + [None if abs(x - FREE) < 0.01 else _rd(x, 3) for x in v])
    _sheet(wb, "강제 변위", ["절점", "벡터", f"DX ({L})", f"DY ({L})", f"DZ ({L})", "RX (deg)", "RY (deg)", "RZ (deg)"], note or drows)
    frows = []
    for n in ex.get("forc") or []:
        for k in range(9):
            v = n[1 + 6 * k:7 + 6 * k]
            if len(v) == 6 and any(abs(x) > 0 for x in v):
                frows.append([int(n[0]), k + 1] + [_rd(x, 2) for x in v])
    _sheet(wb, "집중 하중", ["절점", "벡터", f"FX ({F})", f"FY ({F})", f"FZ ({F})", f"MX ({M})", f"MY ({M})", f"MZ ({M})"], note or frows)
    _sheet(wb, "등분포 하중", ["벡터", "X", "Y", "Z", "단위"],
           note or [[u["vector"], u["x"], u["y"], u["z"], u["unit"]] for u in s["loads"]["uniform"]])

    by_from: Dict[int, List[int]] = defaultdict(list)
    for i, e in enumerate(els):
        by_from[int(e["r"][0])].append(i)
    brows = []
    for i, e in enumerate(els):
        b = get(bends, e["ptr"][0])
        if not b:
            continue
        pts = []
        for j in range(3):
            if len(b) > 3 + 2 * j and b[3 + 2 * j]:
                ang = b[2 + 2 * j]
                pts.append(f"{'M(중간)' if abs(ang + 2.0202) < 0.01 else _rd(ang, 2)} @ {int(b[3 + 2 * j])}")
        od = e["r"][5] or 1.0
        brows.append([int(e["r"][0]), int(e["r"][1]), _rd(b[0], 1), _rd(b[0] / od, 3), _bend_angle(els, i, by_from),
                      BEND_TYPES.get(int(b[1]), int(b[1])) if len(b) > 1 else None, ", ".join(pts),
                      (int(b[8]) or None) if len(b) > 8 else None, _rd(b[9], 2) if len(b) > 9 else None, (_rd(b[11], 3) or None) if len(b) > 11 else None])
    _sheet(wb, "엘보", ["From", "To", f"반경 ({L})", "반경/외경", "꺾임각 (deg, 계산)", "종류", "각도 @ 절점", "Miter 수", f"피팅 두께 ({L})", "유연도 K"], brows)

    grows = []
    for e in els:
        g = get(rigids, e["ptr"][1])
        if g:
            code = int(g[1]) if len(g) > 1 else 0
            grows.append([int(e["r"][0]), int(e["r"][1]), _rd(_length(e), 1), _rd(g[0], 2), RIGID_TYPES.get(code, code), code])
    _sheet(wb, "Rigid", ["From", "To", f"길이 ({L})", f"무게 ({F})", "종류", "종류 코드"], grows)

    rrows = []
    for e in els:
        q = get(reducers, e["ptr"][12])
        if q:
            rrows.append([int(e["r"][0]), int(e["r"][1]), _rd(_length(e), 1), _rd(e["r"][5], 2), _rd(e["r"][6], 2),
                          _rd(q[0], 2), _rd(q[1], 2) if len(q) > 1 else None, (_rd(q[2], 2) or None) if len(q) > 2 else None])
    _sheet(wb, "리듀서", ["From", "To", f"길이 ({L})", f"From 외경 ({L})", f"From 두께 ({L})", f"To 외경 ({L})", f"To 두께 ({L})", "경사각 Alpha (deg)"], rrows)

    _sheet(wb, "Tee (SIF)", ["절점", "종류", "종류 코드", "ii (사용자)", "io (사용자)", f"패드 두께 ({L})"],
           note or [[int(h[0]), SIF_TYPES.get(int(h[1]), int(h[1])), int(h[1]), _rd(h[2], 3) or None, _rd(h[3], 3) or None, _rd(h[6], 2) or None]
                    for h in ex.get("sif") or []])

    code = ([["지지 종류", k, v] for k, v in sorted(RESTRAINT_TYPES.items())] + [["Rigid 종류", k, v] for k, v in RIGID_TYPES.items()]
            + [["Tee 종류", k, v] for k, v in SIF_TYPES.items()] + [["엘보 종류", k, v] for k, v in BEND_TYPES.items()])
    _sheet(wb, "코드표", ["구분", "코드", "의미"], code)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
