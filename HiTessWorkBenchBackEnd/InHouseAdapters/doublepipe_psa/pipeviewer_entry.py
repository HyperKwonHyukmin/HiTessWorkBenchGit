# -*- coding: utf-8 -*-
"""PipeViewer3D(외부 연구원 소유) 를 WorkBench 서버에서 실행하는 진입점.

PSA 엔진과 같은 원칙: 뷰어 원본(InHouseProgram/DoublePipe/PipeViewer3D)은 고치지 않고 여기서 감싼다.
새 판이 오면 그 폴더를 통째로 덮어쓰면 된다. 원본 main() 을 그대로 부르므로 연구원이 main 흐름을
바꿔도 따라간다. 이 파일이 하는 일은 두 가지뿐이다.

1. 재질표 경로: 원본 load_material_func() 은 연구원 저장소 배치(HERE.parents[1]/Y2025-…/FuelLine_ASME_Code.py)를
   찾는다. WorkBench 에서는 PSA 엔진 폴더의 FuelLine_ASME_Code.py 를 쓴다(해석에 쓴 재료표와 같은 것).
2. 출력: 원본 build_html() 결과를 가로채 --out 경로에 저장한다. 원본이 쓰는 .html 파일은 OS 임시 폴더에
   두고 지운다. 회사 DRM 이 서버 디스크의 파일을 감싸도 백엔드가 읽는 것은 이 --out 파일이고,
   확장자를 .html 이 아닌 이름(.htmldata)으로 두어 감쌀 가능성을 줄인다.

호출(백엔드 services/doublepipe_viewer_service.py):
    python -u pipeviewer_entry.py --viewer-dir <PipeViewer3D> --engine-dir <엔진 폴더>
        --csv <입력 CSV> --results <작업 폴더> --out <저장 경로>
종료 코드는 원본을 따른다(0 성공, 2 입력 오류, 1 그 밖). 마지막 줄에 RESULT: <저장 경로>.
"""
import argparse
import ast
import shutil
import sys
import tempfile
from pathlib import Path


def _console_utf8():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except ValueError:
            pass


def _material_loader(asme_path):
    """엔진 FuelLine_ASME_Code.py 의 materialTest() 만 AST 로 꺼낸다(원본 load_material_func 와 같은 방식)."""
    def load():
        p = Path(asme_path)
        if not p.is_file():
            return None, None
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
            fn: list = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "materialTest"]
            if not fn:
                return None, None
            ns = {}
            exec(compile(ast.Module(body=fn, type_ignores=[]), str(p), "exec"), ns)  # type: ignore[arg-type]
            return ns["materialTest"], p
        except Exception:                                   # noqa: BLE001 — 원본처럼 물성 칸만 비우고 계속
            return None, None
    return load


def main(argv=None):
    _console_utf8()
    ap = argparse.ArgumentParser(description="PipeViewer3D WorkBench 진입점")
    ap.add_argument("--viewer-dir", required=True)
    ap.add_argument("--engine-dir", required=True)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    viewer_dir = Path(a.viewer_dir).resolve()
    if not (viewer_dir / "pipe3d_viewer.py").is_file():
        print(f"[오류] PipeViewer3D 를 찾을 수 없습니다: {viewer_dir}")
        return 2
    sys.path.insert(0, str(viewer_dir))
    import pipe3d_viewer as pv                              # noqa: E402 — 경로를 넣은 뒤 import

    asme = Path(a.engine_dir) / "FuelLine_ASME_Code.py"
    if hasattr(pv, "load_material_func"):
        pv.load_material_func = _material_loader(asme)
    if not asme.is_file():
        print(f"[경고] 재질표(FuelLine_ASME_Code.py)를 찾지 못해 물성 칸이 비어 표시됩니다: {asme}")

    captured = {}
    original_build_html = pv.build_html

    def build_html(model):
        html = original_build_html(model)
        captured["html"] = html
        return html

    pv.build_html = build_html

    tmp_dir = Path(tempfile.mkdtemp(prefix="pipeviewer_"))
    try:
        sys.argv = ["pipe3d_viewer.py", str(a.csv), "--results", str(a.results),
                    "-o", str(tmp_dir / "viewer.html")]
        rc = pv.main()
        rc = 0 if rc is None else int(rc)
        if rc != 0:
            return rc
        html = captured.get("html")
        if not html:
            print("[오류] 뷰어가 HTML 을 만들지 않았습니다.")
            return 1
        out = Path(a.out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(out.name + ".part")
        part.write_bytes(html.encode("utf-8"))
        part.replace(out)
        print(f"RESULT: {out}")
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
