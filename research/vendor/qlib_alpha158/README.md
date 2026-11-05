# Qlib Alpha158 formula references

Upstream commit and hashes are recorded in `upstream.json`. `LICENSE` is the
upstream MIT license. `loader.py` supplies the default 158 feature expressions;
`ops.py` documents pandas rolling semantics. `rolling.pyx.gz` is a lossless copy
of the regression operators, compressed to preserve upstream whitespace.

These are source references, not runtime dependencies. ASR runs its local
`asr_factors.py` adaptation with raw-share volume and ASR price adjustments,
targets, estimators, eligibility and execution. It does not reproduce the
complete Qlib data processor or the official published benchmark results.
