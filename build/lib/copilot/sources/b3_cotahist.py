"""B3 COTAHIST: official end-of-day prices for every listed security.

Fixed-width layout (245 chars per line), documented by B3 in "SeriesHistoricas_Layout.pdf".
Prices come with two implied decimals. Daily file: COTAHIST_DDDMMAAAA.ZIP.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pandas as pd

from copilot import contracts
from copilot.http import SourceUnavailable, get_bytes
from copilot.settings import Settings
from copilot.storage import land_raw, write_lake

BASE_URL = "https://bvmf.bmfbovespa.com.br/InstDados/SerHist"

# (name, start, end) using B3's 1-based inclusive positions
FIELDS = [
    ("tipreg", 1, 2),
    ("datpre", 3, 10),
    ("codbdi", 11, 12),
    ("codneg", 13, 24),
    ("tpmerc", 25, 27),
    ("nomres", 28, 39),
    ("especi", 40, 49),
    ("preabe", 57, 69),
    ("premax", 70, 82),
    ("premin", 83, 95),
    ("premed", 96, 108),
    ("preult", 109, 121),
    ("totneg", 148, 152),
    ("quatot", 153, 170),
    ("voltot", 171, 188),
    ("codisi", 231, 242),
]

# Cash market only: stocks, units, FIIs, ETFs and BDRs all trade under market type 010.
CASH_MARKET = "010"


def parse(text: str) -> pd.DataFrame:
    rows = []
    for line in text.splitlines():
        if not line.startswith("01"):
            continue  # header (00) and trailer (99)
        rec = {name: line[a - 1 : b].strip() for name, a, b in FIELDS}
        if rec["tpmerc"] != CASH_MARKET:
            continue
        rows.append(rec)
    if not rows:
        return pd.DataFrame(columns=list(contracts.b3_prices_daily.columns))
    raw = pd.DataFrame(rows)

    def price(col: str) -> pd.Series:
        return raw[col].astype("int64") / 100.0

    return pd.DataFrame(
        {
            "trade_date": pd.to_datetime(raw["datpre"], format="%Y%m%d"),
            "ticker": raw["codneg"],
            "bdi_code": raw["codbdi"],
            "market_type": raw["tpmerc"],
            "short_name": raw["nomres"],
            "isin": raw["codisi"].replace("", None),
            "open": price("preabe"),
            "high": price("premax"),
            "low": price("premin"),
            "close": price("preult"),
            "avg": price("premed"),
            "trades": raw["totneg"].astype("int64"),
            "quantity": raw["quatot"].astype("int64"),
            "volume_brl": price("voltot"),
        }
    )


def daily_url(day: date) -> str:
    return f"{BASE_URL}/COTAHIST_D{day:%d%m%Y}.ZIP"


def ingest_day(settings: Settings, day: date) -> int:
    """Download, store raw, validate and write one trading day. Returns rows written (0 = no session)."""
    try:
        content = get_bytes(daily_url(day))
    except SourceUnavailable:
        return 0
    if not content.startswith(b"PK"):
        # B3 answers non-trading days with an HTML page instead of a 404.
        return 0
    raw = land_raw(settings, "b3_cotahist", f"COTAHIST_D{day:%d%m%Y}.ZIP", content, {"day": day.isoformat()})
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        name = zf.namelist()[0]
        text = zf.read(name).decode("latin-1")
    df = parse(text)
    if df.empty:
        return 0
    write_lake(settings, "b3_prices_daily", f"{day:%Y-%m-%d}", df, contracts.b3_prices_daily,
               source_sha256=raw.sha256)
    return len(df)
