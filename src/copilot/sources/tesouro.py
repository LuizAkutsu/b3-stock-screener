"""Tesouro Transparente: daily rates and prices of every Tesouro Direto bond (open data, CSV)."""

from __future__ import annotations

import io
import os

import pandas as pd

from copilot import contracts
from copilot.http import get_bytes
from copilot.settings import Settings
from copilot.storage import land_raw, write_lake

DEFAULT_URL = (
    "https://www.tesourotransparente.gov.br/ckan/dataset/df56aa42-484a-4a59-8184-7676580c81e3/"
    "resource/796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv"
)

COLUMNS = {
    "Tipo Titulo": "bond_type",
    "Data Vencimento": "maturity",
    "Data Base": "base_date",
    "Taxa Compra Manha": "rate_buy",
    "Taxa Venda Manha": "rate_sell",
    "PU Compra Manha": "pu_buy",
    "PU Venda Manha": "pu_sell",
    "PU Base Manha": "pu_base",
}


def parse(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content), sep=";", decimal=",", encoding="latin-1", dtype=str)
    df = df.rename(columns=COLUMNS)[list(COLUMNS.values())]
    for col in ("maturity", "base_date"):
        df[col] = pd.to_datetime(df[col], format="%d/%m/%Y")
    for col in ("rate_buy", "rate_sell", "pu_buy", "pu_sell", "pu_base"):
        df[col] = pd.to_numeric(df[col].str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
                                errors="coerce")
    return df.drop_duplicates(["bond_type", "maturity", "base_date"])


def ingest(settings: Settings) -> int:
    url = os.environ.get("TESOURO_URL", DEFAULT_URL)
    content = get_bytes(url, timeout=180)
    raw = land_raw(settings, "tesouro", "PrecoTaxaTesouroDireto.csv", content)
    df = parse(content)
    write_lake(settings, "tesouro_bonds", "all", df, contracts.tesouro_bonds, source_sha256=raw.sha256)
    return len(df)
