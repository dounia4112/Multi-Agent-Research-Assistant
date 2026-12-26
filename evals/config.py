"""Paths, models and thresholds for the eval harness. Everything tunable lives here."""
import os
from pathlib import Path

EVALS_DIR      = Path(__file__).resolve().parent
DATASET_PATH   = EVALS_DIR / "datasets" / "golden.jsonl"
CASSETTES_DIR  = EVALS_DIR / "cassettes"
BASELINE_DIR   = EVALS_DIR / "baseline"
RUNS_DIR       = EVALS_DIR / "runs"            # one folder per run, gitignored
CACHE_DIR      = EVALS_DIR / ".cache"          # judge-call cache, gitignored
LABELS_PATH    = EVALS_DIR / "labels" / "human.jsonl"
CALIBRATION_PATH = EVALS_DIR / "calibration.json"

# The judge should come from a different model family than the agents (gpt-oss),
# because models tend to rate their own family's writing higher.
JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL") or "qwen/qwen3.8-27b"

# Judge dimensions, each scored 1-5
DIMENSIONS = ["faithfulness", "coverage", "relevance", "depth"]

# ── Regression gate ───────────────────────────────────────────────────
# A dimension regresses when its mean drops by more than MAX_MEAN_DROP *and*
# the paired-bootstrap confidence interval of the change lies entirely below 0.
MAX_MEAN_DROP     = 0.25
BOOTSTRAP_SAMPLES = 2000
CONFIDENCE        = 0.95
# Pairwise: the candidate must win at least this share of comparisons (ties count half)
MIN_PAIRWISE_WIN_RATE = 0.40

# ── Judge calibration ─────────────────────────────────────────────────
# A dimension only blocks CI once the judge agrees with human labels at least this well
# (quadratic-weighted Cohen's kappa on the held-out test split).
MIN_KAPPA = 0.60
MIN_LABELS = 20      # fewer test labels than this and kappa is too noisy to trust
# Share of labels kept for tuning the judge prompt; the rest is the held-out test split.
DEV_SHARE = 0.4
