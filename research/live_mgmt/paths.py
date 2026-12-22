"""Paths for live_mgmt artefacts."""
from __future__ import annotations

from pathlib import Path

from research.config import load_config

ROOT = Path(__file__).resolve().parents[2]
FEATURE_DIR = ROOT / "data" / "features" / "live_mgmt"
RESULTS_DIR = ROOT / "results" / "EXP-0101"
TRADE_PROCESSOR = Path(r"C:\Work\Mat\trade-processor")
DEFAULT_LIVE_XLSX = TRADE_PROCESSOR / "data" / "raw" / "live_trades.xlsx"
DEFAULT_LIVE_CSV = TRADE_PROCESSOR / "data" / "processed" / "live_trades_processed.csv"


def ensure_dirs() -> None:
    FEATURE_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def parquet_dir() -> Path:
    cfg = load_config()
    return Path(cfg["parquet_dir"])


def trades_parquet() -> Path:
    return FEATURE_DIR / "trades.parquet"


def manifest_json() -> Path:
    return FEATURE_DIR / "manifest.json"


def features_parquet() -> Path:
    return FEATURE_DIR / "trade_features.parquet"


def checkpoints_parquet() -> Path:
    return FEATURE_DIR / "trade_checkpoints.parquet"


def policy_results_parquet() -> Path:
    return FEATURE_DIR / "policy_results.parquet"


def alignment_parquet() -> Path:
    return FEATURE_DIR / "alignment.parquet"
