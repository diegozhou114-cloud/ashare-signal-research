"""Add uncertainty intervals to the sealed asr/Ridge ensemble comparison.

The calculation is post-hoc inference over settled cases. It does not select
features, fit weights, or change the signal-generation protocol.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np


MODELS = ("asr", "ridge")
Z = NormalDist().inv_cdf(0.975)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wilson(wins: int, count: int) -> dict[str, Any]:
    if count == 0:
        return {"wins": 0, "count": 0, "rate": None, "lower": None, "upper": None}
    rate = wins / count
    denominator = 1 + Z * Z / count
    centre = (rate + Z * Z / (2 * count)) / denominator
    radius = Z * ((rate * (1 - rate) / count + Z * Z / (4 * count * count)) ** 0.5) / denominator
    return {
        "wins": wins,
        "count": count,
        "rate": rate,
        "lower": max(0.0, centre - radius),
        "upper": min(1.0, centre + radius),
    }


def bootstrap(values: list[float], seed: int, draws: int = 10000) -> dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "lower": None, "upper": None, "draws": 0}
    rng = np.random.default_rng(seed)
    sample = np.asarray(values, dtype=float)
    means = np.empty(draws, dtype=float)
    batch = 1000
    for start in range(0, draws, batch):
        size = min(batch, draws - start)
        indices = rng.integers(0, len(sample), size=(size, len(sample)))
        means[start:start + size] = sample[indices].mean(axis=1)
    return {
        "count": len(values),
        "mean": float(sample.mean()),
        "lower": float(np.quantile(means, 0.025)),
        "upper": float(np.quantile(means, 0.975)),
        "draws": draws,
    }


def load_pair_rows(path: Path, slippage: int) -> list[dict[str, Any]]:
    cases = json.loads(path.read_text())
    grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for case in cases:
        if case.get("slippage_bps") != slippage or case.get("model") not in MODELS:
            continue
        grouped[case["signal_date"]][case["model"]] = case
    rows = []
    for date, cases_by_model in sorted(grouped.items()):
        if all(model in cases_by_model and cases_by_model[model].get("net_return") is not None
               for model in MODELS):
            rows.append({"signal_date": date, **{model: cases_by_model[model] for model in MODELS}})
    return rows


def infer(rows: list[dict[str, Any]], seed: int) -> dict[str, Any]:
    returns = {model: [float(row[model]["net_return"]) for row in rows] for model in MODELS}
    ensemble = [(returns["asr"][i] + returns["ridge"][i]) / 2 for i in range(len(rows))]
    wins = {model: wilson(sum(row[model]["sleeve_positive"] for row in rows), len(rows)) for model in MODELS}
    ensemble_wins = wilson(sum(value > 0 for value in ensemble), len(ensemble))
    return {
        "pairwise_resolved": len(rows),
        "win_rate": {"asr": wins["asr"], "ridge": wins["ridge"], "ensemble_50_50": ensemble_wins},
        "mean_net_return_bootstrap": {
            "asr": bootstrap(returns["asr"], seed + 1),
            "ridge": bootstrap(returns["ridge"], seed + 2),
            "ensemble_50_50": bootstrap(ensemble, seed + 3),
            "asr_minus_ridge": bootstrap(
                [a - b for a, b in zip(returns["asr"], returns["ridge"], strict=True)], seed + 4
            ),
        },
        "ensemble_wins_over_model": {
            model: wilson(sum(ensemble[i] > returns[model][i] for i in range(len(rows))), len(rows))
            for model in MODELS
        },
    }


def build_report(inputs: dict[str, Path]) -> dict[str, Any]:
    output: dict[str, Any] = {
        "status": "HISTORICAL_TWO_MODEL_ENSEMBLE_INFERENCE",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "confidence_level": 0.95,
        "wilson_interval": "two-sided 95% interval for the settled positive-rate",
        "bootstrap": "10,000 deterministic resamples of settled signal dates",
        "unresolved_policy": "exclude unresolved model cases from pairwise inference",
        "horizons": {},
        "qualified_win_rate": None,
        "model_promoted": False,
        "untouched_holdout": False,
        "continuous_account": False,
    }
    for horizon, path in inputs.items():
        source_digest = int(sha256(path)[:16], 16) % (2**32)
        horizon_data = {"source_file": str(path), "source_sha256": sha256(path), "slippage": {}}
        for slippage in (5, 10, 20):
            rows = load_pair_rows(path, slippage)
            base = infer(rows, source_digest + slippage * 1000)
            by_period = {}
            periods = {
                "2013_2014": lambda date: date[:4] in {"2013", "2014"},
                "2015_2019": lambda date: "2015" <= date[:4] <= "2019",
                "2020_2024": lambda date: "2020" <= date[:4] <= "2024",
                "2025_2026": lambda date: "2025" <= date[:4] <= "2026",
            }
            for name, predicate in periods.items():
                period_rows = [row for row in rows if predicate(row["signal_date"])]
                by_period[name] = infer(period_rows, source_digest + slippage * 1000 + len(name))
            horizon_data["slippage"][str(slippage)] = {**base, "by_period": by_period}
        output["horizons"][horizon] = horizon_data
    return output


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
    print(json.dumps(report["horizons"]["h5"]["slippage"]["10"]["win_rate"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
