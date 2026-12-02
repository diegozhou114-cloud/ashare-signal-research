"""Build a transparent equal-rank asr/Ridge current-day ranking.

Model score scales are not mixed directly. Each ranking is converted to a
within-day percentile, then the two percentiles receive equal weight.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ranked(path: Path, name: str) -> pd.DataFrame:
    frame = pd.read_parquet(path)
    required = {"date", "symbol", "turnover20", "score"}
    if set(frame.columns) != required:
        raise ValueError(f"Unexpected {name} ranking columns")
    if frame.symbol.duplicated().any() or frame.date.nunique() != 1:
        raise ValueError(f"Invalid {name} identities or dates")
    frame = frame.sort_values(["score", "symbol"], ascending=[False, True]).reset_index(drop=True)
    count = len(frame)
    frame[f"{name}_rank"] = range(1, count + 1)
    frame[f"{name}_rank_pct"] = 1.0 if count == 1 else (count - frame[f"{name}_rank"]) / (count - 1)
    return frame[["date", "symbol", "turnover20", "score", f"{name}_rank", f"{name}_rank_pct"]]


def build(asr_path: Path, ridge_path: Path) -> tuple[pd.DataFrame, dict]:
    asr = ranked(asr_path, "asr")
    ridge = ranked(ridge_path, "ridge")
    if asr.date.iloc[0] != ridge.date.iloc[0] or set(asr.symbol) != set(ridge.symbol):
        raise ValueError("asr and Ridge rankings do not share a date and universe")
    merged = asr.merge(ridge, on=["date", "symbol", "turnover20"], how="inner", validate="one_to_one",
                       suffixes=("_asr", "_ridge"))
    merged["ensemble_rank_pct"] = (merged["asr_rank_pct"] + merged["ridge_rank_pct"]) / 2
    merged = merged.sort_values(["ensemble_rank_pct", "symbol"], ascending=[False, True]).reset_index(drop=True)
    merged["ensemble_rank"] = range(1, len(merged) + 1)
    columns = ["date", "symbol", "turnover20", "asr_score", "ridge_score", "asr_rank", "ridge_rank",
               "asr_rank_pct", "ridge_rank_pct", "ensemble_rank_pct", "ensemble_rank"]
    merged = merged.rename(columns={"score_asr": "asr_score", "score_ridge": "ridge_score"})[columns]
    metadata = {
        "status": "CURRENT_TWO_MODEL_EQUAL_RANK_SCREEN",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "signal_date": str(merged.date.iloc[0]),
        "candidate_count": len(merged),
        "formula": "0.5 * asr within-day rank percentile + 0.5 * Ridge within-day rank percentile",
        "asr_source": {"file": str(asr_path), "sha256": sha256(asr_path)},
        "ridge_source": {"file": str(ridge_path), "sha256": sha256(ridge_path)},
        "top20": merged.head(20).symbol.tolist(),
        "asr_ridge_top20_overlap": len(set(asr.head(20).symbol) & set(ridge.head(20).symbol)),
        "qualified_win_rate": None,
        "model_promoted": False,
    }
    return merged, metadata


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("asr", type=Path)
    parser.add_argument("ridge", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("metadata", type=Path)
    args = parser.parse_args()
    frame, metadata = build(args.asr, args.ridge)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.metadata.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(args.output, index=False)
    args.metadata.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
