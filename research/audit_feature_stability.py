"""Audit feature importance stability across the registered time-extension models.

This is a diagnostic report over frozen model artifacts. It does not retrain,
drop, or reweight any feature and therefore cannot promote a new model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np


ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rank_stats(values: dict[str, np.ndarray], features: list[str], top_n: int = 10) -> dict[str, Any]:
    matrix = np.vstack([values[key] for key in sorted(values)])
    means = matrix.mean(axis=0)
    ranks = np.argsort(np.argsort(-matrix, axis=1), axis=1) + 1
    average_rank = ranks.mean(axis=0)
    top_counts = (ranks <= top_n).sum(axis=0)
    order = np.lexsort((features, average_rank, -top_counts, -means))
    tracked = {name: index for index, name in enumerate(features)
               if name.startswith(("upfrac_", "ret_", "range_", "volcv_"))}
    return {
        "model_count": int(matrix.shape[0]),
        "feature_count": len(features),
        "top_features": [
            {
                "feature": features[index],
                "mean_normalized_importance": float(means[index]),
                "mean_rank": float(average_rank[index]),
                "top_10_frequency": float(top_counts[index] / matrix.shape[0]),
            }
            for index in order[:20]
        ],
        "tracked_features": [
            {
                "feature": name,
                "mean_normalized_importance": float(means[index]),
                "mean_rank": float(average_rank[index]),
                "top_10_frequency": float(top_counts[index] / matrix.shape[0]),
            }
            for name, index in sorted(tracked.items())
        ],
    }


def collect_lightgbm(pattern: str) -> tuple[dict[str, np.ndarray], list[str], dict[str, str]]:
    values: dict[str, np.ndarray] = {}
    files: dict[str, str] = {}
    features: list[str] | None = None
    for path in sorted((ROOT / "data_research/time_extension_v4/results/models").glob(pattern)):
        artifact = joblib.load(path)
        model = artifact["model"]
        current = list(artifact["features"])
        if features is None:
            features = current
        if current != features:
            raise ValueError(f"feature order changed in {path}")
        importance = np.asarray(model.feature_importances_, dtype=float)
        if importance.shape != (len(features),) or not np.isfinite(importance).all():
            raise ValueError(f"invalid importance vector in {path}")
        total = importance.sum()
        if total <= 0:
            raise ValueError(f"empty importance vector in {path}")
        key = path.stem.removeprefix("lightgbm_full66_h5_")
        values[key] = importance / total
        files[str(path.relative_to(ROOT))] = sha256(path)
    if not values or features is None:
        raise ValueError(f"no models matched {pattern}")
    return values, features, files


def collect_ridge(pattern: str) -> tuple[dict[str, np.ndarray], list[str], dict[str, str]]:
    values: dict[str, np.ndarray] = {}
    files: dict[str, str] = {}
    features: list[str] | None = None
    for path in sorted((ROOT / "data_research/time_extension_v4/results/models").glob(pattern)):
        artifact = joblib.load(path)
        current = list(artifact["features"])
        if features is None:
            features = current
        if current != features:
            raise ValueError(f"feature order changed in {path}")
        pipeline = artifact["model"]
        coefficient = np.asarray(pipeline.named_steps["ridge"].coef_, dtype=float)
        if coefficient.shape[0] < len(features) or not np.isfinite(coefficient).all():
            raise ValueError(f"invalid Ridge coefficient vector in {path}")
        magnitude = np.abs(coefficient[:len(features)])
        total = magnitude.sum()
        if total <= 0:
            raise ValueError(f"empty Ridge coefficient vector in {path}")
        key = path.stem.removeprefix("linear_full66_h5_")
        values[key] = magnitude / total
        files[str(path.relative_to(ROOT))] = sha256(path)
    if not values or features is None:
        raise ValueError(f"no models matched {pattern}")
    return values, features, files


def build_report() -> dict[str, Any]:
    lightgbm, features, lightgbm_files = collect_lightgbm("lightgbm_full66_h5_*.joblib")
    ridge, ridge_features, ridge_files = collect_ridge("linear_full66_h5_*.joblib")
    if ridge_features != features:
        raise ValueError("LightGBM and Ridge feature schemas differ")
    return {
        "status": "FROZEN_FEATURE_STABILITY_AUDIT",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizon": 5,
        "feature_schema": features,
        "lightgbm": {"source_sha256": lightgbm_files, **rank_stats(lightgbm, features)},
        "ridge_standardized_abs_coefficient": {"source_sha256": ridge_files, **rank_stats(ridge, features)},
        "interpretation": {
            "importance_is_diagnostic": True,
            "feature_drop_or_reweight_performed": False,
            "future_label_used": False,
            "model_promotion": False,
        },
        "qualified_win_rate": None,
        "model_promoted": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = build_report()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"lightgbm": report["lightgbm"]["top_features"][:10],
                      "ridge": report["ridge_standardized_abs_coefficient"]["top_features"][:10]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
