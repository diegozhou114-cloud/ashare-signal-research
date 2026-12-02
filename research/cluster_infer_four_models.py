"""Year-cluster uncertainty for all four registered ranking models.

Individual model metrics use every settled case for that model. Ensemble
metrics use only dates where every component has a settled case, preserving a
common-date denominator for fair comparison.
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


MODELS = ("asr", "ridge", "asr_ranker_v58", "asr_no_upfrac_v85")
ENSEMBLES = {
    "asr_ridge_50_50": ("asr", "ridge"),
    "four_model_equal": MODELS,
}
PAIRS = {
    "asr_no_upfrac_v85_minus_asr": ("asr_no_upfrac_v85", "asr"),
    "asr_no_upfrac_v85_minus_ridge": ("asr_no_upfrac_v85", "ridge"),
    "asr_minus_ridge": ("asr", "ridge"),
}
BOOTSTRAP_DRAWS = 20_000


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases(path: Path, slippage: int) -> dict[str, dict[str, dict[str, Any]]]:
    grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for case in json.loads(path.read_text()):
        model = case.get("model")
        if case.get("slippage_bps") != slippage or model not in MODELS:
            continue
        if case.get("net_return") is None:
            continue
        grouped[case["signal_date"]][model] = case
    return grouped


def cluster_bootstrap(rows: list[tuple[str, float]], seed: int) -> dict[str, Any]:
    if not rows:
        return {"year_count": 0, "settled_case_count": 0, "observed": None,
                "lower": None, "upper": None, "draws": BOOTSTRAP_DRAWS}
    by_year: dict[str, list[float]] = defaultdict(list)
    for date, value in rows:
        by_year[date[:4]].append(value)
    years = sorted(by_year)
    rng = np.random.default_rng(seed)
    means = np.empty(BOOTSTRAP_DRAWS, dtype=float)
    for draw in range(BOOTSTRAP_DRAWS):
        sampled = rng.choice(years, size=len(years), replace=True)
        means[draw] = np.concatenate([np.asarray(by_year[year]) for year in sampled]).mean()
    values = np.asarray([value for _, value in rows], dtype=float)
    return {
        "year_count": len(years),
        "years": years,
        "settled_case_count": len(rows),
        "observed": float(values.mean()),
        "lower": float(np.quantile(means, 0.025)),
        "upper": float(np.quantile(means, 0.975)),
        "draws": BOOTSTRAP_DRAWS,
    }


def observed_by_year(rows: list[tuple[str, float]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[float]] = defaultdict(list)
    for date, value in rows:
        grouped[date[:4]].append(value)
    return {
        year: {
            "settled_case_count": len(values),
            "mean_net_return_difference": float(np.mean(values)),
            "positive_difference_frequency": float(np.mean(np.asarray(values) > 0)),
        }
        for year, values in sorted(grouped.items())
    }


def build_report(path: Path) -> dict[str, Any]:
    report = {
        "status": "HISTORICAL_FOUR_MODEL_YEAR_CLUSTER_INFERENCE",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cluster_definition": "calendar year containing each signal date",
        "confidence_level": 0.95,
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "individual_policy": "use every settled case for each model",
        "ensemble_policy": "use only signal dates settled for every component",
        "source_file": str(path),
        "source_sha256": sha256(path),
        "slippage": {},
        "qualified_win_rate": None,
        "model_promoted": False,
        "untouched_holdout": False,
        "continuous_account": False,
    }
    source_digest = int(report["source_sha256"][:16], 16) % (2**32)
    for slippage in (5, 10, 20):
        grouped = load_cases(path, slippage)
        section: dict[str, Any] = {
            "individual": {},
            "ensembles": {},
            "paired_differences": {},
            "common_date_count": len([date for date, cases in grouped.items() if set(cases) == set(MODELS)]),
        }
        for index, model in enumerate(MODELS):
            rows = [(date, float(cases[model]["net_return"])) for date, cases in grouped.items() if model in cases]
            section["individual"][model] = {
                "mean_net_return": cluster_bootstrap(rows, source_digest + slippage * 100 + index),
                "positive_frequency": cluster_bootstrap(
                    [(date, float(cases[model]["sleeve_positive"])) for date, cases in grouped.items() if model in cases],
                    source_digest + slippage * 100 + index + 20,
                ),
            }
        common = {date: cases for date, cases in grouped.items() if set(cases) == set(MODELS)}
        for index, (name, components) in enumerate(ENSEMBLES.items()):
            returns = [
                (date, sum(float(cases[model]["net_return"]) for model in components) / len(components))
                for date, cases in common.items()
            ]
            section["ensembles"][name] = {
                "components": list(components),
                "mean_net_return": cluster_bootstrap(returns, source_digest + slippage * 100 + index + 50),
                "positive_frequency": cluster_bootstrap(
                    [(date, float(value > 0)) for date, value in returns],
                    source_digest + slippage * 100 + index + 70,
                ),
            }
        for index, (name, (new_model, base_model)) in enumerate(PAIRS.items()):
            differences = [
                (date, float(cases[new_model]["net_return"]) - float(cases[base_model]["net_return"]))
                for date, cases in common.items()
            ]
            section["paired_differences"][name] = {
                "new_model": new_model,
                "base_model": base_model,
                "mean_net_return_difference": cluster_bootstrap(
                    differences, source_digest + slippage * 100 + index + 90
                ),
                "positive_difference_frequency": cluster_bootstrap(
                    [(date, float(value > 0)) for date, value in differences],
                    source_digest + slippage * 100 + index + 110,
                ),
                "by_year_observed": observed_by_year(differences),
            }
        report["slippage"][str(slippage)] = section
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = build_report(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["slippage"]["10"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
