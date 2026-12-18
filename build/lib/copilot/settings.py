"""Runtime settings, all driven by environment variables.

COPILOT_DATA_DIR  root for raw files, the lake and the DuckDB file (default: ./data)
COPILOT_MODE      "synthetic" (default, used by CI and the public demo) or "real"
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    mode: str

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def lake_dir(self) -> Path:
        return self.data_dir / "lake"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "quarantine"

    @property
    def inbox_dir(self) -> Path:
        return self.data_dir / "inbox"

    @property
    def warehouse_path(self) -> Path:
        return self.data_dir / "warehouse.duckdb"


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("COPILOT_DATA_DIR", "data")).resolve()
    mode = os.environ.get("COPILOT_MODE", "synthetic")
    if mode not in {"synthetic", "real"}:
        raise ValueError(f"COPILOT_MODE must be 'synthetic' or 'real', got {mode!r}")
    for sub in ("raw", "lake", "quarantine", "inbox"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    return Settings(data_dir=data_dir, mode=mode)
