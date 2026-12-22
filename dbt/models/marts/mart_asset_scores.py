"""Asset ranking for the monthly contribution. The rules live in copilot.scoring (shared with the app)."""

from copilot.scoring import score


def model(dbt, session):
    dbt.config(materialized="table")
    portfolio = dbt.ref("mart_portfolio").df()
    fundamentals = dbt.ref("int_asset_fundamentals").df().drop(columns=["asset_class"])
    df = portfolio.merge(fundamentals, on="ticker", how="left")
    out = score(df)
    cols = ["rank", "ticker", "asset_class", "sector", "quantity", "avg_price", "last_price", "price_date",
            "weight_pct", "target_pct", "gap_pct", "gap_brl", "price_vs_avg",
            "p_l", "p_vp", "dividend_yield", "roe", "roic", "ebit_margin", "net_margin", "revenue_cagr",
            "value_score", "profitability_score", "strength_score", "f_score",
            "wallet_score", "avg_price_score", "fund_score", "n_wallet_score", "n_avg_price_score",
            "n_fund_score", "total_score"]
    return out[cols].sort_values(["rank", "ticker"], na_position="last").reset_index(drop=True)
