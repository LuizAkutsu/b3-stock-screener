"""Your own files, dropped in data/inbox/:

* B3 Área do Investidor > Extratos > Negociação   (trades)
* B3 Área do Investidor > Extratos > Movimentação (dividends, JCP, splits, transfers)
* balances_YYYY-MM.csv                             (month, institution, bucket, balance_brl)

Each file is identified by its headers, stored raw, validated and written to the lake. Overlapping exports
are safe: every row gets a deterministic id, and the warehouse keeps one copy per id.
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from copilot import contracts
from copilot.settings import Settings
from copilot.storage import ContractViolation, land_raw, write_lake

TRADE_HEADERS = {"Data do Negócio", "Tipo de Movimentação", "Código de Negociação", "Quantidade", "Preço"}
EVENT_HEADERS = {"Entrada/Saída", "Data", "Movimentação", "Produto"}
BALANCE_HEADERS = {"month", "institution", "bucket", "balance_brl"}

_FRACTIONAL = re.compile(r"^([A-Z]{4}\d{1,2})F$")


def normalize_ticker(value: str | None) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    t = str(value).strip().upper().split(" ")[0]
    m = _FRACTIONAL.match(t)
    return m.group(1) if m else t


def _num(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().replace({"-": None, "": None, "nan": None})
    s = s.str.replace("R$", "", regex=False).str.strip()
    # B3 exports use either 1.234,56 (text) or real numbers (xlsx); handle both.
    has_comma = s.str.contains(",", na=False)
    s = s.where(~has_comma, s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    return pd.to_numeric(s, errors="coerce")


def _date(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, dayfirst=True, errors="coerce")


def _stable_ids(df: pd.DataFrame, key_cols: list[str], prefix: str) -> pd.Series:
    """Deterministic id per row; identical rows on the same day get #1, #2... so real repeats survive."""
    key = df[key_cols].apply(lambda r: "|".join("" if pd.isna(x) else str(x) for x in r), axis=1)
    occurrence = key.groupby(key).cumcount().astype(str)
    return (key + "#" + occurrence).map(lambda k: prefix + hashlib.sha1(k.encode()).hexdigest()[:20])


def parse_trades(df: pd.DataFrame) -> pd.DataFrame:
    side = df["Tipo de Movimentação"].str.strip().str.lower().map({"compra": "buy", "venda": "sell"})
    out = pd.DataFrame(
        {
            "trade_date": _date(df["Data do Negócio"]),
            "side": side,
            "ticker": df["Código de Negociação"].map(normalize_ticker),
            "quantity": _num(df["Quantidade"]),
            "price": _num(df["Preço"]),
            "broker": df.get("Instituição"),
        }
    )
    out["amount_brl"] = _num(df["Valor"]) if "Valor" in df.columns else out["quantity"] * out["price"]
    out["trade_id"] = _stable_ids(out, ["trade_date", "side", "ticker", "quantity", "price", "broker"], "t_")
    return out[list(contracts.investor_trades.columns)]


EVENT_TYPES = {
    "rendimento": "income",
    "dividendo": "dividend",
    "juros sobre capital próprio": "jcp",
    "desdobro": "split",
    "grupamento": "reverse_split",
    "bonificação em ativos": "bonus_shares",
    "fração em ativos": "fraction",
    "leilão de fração": "fraction_auction",
    "atualização": "update",
    "amortização": "amortization",
    "resgate": "redemption",
    "transferência - liquidação": "settlement",
    "transferência": "transfer",
}


def parse_events(df: pd.DataFrame) -> pd.DataFrame:
    kind = df["Movimentação"].str.strip().str.lower()
    out = pd.DataFrame(
        {
            "event_date": _date(df["Data"]),
            "direction": df["Entrada/Saída"].str.strip().str.lower().map(
                {"credito": "in", "crédito": "in", "debito": "out", "débito": "out"}),
            "event_type": kind.map(EVENT_TYPES).fillna(kind),
            "ticker": df["Produto"].map(normalize_ticker),
            "quantity": _num(df["Quantidade"]) if "Quantidade" in df.columns else None,
            "unit_price": _num(df["Preço unitário"]) if "Preço unitário" in df.columns else None,
            "amount_brl": _num(df["Valor da Operação"]) if "Valor da Operação" in df.columns else None,
            "broker": df.get("Instituição"),
        }
    )
    out["event_id"] = _stable_ids(
        out, ["event_date", "direction", "event_type", "ticker", "quantity", "amount_brl", "broker"], "e_")
    return out[list(contracts.investor_events.columns)]


def parse_balances(df: pd.DataFrame) -> pd.DataFrame:
    out = df[list(BALANCE_HEADERS)].copy()
    out["month"] = pd.to_datetime(out["month"]).dt.to_period("M").dt.to_timestamp()
    out["balance_brl"] = _num(out["balance_brl"])
    out["institution"] = out["institution"].str.strip()
    out["bucket"] = out["bucket"].str.strip().str.lower()
    return out[list(contracts.balances.columns)]


def _read_any(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in {".xlsx", ".xls"}:
        return pd.read_excel(path, dtype=str)
    data = path.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sep = ";" if text.count(";") > text.count(",") else ","
    return pd.read_csv(io.StringIO(text), sep=sep, dtype=str)


@dataclass
class InboxResult:
    file: str
    kind: str
    rows: int


def ensure_datasets(settings: Settings) -> None:
    """Give every personal dataset at least an empty, typed partition, so the warehouse builds before the first
    file of that kind arrives (e.g. no balances form sent yet)."""
    for dataset in ("investor_trades", "investor_events", "balances"):
        folder = settings.lake_dir / dataset
        if folder.exists() and any(folder.glob("*.parquet")):
            continue
        schema = contracts.ALL[dataset]
        empty = pd.DataFrame({name: pd.Series(dtype=str(col.dtype)) for name, col in schema.columns.items()})
        write_lake(settings, dataset, "_empty", empty, schema)


def process_inbox(settings: Settings) -> list[InboxResult]:
    """Load every new file in the inbox. Valid files move to inbox/processed, broken ones to quarantine."""
    results: list[InboxResult] = []
    processed = settings.inbox_dir / "processed"
    processed.mkdir(exist_ok=True)
    for path in sorted(p for p in settings.inbox_dir.iterdir() if p.is_file() and not p.name.startswith(".")):
        df = _read_any(path)
        df.columns = [str(c).strip() for c in df.columns]
        cols = set(df.columns)
        if TRADE_HEADERS <= cols:
            kind, dataset, parsed = "trades", "investor_trades", parse_trades(df)
        elif EVENT_HEADERS <= cols:
            kind, dataset, parsed = "events", "investor_events", parse_events(df)
        elif BALANCE_HEADERS <= cols:
            kind, dataset, parsed = "balances", "balances", parse_balances(df)
        else:
            target = settings.quarantine_dir / "inbox"
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), target / path.name)
            raise ContractViolation(f"{path.name}: unknown file layout, columns={sorted(cols)}")
        raw = land_raw(settings, f"inbox_{kind}", path.name, path.read_bytes())
        write_lake(settings, dataset, raw.sha256[:16], parsed, contracts.ALL[dataset], source_sha256=raw.sha256)
        shutil.move(str(path), processed / path.name)
        results.append(InboxResult(path.name, kind, len(parsed)))
    ensure_datasets(settings)
    return results
