"""Evaluate a predeclared, no-lookahead risk-weighted asr/Ridge ensemble.

Weights for a signal date use only paired cases whose recorded settlement date
is before that signal date. The policy shrinks inverse-volatility weights 50%
toward equal weights, which keeps the comparison bounded and reproducible.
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
LOOKBACK = 60
MIN_HISTORY = 20


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pairs(path: Path, slippage: int) -> list[dict[str, Any]]:
    cases = json.loads(path.read_text())
    grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for case in cases:
        if case.get("slippage_bps") != slippage or case.get("model") not in MODELS:
            continue
        if case.get("net_return") is None:
            continue
        grouped[case["signal_date"]][case["model"]] = case
    pairs = []
    for signal_date, cases_by_model in sorted(grouped.items()):
        if set(cases_by_model) == set(MODELS):
            pairs.append({
                "signal_date": signal_date,
                "end_date": max(cases_by_model[model]["end_date"] for model in MODELS),
                **{model: float(cases_by_model[model]["net_return"]) for model in MODELS},
            })
    return pairs


def weights(current: dict[str, Any], history: list[dict[str, Any]]) -> tuple[float, float, int]:
    eligible = [row for row in history if row["end_date"] < current["signal_date"]]
    eligible = eligible[-LOOKBACK:]
    if len(eligible) < MIN_HISTORY:
        return 0.5, 0.5, len(eligible)
    volatility = {
        model: float(np.std([row[model] for row in eligible], ddof=1))
        for model in MODELS
    }
    if not all(value > 0 and np.isfinite(value) for value in volatility.values()):
        return 0.5, 0.5, len(eligible)
    inverse = {model: 1.0 / volatility[model] for model in MODELS}
    inverse_total = sum(inverse.values())
    raw_asr = inverse["asr"] / inverse_total
    asr_weight = 0.5 * raw_asr + 0.5 * 0.5
    return asr_weight, 1.0 - asr_weight, len(eligible)


def metrics(rows: list[dict[str, Any]], returns: list[float]) -> dict[str, Any]:
    if not returns:
        return {"count": 0, "mean_net_return": None, "positive_frequency": None,
                "compounded_return": None, "max_drawdown": None}
    wealth = 1.0
    peak = 1.0
    drawdown = 0.0
    for value in returns:
        wealth *= 1.0 + value
        peak = max(peak, wealth)
        drawdown = min(drawdown, wealth / peak - 1.0)
    return {
        "count": len(returns),
        "first_signal_date": rows[0]["signal_date"],
        "last_signal_date": rows[-1]["signal_date"],
        "mean_net_return": float(np.mean(returns)),
        "positive_frequency": float(np.mean(np.asarray(returns) > 0)),
        "compounded_return": wealth - 1.0,
        "max_drawdown": drawdown,
    }


def evaluate(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    decisions = []
    baseline = []
    dynamic = []
    history: list[dict[str, Any]] = []
    for row in pairs:
        asr_weight, ridge_weight, history_count = weights(row, history)
        baseline.append((row["asr"] + row["ridge"]) / 2)
        dynamic.append(asr_weight * row["asr"] + ridge_weight * row["ridge"])
        decisions.append({"signal_date": row["signal_date"], "end_date": row["end_date"],
                          "asr_weight": asr_weight, "ridge_weight": ridge_weight,
                          "mature_history_count": history_count})
        history.append(row)
    warm = [i for i, decision in enumerate(decisions) if decision["mature_history_count"] >= MIN_HISTORY]
    post_rows = [pairs[i] for i in warm]
    return {
        "scheduled_pair_count": len(pairs),
        "dynamic_weight_decisions": len(decisions),
        "post_warmup_count": len(warm),
        "policy": {
            "lookback_signal_count": LOOKBACK,
            "minimum_mature_history": MIN_HISTORY,
            "maturity_rule": "case end_date < current signal_date",
            "weight_rule": "50% inverse-volatility weight + 50% equal weight",
            "default_weight": {"asr": 0.5, "ridge": 0.5},
        },
        "all_settled_pairs": {
            "equal_50_50": metrics(pairs, baseline),
            "walkforward_inverse_volatility": metrics(pairs, dynamic),
        },
        "post_warmup_pairs": {
            "equal_50_50": metrics(post_rows, [baseline[i] for i in warm]),
            "walkforward_inverse_volatility": metrics(post_rows, [dynamic[i] for i in warm]),
        },
        "weight_summary": {
            "mean_asr_weight": float(np.mean([row["asr_weight"] for row in decisions])) if decisions else None,
            "post_warmup_mean_asr_weight": float(np.mean([decisions[i]["asr_weight"] for i in warm])) if warm else None,
            "post_warmup_min_asr_weight": min((decisions[i]["asr_weight"] for i in warm), default=None),
            "post_warmup_max_asr_weight": max((decisions[i]["asr_weight"] for i in warm), default=None),
        },
    }


def build_report(inputs: dict[str, Path]) -> dict[str, Any]:
    result = {
        "status": "HISTORICAL_TWO_MODEL_WALKFORWARD_WEIGHT_DIAGNOSTIC",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "inputs": {},
        "horizons": {},
        "qualified_win_rate": None,
        "model_promoted": False,
        "untouched_holdout": False,
        "continuous_account": False,
    }
    for horizon, path in inputs.items():
        result["inputs"][horizon] = {"file": str(path), "sha256": sha256(path)}
        result["horizons"][horizon] = {}
        for slippage in (5, 10, 20):
            result["horizons"][horizon][str(slippage)] = evaluate(load_pairs(path, slippage))
    return result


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
