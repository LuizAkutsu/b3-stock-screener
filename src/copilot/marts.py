"""The app reads a handful of small parquet files instead of the warehouse: easy to commit, easy to serve."""

from __future__ import annotations

from pathlib import Path

import duckdb

from copilot.settings import Settings
from copilot.valuation import margins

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


def macro_snapshot(settings: Settings) -> dict[str, float | str | None]:
    """Selic target, CDI and IPCA over 12 months, USD/BRL and the longest Tesouro IPCA+ real rate."""
    lake = settings.lake_dir
    con = duckdb.connect()
    out: dict[str, float | str | None] = {}

    def one(sql: str):
        try:
            rows = con.execute(sql).fetchall()
            return rows[0][0] if rows else None
        except (duckdb.Error, IndexError):
            return None

    bcb = f"read_parquet('{lake}/bcb_series/*.parquet', union_by_name=true)"
    out["selic_pct"] = one(f"select value from {bcb} where series_code = 432 order by ref_date desc limit 1")
    out["cdi_12m_pct"] = one(f"""select (exp(sum(ln(1 + value / 100))) - 1) * 100 from {bcb}
        where series_code = 12
          and ref_date > (select max(ref_date) from {bcb} where series_code = 12) - interval 1 year""")
    out["ipca_12m_pct"] = one(f"""select (exp(sum(ln(1 + value / 100))) - 1) * 100 from (
        select value from {bcb} where series_code = 433 order by ref_date desc limit 12)""")
    out["usdbrl"] = one(f"select value from {bcb} where series_code = 1 order by ref_date desc limit 1")
    td = f"read_parquet('{lake}/tesouro_bonds/*.parquet', union_by_name=true)"
    out["ipca_plus_long_pct"] = one(f"""select rate_buy from {td} where bond_type = 'Tesouro IPCA+'
        and base_date = (select max(base_date) from {td}) order by maturity desc limit 1""")
    out["as_of"] = one(f"select max(ref_date)::varchar from {bcb}")
    return out


MIN_PUBLIC_ROWS = 1000  # the whole market has ~1,500 assets; far fewer means demo data or a broken source


def export_public(settings: Settings, out: str | Path, min_rows: int = MIN_PUBLIC_ROWS) -> dict[str, int]:
    """Public, non-personal snapshot for the screener app: market-wide fundamentals and macro rates."""
    import pandas as pd

    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(settings.warehouse_path))
    screener = con.sql("select * from mart_screener order by ticker").df()
    con.close()
    with_fundamentals = int(screener["p_vp"].notna().sum())
    if len(screener) < min_rows or with_fundamentals < min_rows // 4:
        raise RuntimeError(f"refusing to publish: {len(screener)} assets, {with_fundamentals} with fundamentals")
    macro, macro_file = macro_snapshot(settings), folder / "macro.parquet"
    if macro_file.exists():  # a source that is down today keeps its last published value
        last = pd.read_parquet(macro_file).iloc[0].to_dict()
        macro = {k: last.get(k) if v is None else v for k, v in macro.items()}
    pd.DataFrame([macro]).to_parquet(macro_file, index=False)
    screener = screener.join(margins(screener, macro))
    screener.to_parquet(folder / "screener.parquet", index=False)
    # Drop-in for the Fundamentus table in Google Sheets: same headers, fractions (0.1248 = 12.48%), dot decimals.
    # =IMPORTDATA("https://raw.githubusercontent.com/LuizAkutsu/b3-stock-screener/main/snapshots/fundamentus.csv";
    #             ",";"en_US")
    fundamentus = pd.DataFrame({
        "Papel": screener["ticker"], "Cotação": screener["close"], "P/L": screener["p_l"],
        "P/VP": screener["p_vp"], "Div.Yield": screener["dividend_yield"], "Mrg Ebit": screener["ebit_margin"],
        "Mrg. Líq.": screener["net_margin"], "ROIC": screener["roic"], "ROE": screener["roe"],
        "Liq.2meses": screener["avg_volume_brl"], "Dív.Líq/ Patrim.": screener["net_debt_equity"],
        "Cresc. Rec.5a": screener["revenue_cagr"], "Data": screener["trade_date"].astype(str).str[:10],
        # beyond Fundamentus: the evidence-based score (int_company_score.sql) and what goes into it
        "Score": screener["quality_value_score"], "Score Valor": screener["value_score"],
        "Score Rentab.": screener["profitability_score"], "Score Solidez": screener["strength_score"],
        "F-Score": screener["f_score"], "F-Score sinais": screener["f_signals"],
        "EBIT/EV": screener["earnings_yield"], "Lucro Bruto/Ativos": screener["gross_profitability"],
        "Cresc. Ativos": screener["asset_growth"],
        "Empresa": screener["name"], "Tipo": screener["type"].map(
            {"Stock": "Ação", "Unit": "Unit", "FII": "FII", "ETF": "ETF", "BDR": "BDR"}),
        # new columns go at the end: the sheet's formulas address this table by position range
        "Margem Graham": screener["graham_margin"], "Margem Bazin": screener["bazin_margin"],
        "Margem Gordon": screener["gordon_margin"], "DY médio 5a": screener["dividend_yield_5y"],
        "ROE médio 5a": screener["roe_5y"],
    })
    fundamentus.round(6).to_csv(folder / "fundamentus.csv", index=False, encoding="utf-8")
    return {"screener": len(screener)}
