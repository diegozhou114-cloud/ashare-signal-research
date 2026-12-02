"""Year-cluster bootstrap for the settled asr/Ridge comparison.

Signal dates inside a calendar year share market-regime exposure. This report
resamples whole years, so its uncertainty intervals are a conservative
sensitivity check against the independent-date bootstrap. No model fitting or
parameter selection occurs here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np


MODELS = ("asr", "ridge")
BOOTSTRAP_DRAWS = 20_000


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pairs(path: Path, slippage: int) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for case in json.loads(path.read_text()):
        if case.get("slippage_bps") != slippage or case.get("model") not in MODELS:
            continue
        if case.get("net_return") is None:
            continue
        grouped[case["signal_date"]][case["model"]] = case
    return [
        {"signal_date": date, **{model: grouped[date][model] for model in MODELS}}
        for date in sorted(grouped)
        if set(grouped[date]) == set(MODELS)
    ]


def series(rows: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    asr = np.asarray([float(row["asr"]["net_return"]) for row in rows], dtype=float)
    ridge = np.asarray([float(row["ridge"]["net_return"]) for row in rows], dtype=float)
    return {
        "asr": asr,
        "ridge": ridge,
        "ensemble_50_50": (asr + ridge) / 2,
        "asr_minus_ridge": asr - ridge,
    }


def year_cluster_intervals(rows: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    if not rows:
        return {"year_count": 0, "pairwise_resolved": 0, "statistics": {}}
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        grouped[row["signal_date"][:4]].append(index)
    years = sorted(grouped)
    values = series(rows)
    rng = np.random.default_rng(seed)
    means = {name: np.empty(BOOTSTRAP_DRAWS, dtype=float) for name in values}
    rates = {name: np.empty(BOOTSTRAP_DRAWS, dtype=float) for name in ("asr", "ridge", "ensemble_50_50")}
    for draw in range(BOOTSTRAP_DRAWS):
        sampled_years = rng.choice(years, size=len(years), replace=True)
        selected = np.concatenate([grouped[year] for year in sampled_years])
        for name, data in values.items():
            means[name][draw] = data[selected].mean()
        rates["asr"][draw] = (values["asr"][selected] > 0).mean()
        rates["ridge"][draw] = (values["ridge"][selected] > 0).mean()
        rates["ensemble_50_50"][draw] = (values["ensemble_50_50"][selected] > 0).mean()

    def interval(data: np.ndarray, observed: float) -> dict[str, Any]:
        return {"observed": float(observed), "lower": float(np.quantile(data, 0.025)),
                "upper": float(np.quantile(data, 0.975)), "draws": BOOTSTRAP_DRAWS}

    return {
        "year_count": len(years),
        "years": years,
        "pairwise_resolved": len(rows),
        "statistics": {
            "mean_net_return": {
                name: interval(data, float(data.mean())) for name, data in values.items()
            },
            "positive_frequency": {
                name: interval(data, float((values[name] > 0).mean())) for name, data in rates.items()
            },
        },
    }


def build_report(inputs: dict[str, Path]) -> dict[str, Any]:
    report = {
        "status": "HISTORICAL_TWO_MODEL_YEAR_CLUSTER_INFERENCE",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cluster_definition": "calendar year containing each signal date",
        "confidence_level": 0.95,
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "unresolved_policy": "exclude unresolved model cases from paired inference",
        "inputs": {},
        "horizons": {},
        "qualified_win_rate": None,
        "model_promoted": False,
        "untouched_holdout": False,
        "continuous_account": False,
    }
    for horizon, path in inputs.items():
        report["inputs"][horizon] = {"file": str(path), "sha256": sha256(path)}
        report["horizons"][horizon] = {}
        for slippage in (5, 10, 20):
            rows = load_pairs(path, slippage)
            report["horizons"][horizon][str(slippage)] = year_cluster_intervals(
                rows, int(sha256(path)[:16], 16) % (2**32) + slippage
            )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--h1", type=Path, required=True)
    parser.add_argument("--h3", type=Path, required=True)
    parser.add_argument("--h5", type=Path, required=True)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = build_report({"h1": args.h1, "h3": args.h3, "h5": args.h5})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["horizons"]["h5"]["10"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
