"""Compare asr, Ridge, and their equal-weight ensemble on settled cases.

The input is a sealed four-model case file. This report is deliberately a
diagnostic over already settled cohorts. It does not fit parameters, alter
model scores, or treat unresolved cases as losses.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MODELS = ("asr", "ridge")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pct(value: float | None) -> float | None:
    return None if value is None else round(value * 100, 6)


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    model_cases = {
        model: [
            row[model] for row in rows
            if row[model] is not None and row[model].get("net_return") is not None
        ]
        for model in MODELS
    }
    resolved = [
        row for row in rows
        if all(row[model] is not None and row[model].get("net_return") is not None
               for model in MODELS)
    ]
    if not resolved:
        return {
            "scheduled": len(rows),
            "pairwise_resolved": 0,
            "model_resolved": {model: len(model_cases[model]) for model in MODELS},
            "mean_net_return": {model: None for model in MODELS},
            "positive_frequency": {model: None for model in MODELS},
            "pairwise_mean_net_return": {model: None for model in MODELS},
            "pairwise_positive_frequency": {model: None for model in MODELS},
            "ensemble_50_50_mean_net_return": None,
            "ensemble_50_50_positive_frequency": None,
            "both_models_positive_frequency": None,
            "either_model_positive_frequency": None,
            "positive_disagreement_frequency": None,
            "cohort_compounded_return": None,
            "cohort_max_drawdown": None,
        }

    model_returns = {
        model: [float(row[model]["net_return"]) for row in resolved]
        for model in MODELS
    }
    all_model_returns = {
        model: [float(case["net_return"]) for case in model_cases[model]]
        for model in MODELS
    }
    ensemble = [sum(row[model]["net_return"] for model in MODELS) / 2 for row in resolved]
    model_positive = {
        model: [bool(row[model]["sleeve_positive"]) for row in resolved]
        for model in MODELS
    }
    both = [all(model_positive[model][i] for model in MODELS) for i in range(len(resolved))]
    either = [any(model_positive[model][i] for model in MODELS) for i in range(len(resolved))]
    disagreement = [model_positive["asr"][i] != model_positive["ridge"][i]
                    for i in range(len(resolved))]

    wealth = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in ensemble:
        wealth *= 1.0 + value
        peak = max(peak, wealth)
        max_drawdown = min(max_drawdown, wealth / peak - 1.0)

    return {
        "scheduled": len(rows),
        "pairwise_resolved": len(resolved),
        "model_resolved": {model: len(model_cases[model]) for model in MODELS},
        "mean_net_return": {
            model: sum(values) / len(values) for model, values in all_model_returns.items()
        },
        "positive_frequency": {
            model: sum(case["sleeve_positive"] for case in model_cases[model]) / len(model_cases[model])
            for model in MODELS
        },
        "pairwise_mean_net_return": {
            model: sum(values) / len(values) for model, values in model_returns.items()
        },
        "pairwise_positive_frequency": {
            model: sum(model_positive[model]) / len(resolved) for model in MODELS
        },
        "ensemble_50_50_mean_net_return": sum(ensemble) / len(ensemble),
        "ensemble_50_50_positive_frequency": sum(value > 0 for value in ensemble) / len(ensemble),
        "both_models_positive_frequency": sum(both) / len(both),
        "either_model_positive_frequency": sum(either) / len(either),
        "positive_disagreement_frequency": sum(disagreement) / len(disagreement),
        "cohort_compounded_return": wealth - 1.0,
        "cohort_max_drawdown": max_drawdown,
    }


def load_rows(input_file: Path) -> dict[tuple[str, int], list[dict[str, Any]]]:
    cases = json.loads(input_file.read_text())
    grouped: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for case in cases:
        model = case.get("model")
        if model not in MODELS:
            continue
        key = (case["signal_date"], int(case["slippage_bps"]))
        if model in grouped[key]:
            raise ValueError(f"duplicate case for {key} and {model}")
        grouped[key][model] = case

    result: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for key, model_cases in grouped.items():
        result[key].append({model: model_cases.get(model) for model in MODELS})
    return result


def build_report(input_file: Path) -> dict[str, Any]:
    grouped = load_rows(input_file)
    by_year: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    buckets: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for (_, slippage), rows in sorted(grouped.items()):
        buckets[slippage].extend(rows)
    overall = {str(slippage): summarize(rows) for slippage, rows in sorted(buckets.items())}
    for (date, slippage), rows in sorted(grouped.items()):
        year = date[:4]
        by_year[year].setdefault(str(slippage), []).extend(rows)
    by_year_summary = {
        year: {slippage: summarize(rows) for slippage, rows in sorted(slippage_rows.items())}
        for year, slippage_rows in sorted(by_year.items())
    }

    primary = overall.get("10")
    return {
        "status": "HISTORICAL_TWO_MODEL_EQUAL_WEIGHT_DIAGNOSTIC",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_file": str(input_file),
        "input_sha256": sha256(input_file),
        "models": list(MODELS),
        "ensemble_definition": "50% asr + 50% ridge by net sleeve return, same signal date and slippage",
        "unresolved_policy": "exclude unresolved model cases from pairwise metrics",
        "overall": overall,
        "by_year": by_year_summary,
        "primary_10bps": primary,
        "qualified_win_rate": None,
        "model_promoted": False,
        "known_subsets_only": True,
        "untouched_holdout": False,
        "continuous_account": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = build_report(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["primary_10bps"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
