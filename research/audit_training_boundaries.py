"""Verify training/test date boundaries and registered feature schemas."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib


ROOT = Path(__file__).resolve().parents[1]
UPFRAC = {f"upfrac_{window}" for window in (5, 10, 20, 60, 120)}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path: Path) -> str:
    return str(path.relative_to(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    registry_path = ROOT / "research/asr_v86_four_model.json"
    registry = json.loads(registry_path.read_text())
    original_features = registry["original_features"]
    candidate_features = registry["candidate_features"]
    expected_candidate = [feature for feature in original_features if feature not in UPFRAC]
    if candidate_features != expected_candidate:
        raise ValueError("candidate feature schema is not the registered upfrac ablation")

    folds = []
    model_files = sorted((ROOT / "data_research/time_extension_v4/results/models").glob(
        "lightgbm_full66_h5_*.joblib"
    ))
    ridge_files = sorted((ROOT / "data_research/time_extension_v4/results/models").glob(
        "linear_full66_h5_*.joblib"
    ))
    if len(model_files) != 28 or len(ridge_files) != 28 or len(model_files) != len(ridge_files):
        raise ValueError("expected 28 LightGBM and Ridge half-year folds")
    for lightgbm_file, ridge_file in zip(model_files, ridge_files, strict=True):
        lightgbm = joblib.load(lightgbm_file)
        ridge = joblib.load(ridge_file)
        lightgbm_fold = lightgbm["fold"]
        ridge_fold = ridge["fold"]
        if lightgbm_fold != ridge_fold:
            raise ValueError(f"LightGBM/Ridge fold mismatch at {lightgbm_file.name}")
        if lightgbm["features"] != original_features or ridge["features"] != original_features:
            raise ValueError(f"full-model feature schema mismatch at {lightgbm_file.name}")
        if lightgbm_fold["last_train_label"] >= lightgbm_fold["test_start"]:
            raise ValueError(f"future label overlap at {lightgbm_file.name}")
        folds.append({
            "model_window": lightgbm_file.stem.removeprefix("lightgbm_full66_h5_"),
            "train_start": lightgbm_fold["train_start"],
            "train_end": lightgbm_fold["train_end"],
            "last_train_label": lightgbm_fold["last_train_label"],
            "test_start": lightgbm_fold["test_start"],
            "test_end": lightgbm_fold["test_end"],
            "train_rows": lightgbm_fold["train_rows"],
            "test_rows": lightgbm_fold["test_rows"],
        })

    candidate_paths = {
        "asr_ranker_v58": ROOT / "reports_v3/asr_v58/training/manifest.json",
        "asr_no_upfrac_v85": ROOT / "reports_v3/asr_v85/upfrac_ablation_20261118/training/manifest.json",
    }
    candidates: dict[str, Any] = {}
    final_test_start = folds[-1]["test_start"]
    for name, manifest_path in candidate_paths.items():
        manifest = json.loads(manifest_path.read_text())
        window = manifest["actual_window"]
        if window["last_train_label"] >= final_test_start:
            raise ValueError(f"candidate label overlap for {name}")
        if name == "asr_ranker_v58" and manifest["features"] != original_features:
            raise ValueError("v58 candidate schema mismatch")
        if name == "asr_no_upfrac_v85" and manifest["features"] != candidate_features:
            raise ValueError("upfrac ablation schema mismatch")
        candidates[name] = {
            "manifest": relative(manifest_path),
            "manifest_sha256": sha256(manifest_path),
            "training_rows": manifest["training_rows"],
            "training_dates": manifest["training_dates"],
            "train_start": window["train_start"],
            "train_end": window["train_end"],
            "last_train_label": window["last_train_label"],
            "test_start_used_for_boundary": final_test_start,
            "features": len(manifest["features"]),
            "parameter_search": manifest.get("parameter_search"),
            "model_promoted": manifest.get("model_promoted"),
            "historical_PIT_complete": manifest.get("historical_PIT_complete"),
        }

    result = {
        "status": "PASS_TRAINING_BOUNDARY_AND_SCHEMA_AUDIT",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "registry": relative(registry_path),
        "registry_sha256": sha256(registry_path),
        "original_feature_count": len(original_features),
        "candidate_feature_count": len(candidate_features),
        "removed_features": sorted(UPFRAC),
        "rolling_fold_count": len(folds),
        "rolling_folds": folds,
        "candidates": candidates,
        "no_future_label_overlap": True,
        "feature_schema_verified": True,
        "model_promotion": False,
        "qualified_win_rate": None,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"status": result["status"], "rolling_fold_count": len(folds),
                      "candidates": candidates}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
