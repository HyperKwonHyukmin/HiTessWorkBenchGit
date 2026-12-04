"""Model Builder 알려진 입력 문제 검사(MB 개선 순환 4단계).

계획: docs/plans/2026-12-04-mb-improvement-loop-plan.md 4단계.
엔진이 만든 최종 모델 JSON 에서 본체(가장 큰 연결 그룹)와 떨어져 떠 있는 그룹을 찾고,
전체 회귀에서 '입력 문제'로 확정한 규칙에 걸리면 현업에게 보일 안내를 만든다.

- 떠 있는 그룹 계산은 scripts/mb_engine_regress/regress.py model_metrics 와 같다. 한쪽을 바꾸면 다른 쪽도.
- 안내 문구의 원본은 MB 변환 점수판 문제 대장(scripts/mb_engine_regress/problems.json)의 notice 다.
  문구를 고치면 점수판과 여기를 같이 고친다(RULES 의 problem 이 문제 대장 id).
- 입력 CSV 만으로는 판정할 수 없다(엔진이 이은 결과를 봐야 한다). 그래서 실행 뒤 최종 모델로 본다.
"""
from __future__ import annotations

import json
import logging

import numpy as np

logger = logging.getLogger(__name__)

FAR_MM = 1000.0        # 본체에서 이보다 멀면 엔진이 이을 거리가 아니다(회귀 GAP_BUCKETS 의 '>1000')
MAX_SAMPLES = 3        # 안내마다 보일 위치 예시 수
_CHUNK_CELLS = 1_000_000   # 거리 계산 한 번에 다룰 (점 x 선분) 수 — 큰 모델에서 메모리를 묶어 둔다
_MAX_CELLS = 300_000_000  # 전체 (떠 있는 점 x 본체 선분) 수가 이보다 크면 검사를 건너뛴다(실행 완료를 늦추지 않게).
                          # 2026-12-04 회귀 213모델 최대 770만(0.7초) — 그 약 40배, 30초 안팎


class CheckTooLarge(Exception):
    """모델이 너무 커서 안내 검사를 건너뛴다."""

RULES: dict[str, dict] = {
    "stru_far": {
        "problem": "떠 있음:구조:>1000",
        "title": "본체에서 1 m 넘게 떨어진 구조",
        "notice": "구조 부재 일부가 본체에서 1 m 넘게 떨어져 있어 해석 모델에서 따로 떠 있습니다. "
                  "그 부재의 좌표와 소속(블록, 구조 번호)이 맞는지 확인해 주세요.",
    },
    "pipe_far": {
        "problem": "떠 있음:배관:>1000",
        "title": "본체에서 1 m 넘게 떨어진 배관",
        "notice": "배관 일부가 본체에서 1 m 넘게 떨어져 있어 받침 없이 떠 있습니다. "
                  "그 배관 줄의 좌표와, 받침(U-bolt) 행이 빠지지 않았는지 확인해 주세요.",
    },
    "pipe_no_ubolt": {
        "problem": "떠 있음:배관:U볼트없음",
        "title": "받침(U-bolt) 없는 배관",
        "notice": "배관 일부에 받침(U-bolt)이 없어 해석 모델에서 배관이 떠 있습니다. "
                  "그 배관 줄을 받치는 U-bolt 행이 CSV 에 들어 있는지 확인해 주세요.",
    },
    "no_ubolt_at_all": {
        "problem": "떠 있음:배관:U볼트없음",
        "title": "모델 전체에 받침(U-bolt) 연결 없음",
        "notice": "모델 전체에 배관 받침(U-bolt) 연결이 하나도 없어 배관이 구조에 붙지 않았습니다. "
                  "배관 CSV 에 U-bolt 행이 들어 있는지 확인해 주세요.",
    },
}


def _seg_dist(P: np.ndarray, A: np.ndarray, B: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """점들 P 에서 선분들 A-B 까지 가장 가까운 거리와 그 선분 번호(regress.seg_dist, 묶음 크기만 다름)."""
    AB = B - A
    L2 = np.maximum((AB * AB).sum(1), 1e-9)
    best = np.full(len(P), 1e18)
    arg = np.zeros(len(P), dtype=int)
    step = max(1, min(256, _CHUNK_CELLS // max(len(A), 1)))
    for i in range(0, len(P), step):
        p = P[i:i + step][:, None, :]
        t = np.clip(((p - A[None]) * AB[None]).sum(2) / L2[None], 0, 1)
        d = np.linalg.norm(p - (A[None] + t[..., None] * AB[None]), axis=2)
        j = d.argmin(1)
        best[i:i + step] = d[np.arange(len(j)), j]
        arg[i:i + step] = j
    return best, arg


def floating_groups(model: dict) -> list[dict]:
    """본체가 아닌 연결 그룹마다 종류, 본체까지 간격, U-bolt 연결 여부, 가장 가까운 점."""
    groups = sorted((model.get("connectivity") or {}).get("groups") or [], key=lambda g: -g.get("elementCount", 0))
    if len(groups) < 2:
        return []
    P = {n["id"]: np.array([n["x"], n["y"], n["z"]], float) for n in model.get("nodes") or []}
    el = {e["id"]: e for e in model.get("elements") or []}
    ubolt_nodes: set = set()
    for r in model.get("rigids") or []:
        if str(r.get("remark") or "").upper().startswith("UBOLT"):
            ubolt_nodes.add(r.get("independentNode"))
            ubolt_nodes.update(r.get("dependentNodes") or [])

    main = [el[e] for e in groups[0].get("elementIds") or [] if e in el]
    main = [e for e in main if e["startNode"] in P and e["endNode"] in P]
    if not main:
        return []
    A = np.array([P[e["startNode"]] for e in main])
    B = np.array([P[e["endNode"]] for e in main])

    cells = len(A) * sum(len(g.get("nodeIds") or []) for g in groups[1:])
    if cells > _MAX_CELLS:
        raise CheckTooLarge(f"떠 있는 점 x 본체 선분 = {cells:,}")

    out = []
    for g in groups[1:]:
        eids = [e for e in g.get("elementIds") or [] if e in el]
        nids = [n for n in g.get("nodeIds") or [] if n in P]
        if not eids or not nids:
            continue
        cats = {el[e].get("category") for e in eids}
        cat = "pipe" if "Pipe" in cats and "Structure" not in cats else \
              "structure" if "Structure" in cats and "Pipe" not in cats else "mixed"
        d, _ = _seg_dist(np.array([P[n] for n in nids]), A, B)
        k = int(d.argmin())
        out.append({
            "cat": cat,
            "elements": len(eids),
            "gap": float(d[k]),            # 판정용 실수값(반올림 전) — 1000.4 mm 도 '1 m 넘음'
            "gapMm": round(float(d[k])),
            "at": [round(v) for v in P[nids[k]].tolist()],
            "hasUbolt": any(n in ubolt_nodes for n in nids),
            "source": (el[eids[0]].get("sourceName") or "").strip() or None,
        })
    return out


def _issue(rule: str, items: list[dict]) -> dict:
    spec = RULES[rule]
    items = sorted(items, key=lambda x: -x["gap"]) if rule in ("stru_far", "pipe_far") else \
        sorted(items, key=lambda x: -x["elements"])
    return {
        "rule": rule,
        "problem": spec["problem"],
        "title": spec["title"],
        "notice": spec["notice"],
        "count": len(items),
        "samples": [{k: x[k] for k in ("at", "gapMm", "elements", "source")} for x in items[:MAX_SAMPLES]],
    }


def check_model(model: dict) -> list[dict]:
    """최종 모델 dict → 알려진 입력 문제 안내 목록(걸린 것이 없으면 빈 목록).

    그룹 하나는 안내 하나에만 넣는다: 1 m 넘게 떨어졌으면 '떨어짐', 아니면 배관이면서 U-bolt 가 없을 때 'U-bolt 없음'.
    엔진이 U-bolt 행을 붙일 곳을 못 찾아 뺐으면(removedUnsupportedUbolts, 진단 UBOLT_UNSUPPORTED_REMOVED)
    엔진 쪽일 수 있어 U-bolt 안내를 하지 않는다(문제 대장 rule).
    """
    fl = floating_groups(model)
    elements = model.get("elements") or []
    has_pipe = any(e.get("category") == "Pipe" for e in elements)
    ubolt_rigids = sum(1 for r in model.get("rigids") or [] if str(r.get("remark") or "").upper().startswith("UBOLT"))
    removed = model.get("removedUnsupportedUbolts") or []
    unresolved = ((model.get("healthMetrics") or {}).get("issues") or {}).get("unresolvedUbolts") or 0
    engine_dropped_ubolt = bool(removed) or unresolved > 0
    no_ubolt_at_all = has_pipe and ubolt_rigids == 0 and not engine_dropped_ubolt

    buckets: dict[str, list[dict]] = {k: [] for k in RULES}
    far_ids: set[int] = set()
    for g in fl:
        if g["gap"] > FAR_MM and g["cat"] in ("structure", "pipe"):
            buckets["stru_far" if g["cat"] == "structure" else "pipe_far"].append(g)
            far_ids.add(id(g))
        elif g["cat"] != "structure" and not g["hasUbolt"] and not engine_dropped_ubolt and not no_ubolt_at_all:
            buckets["pipe_no_ubolt"].append(g)

    issues = []
    if no_ubolt_at_all:
        # U-bolt 가 0개여도 배관이 다른 방법으로 본체에 붙어 있으면 안내하지 않는다(회귀에서 5묶음이 그랬다).
        pipes = [g for g in fl if g["cat"] != "structure" and id(g) not in far_ids]   # 1 m 넘은 배관은 '떨어짐'에만
        if pipes:
            issues.append(_issue("no_ubolt_at_all", pipes))
    for rule in ("stru_far", "pipe_far", "pipe_no_ubolt"):
        if buckets[rule]:
            issues.append(_issue(rule, buckets[rule]))
    return issues


def check_final_model(json_path: str | None) -> list[dict] | None:
    """최종 모델 JSON 파일을 검사한다. 파일이 없거나 읽지 못하면 None(모델 생성은 그대로 성공으로 둔다)."""
    if not json_path:
        return None
    try:
        with open(json_path, encoding="utf-8") as fh:
            model = json.load(fh)
        return check_model(model)
    except CheckTooLarge as e:
        logger.info("[ModelBuilder] 입력 문제 검사 건너뜀(모델이 큼): %s — %s", json_path, e)
        return None
    except Exception:   # 안내는 덧붙임이라 실패해도 실행 결과를 막지 않는다
        logger.warning("[ModelBuilder] 입력 문제 검사 실패: %s", json_path, exc_info=True)
        return None
