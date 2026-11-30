"""편집 산출물(edited/) 중 '편집 모델 JSON' 고르기 — 엔진 기록 파일(00_Review.json 등)을 모델로 잡지 않는다.

2026-11-26: 엔진이 편집 적용 때 edited/00_Review.json 을 모델 JSON 보다 늦게 써서, 수정 시각 순으로 고르던
detect_edited_artifacts 가 검토 파일을 편집 모델로 돌려줬다. WorkBench 판정이 편집 모델을 못 읽어 Studio 에서 고친
분리 그룹 등이 3단계에서도 원본 기준으로 남아 보였다.
"""
import os
import time

from app.services.hitess_modelflow_service import detect_edited_artifacts


def _touch(path, text, mtime):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.utime(path, (mtime, mtime))


def test_edited_json_is_model_not_review_record(tmp_path):
    edited = tmp_path / "edited"
    edited.mkdir()
    t = time.time() - 100
    # 엔진이 쓰는 순서: 모델 JSON → BDF → 00_Review.json → apply-trace.json
    _touch(edited / "3454-A.json", '{"nodes": []}', t)
    _touch(edited / "3454-A.bdf", "BEGIN BULK\nENDDATA\n", t + 1)
    _touch(edited / "00_Review.json", '{"status": "done"}', t + 2)
    _touch(edited / "apply-trace.json", "{}", t + 3)
    _touch(edited / "3454-A_results.json", "{}", t + 4)

    r = detect_edited_artifacts(str(tmp_path))

    assert os.path.basename(r["edited_json_path"]) == "3454-A.json"
    assert os.path.basename(r["edited_bdf_path"]) == "3454-A.bdf"


def test_edited_json_without_bdf_skips_engine_records(tmp_path):
    edited = tmp_path / "edited"
    edited.mkdir()
    t = time.time() - 100
    _touch(edited / "M.json", "{}", t)
    _touch(edited / "00_Review.json", "{}", t + 2)

    r = detect_edited_artifacts(str(tmp_path))

    assert os.path.basename(r["edited_json_path"]) == "M.json"
