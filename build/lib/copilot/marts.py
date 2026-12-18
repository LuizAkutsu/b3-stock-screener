"""The app reads a handful of small parquet files instead of the warehouse: easy to commit, easy to serve."""

from __future__ import annotations

from pathlib import Path

import duckdb

from copilot.settings import Settings

TABLES = {
    "asset_scores": "select * from mart_asset_scores",
    "contribution_order": "select * from mart_contribution_order",
    "allocation": "select * from mart_allocation",
    "net_worth_monthly": "select * from mart_net_worth_monthly",
    "position_history": "select * from int_position_history",
    "income": """select event_date, ticker, event_type, amount_brl from stg_events
                 where is_cash_income order by event_date""",
    "assets": "select * from assets",
    "prices": """select p.trade_date, p.ticker, p.close from stg_prices p
                 join assets a using (ticker) order by p.trade_date""",
    "freshness": """select (select max(trade_date) from stg_prices) as prices_until,
                           (select max(trade_date) from stg_trades) as last_trade,
                           (select max(ttm_end) from int_company_ttm) as filings_until,
                           now() as exported_at""",
}


def export(settings: Settings, out: str | None = None) -> dict[str, int]:
    folder = Path(out) if out else settings.data_dir / "marts"
    folder.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(settings.warehouse_path))  # same mode as dbt, which may still hold it in-process
    counts = {}
    for name, sql in TABLES.items():
        df = con.sql(sql).df()
        df.to_parquet(folder / f"{name}.parquet", index=False)
        counts[name] = len(df)
    con.close()
    return counts
