"""Storage layers.

raw/        every file exactly as the source served it, addressed by sha256 (immutable, never rewritten)
lake/       validated, typed parquet; one file per (dataset, partition), overwritten on reload (idempotent)
quarantine/ files or frames that broke a contract, kept with the error for inspection
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pandera.pandas as pa

from copilot.settings import Settings


@dataclass(frozen=True)
class RawFile:
    source: str
    path: Path
    sha256: str
    is_new: bool


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def land_raw(settings: Settings, source: str, name: str, content: bytes, meta: dict | None = None) -> RawFile:
    """Store bytes under raw/<source>/<sha>__<name>. Same content twice is a no-op."""
    digest = hashlib.sha256(content).hexdigest()
    folder = settings.raw_dir / source
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest[:16]}__{name}"
    is_new = not path.exists()
    if is_new:
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(content)
        tmp.replace(path)
        manifest = folder / "_manifest.jsonl"
        record = {"name": name, "sha256": digest, "bytes": len(content), "landed_at": _now(), **(meta or {})}
        with manifest.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return RawFile(source=source, path=path, sha256=digest, is_new=is_new)


class ContractViolation(ValueError):
    pass


def write_lake(
    settings: Settings,
    dataset: str,
    partition: str,
    df: pd.DataFrame,
    schema: pa.DataFrameSchema,
    *,
    source_sha256: str | None = None,
    parser_version: str = "1",
) -> Path:
    """Validate df against its contract and write lake/<dataset>/<partition>.parquet atomically.

    On failure the frame goes to quarantine/ with the error report, and ContractViolation is raised,
    so a broken source turns a run red instead of silently writing zeros.
    """
    folder = settings.lake_dir / dataset
    path = folder / f"{partition}.parquet"
    if source_sha256 and path.exists():
        try:
            existing = pd.read_parquet(path, columns=["_source_sha256", "_parser_version"])
            same = (existing["_source_sha256"] == source_sha256) & (existing["_parser_version"] == parser_version)
            if len(existing) and same.all():
                return path  # same file through the same parser: keep the partition byte-for-byte
        except Exception:  # noqa: BLE001 - unreadable or old partition: rewrite it
            pass

    try:
        validated = schema.validate(df, lazy=True)
    except (pa.errors.SchemaErrors, pa.errors.SchemaError) as exc:
        qdir = settings.quarantine_dir / dataset
        qdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        df.to_parquet(qdir / f"{partition}__{stamp}.parquet", index=False)
        failure = getattr(exc, "failure_cases", None)
        report = failure.head(50).to_string() if failure is not None else str(exc)
        (qdir / f"{partition}__{stamp}.txt").write_text(report, encoding="utf-8")
        raise ContractViolation(f"{dataset}/{partition} broke its contract:\n{report}") from exc

    out = validated.copy()
    out["_loaded_at"] = pd.Timestamp.now(tz="UTC")
    out["_source_sha256"] = source_sha256
    out["_parser_version"] = parser_version
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.part")
    out.to_parquet(tmp, index=False)
    tmp.replace(path)
    return path


def ensure_all_datasets(settings: Settings) -> None:
    """Every dataset gets at least an empty, typed partition, so the warehouse builds even before a source
    has delivered anything (a new install, CI, a personal file type never sent)."""
    from copilot import contracts  # local import: contracts imports nothing from here, but keep it lazy

    for dataset, schema in contracts.ALL.items():
        folder = settings.lake_dir / dataset
        if folder.exists() and any(folder.glob("*.parquet")):
            continue
        empty = pd.DataFrame({name: pd.Series(dtype=str(col.dtype)) for name, col in schema.columns.items()})
        write_lake(settings, dataset, "_empty", empty, schema)
