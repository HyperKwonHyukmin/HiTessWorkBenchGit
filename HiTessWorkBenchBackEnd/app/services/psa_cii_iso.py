"""PSA 평가보고서 — CII 로 Line 별 배관 ISO 도면(시트 PNG, PDF) (2026-11-26).

견본 = 사용자 스크립트 32_PSA_Report_Automation/iso/iso_drawing.py(이중관 INP 용)의 시트 구성을 CII 에 옮겼다.
- 등각 투영(Z 위). CAESAR 수직축이 Y 인 CII 는 Z 가 위가 되게 돌린다(화면 ciiGeometry.js 와 같은 변환).
- 표기 노드(사용자 지시 2026-11-26): BEND(엘보 양끝과 중간점), EXPJT(신축이음 양끝), RESTRANT(지지), FORCMNT(집중 하중),
  SIF&TEES(Tee), REDUCERS(리듀서 양끝). 번호는 CAESAR 절점 번호(보고서 반력 표와 같은 번호). 지지는 CAESAR 지지 이름도 붙인다.
- 엘보: CAESAR 는 엘보 요소의 TO 절점을 두 직선의 교점(모서리)에 적는다 → 앞뒤 직선을 R·tan(θ/2) 만큼 줄이고 원호로 잇는다.
  TO 절점은 원호의 끝(먼 접점), BEND 자료의 각도 절점(0 = 시작점, M = 중간점)은 원호 위 그 각도 자리에 찍는다.
- 시트당 표기 노드 MAX_LABELS 개가 넘으면 배관 경로를 따라 나눈다(key plan). 좁은 곳에 몰리면 확대 상세도.
- pyplot 이 아니라 Figure 객체로 그린다(서버 여러 요청이 동시에 그려도 전역 상태를 나누지 않게). 선은 LineCollection 으로 한 번에.
- PDF 는 메모리에서 만든다(파일로 쓰면 회사 DRM 이 감싼다).
"""
from __future__ import annotations

import base64
import io
import math
from collections import Counter, defaultdict
from typing import Dict, List, Tuple

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Circle, Rectangle

from .psa_cii import RESTRAINT_TYPES, RIGID_TYPES

MAX_LABELS = 18      # 시트당 최대 표기 노드 수(견본과 같음)
FONT_NODE = 11       # 노드 번호 글자 크기(pt)
DRAW_DPI = 130       # 배치 계산 기준 해상도(라벨 크기를 픽셀로 잰다)
DETAIL_PX = 70       # 이 거리(픽셀) 안에 표기 노드 3개 이상 몰리면 상세도
INSET_W, INSET_H = 0.27, 0.30
A3 = (16.54, 11.69)  # A3 가로(인치)
COS30, SIN30 = math.cos(math.radians(30)), math.sin(math.radians(30))
PIPE_COLOR = "#1F3A7A"
VALVE_COLOR = "#1E8C45"
BEND_MID = -2.0202   # BEND 자료에서 'M'(중간점)을 뜻하는 각도 값

KIND = {  # 표기 종류 → (범례 이름, 마커, 색, 우선순위). 한 절점에 여럿이면 우선순위가 앞선 색으로 라벨을 쓴다.
    "ANCHOR": ("Anchor (ANC)", "X", "#C00000", 0),
    "VERT": ("Vertical support", "s", "#0070C0", 1),
    "LAT": ("Guide / line stop", "^", "#1E8C45", 2),
    "OTHER": ("Other restraint (rot., spring, snubber)", "D", "#7030A0", 3),
    "FORCE": ("Force / moment (FORCMNT)", "P", "#8B4513", 4),
    "EXPJT": ("Expansion joint end", "h", "#008B8B", 5),
    "TEE": ("Tee / SIF (SIF&TEES)", "*", "#B8860B", 6),
    "RED": ("Reducer end", "d", "#595959", 7),
    "BEND": ("Bend start / end", "o", "#E46C0A", 8),
    "BENDM": ("Bend mid point", "o", "#E46C0A", 9),
    "END": ("Free end", "o", "#7F7F7F", 10),
}
_SUPPORT_KINDS = ("ANCHOR", "VERT", "LAT", "OTHER")
_MARKER_SIZE = {"ANCHOR": 200, "VERT": 105, "LAT": 115, "OTHER": 85, "FORCE": 120, "EXPJT": 120, "TEE": 170,
                "RED": 90, "BEND": 50, "BENDM": 40, "END": 55}
_HOLLOW = {"BEND", "END"}


def _iso(p) -> np.ndarray:
    x, y, z = p
    return np.array([(x - y) * COS30, (x + y) * SIN30 + z])


def _iso_many(pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, float).reshape(-1, 3)
    return np.stack([(pts[:, 0] - pts[:, 1]) * COS30, (pts[:, 0] + pts[:, 1]) * SIN30 + pts[:, 2]], axis=1)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else v * 0


def _support_kind(code: int, vertical: str) -> Tuple[str, str]:
    """지지 종류 코드 → (표기 종류, CAESAR 짧은 이름)."""
    name = RESTRAINT_TYPES.get(code, f"#{code}")
    if code == 1:
        return "ANCHOR", name
    if code in (8, 9, 25, 26):  # GUI, LIM — 수평 방향 구속
        return "LAT", name
    if code in (5, 6, 7, 19, 20, 21, 22, 23, 24, 10, 11, 12, 54, 55, 56):  # 회전, 스너버, 스프링
        return "OTHER", name
    axis = name.lstrip("+-").replace("ROD", "").rstrip("2")
    if axis == vertical:
        return "VERT", name
    if axis in ("X", "Y", "Z"):
        return "LAT", name
    return "OTHER", name


def iso_model(parsed: dict) -> dict:
    """그리기 자료.

    nodes: {절점: 그림 좌표(Z 위, mm)}  — 엘보 TO 절점은 원호 끝, BEND 각도 절점은 원호 위 자리
    elements: [{f, t, kind('pipe'|'valve'|'rigid'), seg: (a, b) 줄인 직선, arc: [점…] 또는 None, extra: [그 요소에 딸린 BEND 절점]}]
    marks: {절점: {kinds: [...], text}}
    """
    zup = parsed.get("zup", 1)
    vertical = "Z" if zup else "Y"
    to_z = (lambda v: [v[0], v[1], v[2]]) if zup else (lambda v: [v[0], -v[2], v[1]])
    N = {int(k): np.array(to_z(v), float) for k, v in parsed["nodes"].items()}
    raw = [e for e in parsed["elements"] if int(e["r"][0]) in N and int(e["r"][1]) in N]
    els = []
    for e in raw:
        r, p = e["r"], e["ptr"]
        kind = "pipe"
        if p[1] and p[1] <= len(parsed["rigids"]):
            rg = parsed["rigids"][p[1] - 1]
            kind = "valve" if len(rg) > 1 and RIGID_TYPES.get(int(rg[1]), "") in ("Valve", "Flange Valve") else "rigid"
        els.append({"f": int(r[0]), "t": int(r[1]), "kind": kind, "ptr": p, "extra": [], "arc": None})
    by_from: Dict[int, List[int]] = defaultdict(list)
    for i, e in enumerate(els):
        by_from[e["f"]].append(i)
    trim_s = [0.0] * len(els)
    trim_e = [0.0] * len(els)
    pos = dict(N)  # 그림에 찍을 자리
    marks: Dict[int, dict] = defaultdict(lambda: {"kinds": [], "names": []})

    def mark(n: int, kind: str, name: str = "") -> None:
        if n not in pos:
            return
        m = marks[n]
        if kind not in m["kinds"]:
            m["kinds"].append(kind)
        if name and name not in m["names"]:
            m["names"].append(name)

    # 엘보: 원호와 BEND 절점(시작 0, 중간 M, 끝 = TO)
    bends = parsed.get("bends") or []
    for i, e in enumerate(els):
        bp = e["ptr"][0]
        if not bp or bp > len(bends):
            continue
        b = bends[bp - 1]
        R = b[0] if b else 0.0
        nxt = by_from.get(e["t"], [])
        j = i + 1 if (i + 1) in nxt else (nxt[0] if nxt else None)
        bend_nodes = [(b[2 + 2 * k], int(b[3 + 2 * k])) for k in range(3) if len(b) > 3 + 2 * k and b[3 + 2 * k]]
        mark(e["t"], "BEND")
        if R > 0 and j is not None:
            v1 = N[e["t"]] - N[e["f"]]
            v2 = N[els[j]["t"]] - N[els[j]["f"]]
            d1, d2 = _unit(v1), _unit(v2)
            th = math.acos(max(-1.0, min(1.0, float(d1 @ d2))))
            L = R * math.tan(th / 2) if 1e-3 < th < math.pi - 1e-3 else 0.0
            if L > 0 and L <= np.linalg.norm(v1) + 1e-6 and L <= np.linalg.norm(v2) + 1e-6:
                trim_e[i] = L
                trim_s[j] = max(trim_s[j], L)
                T1 = N[e["t"]] - d1 * L
                nvec = _unit(d2 - d1 * float(d1 @ d2))
                ctr = T1 + nvec * R
                arc_at = lambda t: ctr - nvec * R * math.cos(t * th) + d1 * R * math.sin(t * th)  # noqa: E731
                e["arc"] = np.array([arc_at(t) for t in np.linspace(0, 1, 13)])
                pos[e["t"]] = arc_at(1.0)  # TO 절점 = 원호 끝
                deg = math.degrees(th)
                for ang, nd in bend_nodes:
                    t = 0.5 if abs(ang - BEND_MID) < 0.01 else (ang / deg if deg > 1e-6 else 0.0)
                    t = min(max(t, 0.0), 1.0)
                    pos.setdefault(nd, arc_at(t))
                    if nd not in N:  # 원호 위에만 있는 절점이면 자리를 원호 위로
                        pos[nd] = arc_at(t)
                    e["extra"].append(nd)
                    mark(nd, "BENDM" if abs(t - 0.5) < 0.02 else "BEND")
                continue
        for _ang, nd in bend_nodes:  # 원호를 못 그리면 모서리에 찍는다
            pos.setdefault(nd, N[e["t"]])
            e["extra"].append(nd)
            mark(nd, "BEND")
    for i, e in enumerate(els):
        a, b = N[e["f"]], N[e["t"]]
        d = _unit(b - a)
        e["seg"] = (a + d * trim_s[i], b - d * trim_e[i])

    # 지지
    for v in parsed["restraints"]:
        k, nm = _support_kind(int(v[1]), vertical)
        mark(int(v[0]), k, nm)
    # 신축이음, 리듀서 양끝
    for e in els:
        if e["ptr"][2]:
            mark(e["f"], "EXPJT")
            mark(e["t"], "EXPJT")
        if e["ptr"][12]:
            mark(e["f"], "RED")
            mark(e["t"], "RED")
    ex = parsed.get("extras") or {}
    for v in ex.get("forc") or []:
        mark(int(v[0]), "FORCE")
    for h in ex.get("sif") or []:
        mark(int(h[0]), "TEE")
    deg_n: Counter = Counter()
    for e in els:
        deg_n[e["f"]] += 1
        deg_n[e["t"]] += 1
    for n, dg in deg_n.items():
        if dg == 1 and n not in marks:
            mark(n, "END")
    out_marks = {}
    for n, m in marks.items():
        kinds = sorted(m["kinds"], key=lambda k: KIND[k][3])
        out_marks[n] = {"kinds": kinds, "text": f"{n} {'/'.join(m['names'])}".strip()}
    return {"nodes": pos, "elements": els, "marks": out_marks, "vertical": vertical,
            "notes": {"forceRead": bool(ex.get("ok"))}}


def order_edges(edges: list) -> list:
    """배관 경로 순서(깊이 우선)로 간선 정렬 — 끝점(차수 1)에서 시작. edges = [(a, b, 꼬리표)] → [(a, b, 꼬리표)]"""
    adj: Dict[int, list] = defaultdict(list)
    for i, (a, b, _k) in enumerate(edges):
        adj[a].append((b, i))
        adj[b].append((a, i))
    used, order = set(), []
    starts = sorted(n for n in adj if len(adj[n]) == 1) or sorted(adj)
    for s in starts + sorted(adj):
        if all(i in used for _, i in adj[s]):
            continue
        stack = [s]
        while stack:
            n = stack[-1]
            nxt = [(m, i) for m, i in adj[n] if i not in used]
            if not nxt:
                stack.pop()
                continue
            m, i = nxt[0]
            used.add(i)
            order.append((n, m, edges[i][2]))
            stack.append(m)
    return order


def split_edges(order: list, marks: dict, max_labels: int = MAX_LABELS, extra=None) -> list:
    """경로 순서대로 간선을 모아 표기 노드가 max_labels 를 넘기 전에 끊는다 → [(간선들, 표기 노드 집합)].
    extra(꼬리표) = 그 간선에 딸린 다른 표기 절점(엘보 중간점 등)."""
    chunks, cur, labels = [], [], set()
    for a, b, k in order:
        nodes = {a, b} | set(extra(k) if extra else ())
        new = {n for n in nodes if n in marks} - labels
        if cur and len(labels | new) > max_labels:
            chunks.append((cur, labels))
            cur, labels = [], set()
            new = {n for n in nodes if n in marks}
        cur.append((a, b, k))
        labels |= new
    if cur:
        chunks.append((cur, labels))
    return chunks


# ── 그리기 도우미 ─────────────────────────────────────────
def _hits(pts, box, pad=0) -> int:
    if len(pts) == 0:
        return 0
    return int(((pts[:, 0] > box[0] - pad) & (pts[:, 0] < box[2] + pad) &
                (pts[:, 1] > box[1] - pad) & (pts[:, 1] < box[3] + pad)).sum())


def _place_labels(ax, fig, items, pipe_px, marker_px, obstacles=(), dists=(36, 58, 86, 120)):
    """탐욕 배치: 후보 위치 중 다른 라벨, 배관, 마커, 금지 영역과 겹침이 가장 적은 곳."""
    fig.canvas.draw()
    to_px = ax.transData.transform
    placed = list(obstacles)
    dirs = [(1, 1), (-1, 1), (1, -1), (-1, -1), (0, 1.3), (0, -1.3), (1.4, 0), (-1.4, 0)]
    for _node, xy, text, color in items:
        p = to_px(xy)
        w = len(text) * FONT_NODE * 0.62 * DRAW_DPI / 72 + 10
        h = FONT_NODE * 1.45 * DRAW_DPI / 72
        best = None
        for dist in dists:
            for dx, dy in dirs:
                cx, cy = p[0] + dx * dist, p[1] + dy * dist
                box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                cost = dist * 0.03
                for b in placed:
                    ox = max(0, min(box[2], b[2]) - max(box[0], b[0]))
                    oy = max(0, min(box[3], b[3]) - max(box[1], b[1]))
                    cost += ox * oy * 0.08
                cost += _hits(pipe_px, box) * 4 + _hits(marker_px, box, 6) * 30
                if best is None or cost < best[0]:
                    best = (cost, cx, cy, box)
        _, cx, cy, box = best
        placed.append(box)
        txy = ax.transData.inverted().transform((cx, cy))
        ax.annotate(text, xy=xy, xytext=txy, fontsize=FONT_NODE, fontweight="bold", color=color,
                    ha="center", va="center", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.22", fc="white", ec=color, lw=1.0),
                    arrowprops=dict(arrowstyle="-", color=color, lw=0.8, shrinkA=0, shrinkB=4))
    return placed


def _clusters(px, thr) -> list:
    n = len(px)
    parent = list(range(n))

    def f(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            if np.hypot(*(px[i] - px[j])) < thr:
                parent[f(i)] = f(j)
    g: Dict[int, list] = defaultdict(list)
    for i in range(n):
        g[f(i)].append(i)
    return list(g.values())


def _polylines(el: dict) -> List[np.ndarray]:
    """요소 하나의 그림 선(등각 2D): 줄인 직선 + 엘보 원호."""
    out = [_iso_many(np.array(el["seg"]))]
    if el["arc"] is not None:
        out.append(_iso_many(el["arc"]))
    return out


def _draw_pipes(ax, all_els, chunk_idx, lw=3.4):
    grey = [pl for e in all_els for pl in _polylines(e)]
    ax.add_collection(LineCollection(grey, colors="#D0D0D0", linewidths=lw * 0.55, capstyle="round", zorder=1))
    pipes, valves, rigids, pts = [], [], [], []
    for i in chunk_idx:
        e = all_els[i]
        pls = _polylines(e)
        (valves if e["kind"] == "valve" else rigids if e["kind"] == "rigid" else pipes).append(pls[0])
        pipes.extend(pls[1:])
        for pl in pls:
            for a, b in zip(pl[:-1], pl[1:]):
                for t in np.linspace(0, 1, 5):
                    pts.append(a * (1 - t) + b * t)
    if pipes:
        ax.add_collection(LineCollection(pipes, colors=PIPE_COLOR, linewidths=lw, capstyle="round", zorder=2))
    if valves:
        ax.add_collection(LineCollection(valves, colors=VALVE_COLOR, linewidths=lw * 2.0, capstyle="butt", zorder=3))
    if rigids:
        ax.add_collection(LineCollection(rigids, colors=VALVE_COLOR, linewidths=lw * 1.5, capstyle="butt", zorder=3))
    return np.array(pts) if pts else np.zeros((0, 2))


def _draw_markers(ax, ns, nodes, marks, scale=1.0):
    items = []
    for n in sorted(ns, key=lambda n: KIND[marks[n]["kinds"][0]][3]):
        kinds = marks[n]["kinds"]
        xy = _iso(nodes[n])
        for k in kinds:
            _, mk, col, pr = KIND[k]
            ax.scatter(*xy, marker=mk, s=_MARKER_SIZE[k] * scale, c="white" if k in _HOLLOW else col, edgecolors=col,
                       linewidths=1.6, zorder=5 - pr * 0.05)
        items.append((n, xy, marks[n]["text"], KIND[kinds[0]][2]))
    return items


def _fit(ax, lo, hi, pad, aspect):
    cx, cy = (lo + hi) / 2
    w, h = (hi - lo) + 2 * pad
    if w / h < aspect:
        w = h * aspect
    else:
        h = w / aspect
    ax.set_xlim(cx - w / 2, cx + w / 2)
    ax.set_ylim(cy - h / 2, cy + h / 2)


def _axis_triad(fig, rect=(0.015, 0.13, 0.10, 0.14)):
    axo = fig.add_axes(rect)
    axo.set_xlim(-1.3, 1.3)
    axo.set_ylim(-1.0, 1.4)
    axo.axis("off")
    axo.set_aspect("equal")
    for vec, lab in (((1, 0, 0), "+X"), ((0, 1, 0), "+Y"), ((0, 0, 1), "+Z")):
        d = _iso(np.array(vec, float))
        d = d / np.linalg.norm(d)
        axo.annotate("", xy=d, xytext=(0, 0), arrowprops=dict(arrowstyle="->", lw=1.6, color="#404040"))
        axo.text(*(d * 1.25), lab, ha="center", va="center", fontsize=10, fontweight="bold", color="#404040")


def _title_block(fig, meta: dict, drawing: str, sheet: str):
    tb = fig.add_axes((0.50, 0.015, 0.485, 0.075))
    tb.set_xlim(0, 1)
    tb.set_ylim(0, 1)
    tb.axis("off")
    tb.add_patch(Rectangle((0, 0), 1, 1, fill=False, lw=1.2, ec="#1F3A7A"))
    for xv in (0.56, 0.80):
        tb.plot([xv, xv], [0, 1], color="#1F3A7A", lw=0.8)
    tb.plot([0, 1], [0.5, 0.5], color="#1F3A7A", lw=0.8)
    cells = [(0.01, 0.75, "MODEL (CII)"), (0.01, 0.25, "DRAWING"), (0.57, 0.75, "SCALE / PROJECTION"),
             (0.57, 0.25, "VERTICAL AXIS (CII)"), (0.81, 0.75, "SHEET"), (0.81, 0.25, "LINE")]
    vals = [meta["model"], drawing, "N.T.S. / Isometric (Z up)", meta["vertical"], sheet, meta["line"]]
    for (x, y, lab), v in zip(cells, vals):
        tb.text(x, y + 0.12, lab, fontsize=7, color="#808080", va="center")
        tb.text(x, y - 0.08, v, fontsize=9, fontweight="bold", color="#202020", va="center", clip_on=True)


def _new_fig() -> Figure:
    fig = Figure(figsize=A3, dpi=DRAW_DPI)
    FigureCanvasAgg(fig)
    return fig


def _legend(fig):
    handles = []
    for k, (lab, mk, col, _p) in KIND.items():
        handles.append(Line2D([], [], marker=mk, ls="", ms=12 if k in ("ANCHOR", "TEE") else 9,
                              mfc="white" if k in _HOLLOW else col, mec=col, mew=1.6, label=lab))
    handles.append(Line2D([], [], color=PIPE_COLOR, lw=4, label="This sheet"))
    handles.append(Line2D([], [], color=VALVE_COLOR, lw=7, label="Valve / flange (rigid)"))
    handles.append(Line2D([], [], color="#D0D0D0", lw=3, label="Other sheets"))
    fig.legend(handles=handles, loc="upper right", bbox_to_anchor=(0.985, 0.985), ncol=4, fontsize=8.5,
               frameon=True, edgecolor="#B4BCCB", handletextpad=0.4, columnspacing=1.0)


def draw_sheet(m: dict, meta: dict, chunk, labels, sheet_no: int, sheet_total: int) -> Figure:
    nodes, marks, els = m["nodes"], m["marks"], m["elements"]
    chunk_idx = [k for _a, _b, k in chunk]
    fig = _new_fig()
    main_rect = (0.03, 0.12, 0.94, 0.75)
    ax = fig.add_axes(main_rect)
    ax.set_aspect("equal")
    ax.axis("off")
    aspect = main_rect[2] * A3[0] / (main_rect[3] * A3[1])
    pts = np.concatenate([pl for i in chunk_idx for pl in _polylines(els[i])] + [_iso_many(np.array([nodes[n] for n in labels]))]
                         if labels else [pl for i in chunk_idx for pl in _polylines(els[i])])
    lo, hi = pts.min(0), pts.max(0)
    _fit(ax, lo, hi, 0.12 * max(max(hi - lo), 1.0) + 300, aspect)

    pipe_pts = _draw_pipes(ax, els, chunk_idx)
    items = _draw_markers(ax, labels, nodes, marks)
    fig.canvas.draw()
    to_px = ax.transData.transform
    pipe_px = to_px(pipe_pts) if len(pipe_pts) else np.zeros((0, 2))
    item_px = to_px(np.array([it[1] for it in items])) if items else np.zeros((0, 2))

    groups = sorted([g for g in _clusters(item_px, DETAIL_PX) if len(g) >= 3], key=len, reverse=True)
    fig_w, fig_h = fig.canvas.get_width_height()
    cands = [(0.12, 0.13), (0.03, 0.55), (0.36, 0.55), (0.70, 0.52), (0.70, 0.13), (0.40, 0.13), (0.03, 0.30)]
    used_rects, obstacles, detail_idx = [], [], set()
    for gi, g in enumerate(groups[:3]):
        letter = "ABC"[gi]
        best = None
        for fx, fy in cands:
            box = (fx * fig_w, fy * fig_h, (fx + INSET_W) * fig_w, (fy + INSET_H) * fig_h)
            if any(not (box[2] < r[0] or box[0] > r[2] or box[3] < r[1] or box[1] > r[3]) for r in used_rects):
                continue
            cost = _hits(pipe_px, box) * 3 + _hits(item_px, box, 40) * 40
            gc = item_px[g].mean(0)
            cost += 0.002 * np.hypot(gc[0] - (box[0] + box[2]) / 2, gc[1] - (box[1] + box[3]) / 2)
            if best is None or cost < best[0]:
                best = (cost, fx, fy, box)
        if best is None:
            continue
        _, fx, fy, box = best
        used_rects.append(box)
        obstacles.append(box)
        detail_idx |= set(g)
        gpx = item_px[g]
        c = ax.transData.inverted().transform(gpx.mean(0))
        r_px = max(np.hypot(*(gpx - gpx.mean(0)).T).max() + 28, 34)
        r_data = r_px * (ax.get_xlim()[1] - ax.get_xlim()[0]) / ax.bbox.width
        ax.add_patch(Circle(c, r_data, fill=False, ls="--", lw=1.4, ec="#404040", zorder=7))
        ax.annotate(f"DETAIL {letter}", xy=(c[0], c[1] + r_data), xytext=(c[0], c[1] + r_data * 1.9),
                    fontsize=12, fontweight="bold", ha="center", color="#404040", zorder=7,
                    arrowprops=dict(arrowstyle="-", color="#404040", lw=1))
        cpx = gpx.mean(0)
        obstacles.append((cpx[0] - r_px, cpx[1] - r_px, cpx[0] + r_px, cpx[1] + r_px * 2.2))
        ia = fig.add_axes((fx, fy, INSET_W, INSET_H))
        ia.set_aspect("equal")
        ia.set_xticks([])
        ia.set_yticks([])
        ia.set_facecolor("white")
        for sp in ia.spines.values():
            sp.set_edgecolor("#404040")
            sp.set_linewidth(1.3)
        gnodes = [items[i][0] for i in g]
        gp = np.array([_iso(nodes[n]) for n in gnodes])
        glo, ghi = gp.min(0), gp.max(0)
        _fit(ia, glo, ghi, 0.3 * max(max(ghi - glo), 40) + 25, INSET_W * fig_w / (INSET_H * fig_h))
        ipipe = _draw_pipes(ia, els, chunk_idx, lw=4.5)
        iitems = _draw_markers(ia, gnodes, nodes, marks, scale=1.25)
        fig.canvas.draw()
        ipx = ia.transData.transform(ipipe) if len(ipipe) else np.zeros((0, 2))
        impx = ia.transData.transform(np.array([it[1] for it in iitems]))
        _place_labels(ia, fig, iitems, ipx, impx, dists=(32, 52, 76))
        ia.set_title(f"DETAIL {letter}  (enlarged, N.T.S.)", fontsize=11, fontweight="bold", color="#404040", loc="left")

    main_items = [it for i, it in enumerate(items) if i not in detail_idx]
    _place_labels(ax, fig, main_items, pipe_px, item_px, obstacles=obstacles)
    _axis_triad(fig)
    title = f"{meta['line']} - ISO {sheet_no}" if sheet_total > 1 else f"{meta['line']} - ISO"
    fig.text(0.03, 0.955, title, fontsize=20, fontweight="bold", color="#1F3A7A")
    cnt = Counter(marks[n]["kinds"][0] for n in labels)
    sup = sum(cnt[k] for k in _SUPPORT_KINDS)
    fig.text(0.03, 0.93, f"{meta['model']}  |  {len(labels)} annotated nodes ({sup} supports)", fontsize=11, color="#595959")
    _legend(fig)
    _title_block(fig, meta, f"Piping ISO - {title}", f"{sheet_no} / {sheet_total}")
    fig.text(0.03, 0.03, "Node numbers are CAESAR II node numbers (same as the restraint tables). Supports show the CAESAR II\n"
                         "restraint names. Bend: start, mid (M) and end (TO node) points on the arc.",
             fontsize=9, color="#595959")
    return fig


def _dense(pts_px: np.ndarray, step: float = 8.0) -> np.ndarray:
    """픽셀 꺾은선을 step 간격 점들로 채운다(긴 직선도 가운데가 비지 않게 — 겹침 검사용)."""
    out = [pts_px[:1]]
    for a, b in zip(pts_px[:-1], pts_px[1:]):
        n = max(1, int(np.hypot(*(b - a)) // step))
        out.append(a + (b - a) * (np.arange(1, n + 1)[:, None] / n))
    return np.concatenate(out)


def _seg_cross(s, t) -> bool:
    """두 선분이 서로 엇갈리는지(끝점 공유는 엇갈림 아님)."""
    (a, b), (c, d) = s, t
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2 = orient(c, d, a), orient(c, d, b)
    d3, d4 = orient(a, b, c), orient(a, b, d)
    return d1 * d2 < 0 and d3 * d4 < 0


def _seg_box(s, box) -> bool:
    """선분이 상자 안을 지나는지(선분 위 점 12개로 본다)."""
    (a, b) = s
    for t in np.linspace(0.08, 0.92, 12):
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        if box[0] < x < box[2] and box[1] < y < box[3]:
            return True
    return False


def _keyplan_labels(ax, fig, chunk_pls, colors):
    """key plan 의 'ISO n' 이름표를 서로 겹치지 않게 놓는다(2026-11-26 사용자 지적: 몰린 곳에서 다 겹침).
    1) 앵커 = 그 시트 배관 위에서 다른 시트 배관과 가장 떨어진 점(지시선이 어느 시트를 가리키는지 헷갈리지 않게), 같으면 가운데 쪽.
    2) 이름표 = 앵커 둘레 16방향, 거리를 늘려 가며 이미 놓은 이름표와 겹치지 않고 배관을 덜 덮는 곳. 지시선은 시트 색."""
    fig.canvas.draw()
    to_px = ax.transData.transform
    dense = [_dense(np.concatenate([to_px(pl) for pl in pls])) if pls else np.zeros((0, 2)) for pls in chunk_pls]
    owner = np.concatenate([np.full(len(d), i) for i, d in enumerate(dense)]) if dense else np.zeros(0)
    allpx = np.concatenate(dense) if dense else np.zeros((0, 2))
    bb = ax.bbox
    fs = 13
    h = fs * 1.75 * DRAW_DPI / 72
    angles = np.radians(np.arange(0, 360, 22.5) + 45)
    fw, fh = fig.bbox.width, fig.bbox.height
    triad = (0.0, 0.13 * fh, 0.125 * fw, 0.28 * fh)  # 왼쪽 아래 축 표시(_axis_triad 기본 자리)도 피한다
    placed, leaders = [triad], []
    for i, d in enumerate(dense):
        if not len(d):
            continue
        others = allpx[owner != i]
        if len(others):
            near = np.array([np.min(np.hypot(*(others - p).T)) for p in d])
        else:
            near = np.full(len(d), 1e3)
        s = np.linspace(0, 1, len(d))
        score = np.minimum(near, 90) + 25 * (1 - 2 * np.abs(s - 0.5))
        p = d[int(np.argmax(score))]
        text = f"ISO {i + 1}"
        w = len(text) * fs * 0.66 * DRAW_DPI / 72 + 16
        best = (math.inf, p[0], p[1], (p[0], p[1], p[0], p[1]))
        for dist in (34, 56, 82, 112, 150, 195, 250, 320):
            for a in angles:
                cx, cy = p[0] + math.cos(a) * dist * 1.25, p[1] + math.sin(a) * dist
                box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                cost = dist * 0.05
                if box[0] < bb.x0 or box[2] > bb.x1 or box[1] < bb.y0 or box[3] > bb.y1:
                    cost += 1e5
                for b in placed:
                    ox = max(0, min(box[2], b[2]) - max(box[0], b[0]) + 6)
                    oy = max(0, min(box[3], b[3]) - max(box[1], b[1]) + 6)
                    if ox > 0 and oy > 0:
                        cost += 1e4 + ox * oy
                cost += _hits(allpx, box, 4) * 2.5
                # 지시선이 다른 이름표를 지나거나 다른 지시선과 엇갈리면 읽기 어렵다
                seg = (p, (cx, cy))
                cost += sum(400 for b in placed if _seg_box(seg, b))
                cost += sum(60 for q in leaders if _seg_cross(seg, q))
                if cost < best[0]:
                    best = (cost, cx, cy, box)
            if best[0] < 1e4 and best[0] < dist * 0.05 + 3:
                break  # 이 거리에서 깨끗한 자리를 찾으면 더 멀리 가지 않는다
        _, cx, cy, box = best
        placed.append(box)
        leaders.append((p, (cx, cy)))
        inv = ax.transData.inverted().transform
        ax.plot(*inv(p), marker="o", ms=5, color=colors[i], zorder=6)
        ax.annotate(text, xy=inv(p), xytext=inv((cx, cy)), fontsize=fs, fontweight="bold", color=colors[i],
                    ha="center", va="center", zorder=7,
                    bbox=dict(boxstyle="round,pad=0.3", fc="white", ec=colors[i], lw=1.5),
                    arrowprops=dict(arrowstyle="-", color=colors[i], lw=1.1, shrinkA=0, shrinkB=3))


def draw_keyplan(m: dict, meta: dict, chunks) -> Figure:
    els = m["elements"]
    fig = _new_fig()
    ax = fig.add_axes((0.03, 0.12, 0.94, 0.78))
    ax.set_aspect("equal")
    ax.axis("off")
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
    allp, chunk_pls, colors = [], [], []
    for i, (chunk, _labels) in enumerate(chunks):
        col = palette[i % len(palette)]
        pls = [pl for _a, _b, k in chunk for pl in _polylines(els[k])]
        ax.add_collection(LineCollection(pls, colors=col, linewidths=3.2, capstyle="round"))
        chunk_pls.append(pls)
        colors.append(col)
        if pls:
            allp.append(np.concatenate(pls))
    pts = np.concatenate(allp)
    lo, hi = pts.min(0), pts.max(0)
    # 이름표를 배관 밖으로 끌어낼 자리를 두려고 여백을 넉넉히(5% → 12%)
    _fit(ax, lo, hi, 0.12 * max(max(hi - lo), 1.0), 0.94 * A3[0] / (0.78 * A3[1]))
    _keyplan_labels(ax, fig, chunk_pls, colors)
    _axis_triad(fig)
    fig.text(0.03, 0.955, f"{meta['line']} - key plan", fontsize=20, fontweight="bold", color="#1F3A7A")
    fig.text(0.03, 0.93, f"{meta['model']}  |  {len(chunks)} sheets, max. {MAX_LABELS} annotated nodes per sheet",
             fontsize=11, color="#595959")
    _title_block(fig, meta, f"Piping ISO - {meta['line']} - key plan", f"0 / {len(chunks)}")
    return fig


def iso_figures(parsed: dict, line: str, model_name: str):
    """시트 Figure 를 차례로 내놓는다(key plan 이 먼저, 시트가 하나뿐이면 key plan 없음). → (제목, Figure) 생성기."""
    m = iso_model(parsed)
    meta = {"line": line or model_name, "model": model_name, "vertical": m["vertical"]}
    edges = [(e["f"], e["t"], i) for i, e in enumerate(m["elements"])]
    chunks = split_edges(order_edges(edges), m["marks"], extra=lambda k: m["elements"][k]["extra"])
    if len(chunks) > 1:
        yield f"{meta['line']} - key plan", draw_keyplan(m, meta, chunks)
    for i, (chunk, labels) in enumerate(chunks, start=1):
        yield (f"{meta['line']} - ISO {i}" if len(chunks) > 1 else f"{meta['line']} - ISO"), draw_sheet(m, meta, chunk, labels, i, len(chunks))


def iso_render(parsed: dict, line: str, model_name: str, dpi: int = 80) -> Tuple[List[dict], bytes]:
    """한 번 그려 화면 미리보기 PNG(base64) [{title, png}] 와 PDF(A3 가로, 벡터)를 함께 만든다(시트가 많으면 수십 초라 두 번 그리지 않게)."""
    pages: List[dict] = []
    bio_pdf = io.BytesIO()
    with PdfPages(bio_pdf) as pdf:
        for title, fig in iso_figures(parsed, line, model_name):
            bio = io.BytesIO()
            fig.savefig(bio, format="png", dpi=dpi)
            pages.append({"title": title, "png": base64.b64encode(bio.getvalue()).decode("ascii")})
            pdf.savefig(fig)
    return pages, bio_pdf.getvalue()


def merge_iso_pdfs(parts: List[Tuple[str, List[str], bytes]]) -> bytes:
    """Line 별 ISO PDF 를 하나로 잇는다. parts = [(Line 이름, 시트 제목들, pdf)] → 책갈피 = Line(1단), 시트(2단).
    PyMuPDF 를 쓴다(requirements 에 이미 있음)."""
    import fitz  # PyMuPDF
    out = fitz.open()
    toc = []
    for line, titles, pdf in parts:
        src = fitz.open(stream=pdf, filetype="pdf")
        start = out.page_count
        out.insert_pdf(src)
        toc.append([1, line, start + 1])
        for i, t in enumerate(titles[:src.page_count]):
            toc.append([2, t, start + i + 1])
        src.close()
    if not out.page_count:
        raise ValueError("이을 ISO PDF 가 없습니다.")
    out.set_toc(toc)
    data = out.tobytes(garbage=3, deflate=True)
    out.close()
    return data
