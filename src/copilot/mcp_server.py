"""MCP server: the public screener snapshot as read-only tools for any MCP client.

The model never writes SQL and never computes an indicator. It picks a metric from a closed catalog, and every answer
carries the date and the source of the numbers.
"""

from __future__ import annotations

import argparse
import difflib
import os
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

import pandas as pd
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

SNAPSHOTS = Path(os.environ.get("B3_SNAPSHOT_DIR", Path(__file__).resolve().parents[2] / "snapshots"))
SOURCE = "B3 COTAHIST (prices) and CVM open data (filings), via b3-stock-screener"
MAX_ROWS = 50

# metric -> (unit, definition). The only names the model can filter or sort by.
METRICS: dict[str, tuple[str, str]] = {
    "close": ("BRL", "Official end-of-day close."),
    "avg_volume_brl": ("BRL", "Average daily traded volume."),
    "market_cap": ("BRL", "Shares outstanding by class times the official close."),
    "p_l": ("ratio", "Price / earnings, trailing twelve months. Negative when the company has losses."),
    "p_vp": ("ratio", "Price / book value. For FIIs, price / net asset value."),
    "dividend_yield": ("fraction", "Dividends paid over twelve months / price."),
    "roe": ("fraction", "Net income / equity, trailing twelve months."),
    "roic": ("fraction", "EBIT x (1 - 34%) / (equity + debt)."),
    "ebit_margin": ("fraction", "EBIT / revenue."),
    "net_margin": ("fraction", "Net income / revenue."),
    "revenue_cagr": ("fraction", "Compound annual revenue growth."),
    "net_debt_ebit": ("ratio", "Net debt / EBIT. Negative can mean net cash or negative EBIT."),
    "earnings_yield": ("fraction", "EBIT / enterprise value (Greenblatt)."),
    "f_score": ("0-9", "Piotroski F-Score (2000)."),
    "quality_value_score": ("fraction", "Average percentile of value, profitability and strength."),
    "roe_5y": ("fraction", "Five-year average ROE."),
    "dividend_yield_5y": ("fraction", "Five-year average dividend yield."),
}
Metric = Literal[tuple(METRICS)]  # type: ignore[valid-type]
AssetType = Literal["Stock", "Unit", "FII", "ETF", "BDR"]
READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


class Filter(BaseModel):
    metric: Metric
    min: float | None = Field(None, description="Inclusive. Fractions, not percentages: 10% is 0.10.")
    max: float | None = Field(None, description="Inclusive. Fractions, not percentages: 10% is 0.10.")


class Result(BaseModel):
    prices_as_of: str
    source: str = SOURCE
    total_matches: int
    rows: list[dict[str, Any]]
    notes: list[str] = []


mcp = MCPServer(
    "b3-stock-screener",
    version=version("b3-stock-screener"),
    instructions=(
        "Fundamentals of assets listed on B3, the Brazilian exchange. Read only. Always quote prices_as_of. "
        "A null metric means it could not be computed: say so, never estimate it. Not investment advice."
    ),
)


@lru_cache(maxsize=1)
def _read(mtime: float) -> pd.DataFrame:
    return pd.read_parquet(SNAPSHOTS / "screener.parquet")


def _load() -> pd.DataFrame:
    path = SNAPSHOTS / "screener.parquet"
    if not path.exists():
        raise ToolError("The market snapshot is not available. Do not answer from memory.")
    return _read(path.stat().st_mtime)


def _rows(df: pd.DataFrame, metrics: list[str]) -> list[dict[str, Any]]:
    out = []
    for rec in df[["ticker", "name", "type", "ttm_end", *metrics]].to_dict("records"):
        end = rec.pop("ttm_end")
        rec = {k: None if pd.isna(v) else round(float(v), 4) if k in METRICS else v for k, v in rec.items()}
        out.append(rec | {"fundamentals_as_of": None if pd.isna(end) else f"{end:%Y-%m-%d}"})
    return out


def _result(rows: pd.DataFrame, metrics: list[str], total: int, notes: list[str] | None = None) -> Result:
    return Result(prices_as_of=f"{_load()['trade_date'].max():%Y-%m-%d}", total_matches=total,
                  rows=_rows(rows, metrics), notes=notes or [])


def _pick(tickers: list[str]) -> pd.DataFrame:
    df = _load().set_index("ticker", drop=False)
    wanted = list(dict.fromkeys(t.strip().upper().removesuffix(".SA") for t in tickers))
    for t in wanted:
        if t not in df.index:
            close = difflib.get_close_matches(t, df.index, n=3)
            raise ToolError(f"Unknown ticker {t}. Close matches: {', '.join(close) or 'none'}. "
                            "Use search_assets to find it by name.")
    return df.loc[wanted]


@mcp.tool(annotations=READ_ONLY)
def search_assets(query: Annotated[str, Field(min_length=2)]) -> Result:
    """Find tickers by company name or part of the ticker. Use it first when the user names a company."""
    df, q = _load(), query.strip().upper()
    hit = df[df["ticker"].str.contains(q, regex=False) | df["name"].str.upper().str.contains(q, regex=False)]
    return _result(hit.nlargest(10, "avg_volume_brl"), ["close", "avg_volume_brl"], len(hit))


@mcp.tool(annotations=READ_ONLY)
def compare_assets(tickers: Annotated[list[str], Field(min_length=1, max_length=8)]) -> Result:
    """All metrics for one to eight tickers, side by side."""
    df = _pick(tickers)
    notes = [f"{t}: bank or insurer, EBIT-based metrics do not describe it."
             for t in df.loc[df["is_financial"], "ticker"]]
    return _result(df, list(METRICS), len(df), notes)


@mcp.tool(annotations=READ_ONLY)
def screen_assets(
    filters: Annotated[list[Filter], Field(max_length=10)],
    sort_by: Metric = "quality_value_score",
    descending: bool = True,
    types: list[AssetType] = ["Stock", "Unit"],  # noqa: B006
    min_avg_volume_brl: Annotated[float, Field(ge=0)] = 500_000,
    limit: Annotated[int, Field(ge=1, le=MAX_ROWS)] = 10,
) -> Result:
    """Filter the whole market by metric ranges and rank it. All filters apply together."""
    df = _load()
    view = df[df["type"].isin(types) & df["avg_volume_brl"].fillna(0).ge(min_avg_volume_brl)]
    notes = [f"Only {', '.join(types)} with average daily volume of at least R$ {min_avg_volume_brl:,.0f}."]
    for f in filters:
        if f.min is None and f.max is None:
            raise ToolError(f"Filter on {f.metric} needs min or max.")
        if f.min is not None and f.max is not None and f.min > f.max:
            raise ToolError(f"Filter on {f.metric} has min above max.")
        missing = int(view[f.metric].isna().sum())
        if missing:
            notes.append(f"{missing} assets left out: no {f.metric}.")
        if f.metric in ("p_l", "p_vp") and f.min is None:
            view = view[view[f.metric].gt(0)]
            notes.append(f"Negative {f.metric} left out: a loss is not a low multiple.")
        lo = float("-inf") if f.min is None else f.min
        hi = float("inf") if f.max is None else f.max
        view = view[view[f.metric].between(lo, hi)]
    top = view.sort_values(sort_by, ascending=not descending, na_position="last").head(limit)
    shown = list(dict.fromkeys([sort_by, *(f.metric for f in filters), "close", "avg_volume_brl"]))
    return _result(top, shown, len(view), notes)


@mcp.resource("b3://metrics", mime_type="text/markdown")
def metric_catalog() -> str:
    """Definition and unit of every metric."""
    return "\n".join(f"- **{k}** ({unit}): {text}" for k, (unit, text) in METRICS.items())


@mcp.prompt()
def company_review(ticker: str) -> str:
    """A structured reading of one company."""
    return (f"Use compare_assets on {ticker}. Cover valuation, profitability, debt and growth, in that order. Quote "
            "the dates of prices and fundamentals, list what is missing, and do not recommend buying or selling.")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--http", action="store_true", help="Streamable HTTP instead of stdio")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args()
    if a.http:
        mcp.run(transport="streamable-http", host="127.0.0.1", port=a.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
