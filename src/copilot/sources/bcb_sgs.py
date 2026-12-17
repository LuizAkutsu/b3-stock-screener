"""Banco Central SGS API: CDI, Selic, IPCA and PTAX."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd

from copilot import contracts
from copilot.http import get_bytes
from copilot.settings import Settings
from copilot.storage import land_raw, write_lake

URL = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados"

SERIES = {
    12: "cdi_daily_pct",
    432: "selic_target_pct_year",
    433: "ipca_monthly_pct",
    1: "usdbrl_ptax_sell",
}

# SGS caps daily series at 10 years per request.
MAX_WINDOW_DAYS = 3650


def parse(payload: bytes, code: int) -> pd.DataFrame:
    data = json.loads(payload)
    df = pd.DataFrame(data)
    if df.empty:
        return pd.DataFrame(columns=list(contracts.bcb_series.columns))
    return pd.DataFrame(
        {
            "series_code": code,
            "series_name": SERIES.get(code, str(code)),
            "ref_date": pd.to_datetime(df["data"], format="%d/%m/%Y"),
            "value": pd.to_numeric(df["valor"]),
        }
    )


def ingest_series(settings: Settings, code: int, start: date, end: date) -> int:
    frames = []
    cursor = start
    while cursor <= end:
        stop = min(cursor + timedelta(days=MAX_WINDOW_DAYS), end)
        params = {"formato": "json", "dataInicial": f"{cursor:%d/%m/%Y}", "dataFinal": f"{stop:%d/%m/%Y}"}
        payload = get_bytes(URL.format(code=code), params=params)
        land_raw(settings, "bcb_sgs", f"sgs_{code}_{cursor:%Y%m%d}_{stop:%Y%m%d}.json", payload)
        frames.append(parse(payload, code))
        cursor = stop + timedelta(days=1)
    df = pd.concat(frames, ignore_index=True).drop_duplicates(["series_code", "ref_date"])
    write_lake(settings, "bcb_series", f"sgs_{code}", df, contracts.bcb_series)
    return len(df)


def ingest_all(settings: Settings, start: date, end: date) -> dict[int, int]:
    return {code: ingest_series(settings, code, start, end) for code in SERIES}
