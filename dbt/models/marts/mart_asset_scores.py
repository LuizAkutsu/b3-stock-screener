"""Asset ranking for the monthly contribution, the same formulas as the original spreadsheet
("Escolha de aporte", columns L and AB to AK).

Wallet score  how far the asset is below its target:   clamp((target - weight) / target, 0, 1)
Avg-price     how cheap it is against your average price (L = price vs average, signed)
              if no asset trades below its average:   (max L - L) / (max L - min L)
              otherwise:                              clamp(-L, 0, 0.2) / 0.2
Fund score    min-max normalized fundamentals with sector weights
              banks, insurers, digital banks: P/VP (lower is better) .2, DY .3, ROE .3, growth .2
              everyone else: EBIT margin .15, ROIC .25, ROE .25, DY .2, growth .15
              (a weight drops out of the denominator when its metric is missing or not positive,
              exactly like the sheet; no P/L means no fund score)
Total         each score min-max normalized again, then
              with fund score:    .5 wallet + .3 avg-price + .2 fund
              without (FII, ETF): .75 wallet + .25 avg-price
              divided by the best total, so the top asset scores 1
"""

import numpy as np
import pandas as pd

FINANCIAL_SECTORS = {"Bancos", "Seguros", "Fintech / Bancos Digitais"}


def _norm(s: pd.Series, value: pd.Series | None = None, reverse: bool = False) -> pd.Series:
    """Min-max over the whole column (blanks ignored), applied to value (defaults to s)."""
    value = s if value is None else value
    lo, hi = s.min(), s.max()
    rng = hi - lo
    if pd.isna(rng) or rng == 0:
        return pd.Series(0.0, index=s.index)
    out = (hi - value) / rng if reverse else (value - lo) / rng
    return out


def price_vs_avg(price: pd.Series, avg: pd.Series) -> pd.Series:
    """Column L of the sheet: positive when above the average price, negative when below."""
    above = price / avg - 1
    below = -(avg / price - 1)
    out = np.where(price > avg, above, np.where(price < avg, below, 0.0))
    return pd.Series(out, index=price.index).where((avg > 0) & price.notna())


def fund_score(f: pd.DataFrame) -> pd.Series:
    pvp, dy, roe, roic, ebit, growth = (f[c] for c in ("p_vp", "dividend_yield", "roe", "roic", "ebit_margin",
                                                        "revenue_cagr"))
    has_pvp, has_growth = pvp.gt(0), growth.gt(0)
    fin = (
        _norm(pvp.where(has_pvp), reverse=True).where(has_pvp, 0) * 0.2
        + _norm(dy).fillna(0) * 0.3
        + _norm(roe).fillna(0) * 0.3
        + _norm(growth.where(has_growth)).where(has_growth, 0) * 0.2
    ) / (0.2 + 0.3 + 0.3 + np.where(has_growth, 0.2, 0))
    has_ebit, has_roic = ebit.gt(0), roic.gt(0)
    other = (
        _norm(ebit.where(has_ebit)).where(has_ebit, 0) * 0.15
        + _norm(roic.where(has_roic)).where(has_roic, 0) * 0.25
        + _norm(roe).fillna(0) * 0.25
        + _norm(dy).fillna(0) * 0.2
        + _norm(growth.where(has_growth)).where(has_growth, 0) * 0.15
    ) / (np.where(has_ebit, 0.15, 0) + 0.25 + 0.25 + 0.2 + np.where(has_growth, 0.15, 0))
    score = pd.Series(np.where(f["sector"].isin(FINANCIAL_SECTORS), fin, other), index=f.index)
    return score.where(f["p_l"].notna())


def score(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["price_vs_avg"] = price_vs_avg(df["last_price"], df["avg_price"])

    has_price = df["last_price"].notna()
    wallet = ((df["target_pct"] - df["weight_pct"]) / df["target_pct"]).clip(0, 1)
    df["wallet_score"] = wallet.where(has_price & df["target_pct"].gt(0))

    L = df["price_vs_avg"]
    if L.min() >= 0:
        avg_p = (L.max() - L.fillna(0)) / max(L.max() - L.min(), 1e-9)
    else:
        avg_p = (-L.fillna(0)).clip(0, 0.2) / 0.2
    df["avg_price_score"] = avg_p.where(df["wallet_score"].notna())

    df["fund_score"] = fund_score(df).where(df["wallet_score"].notna())

    for col in ("wallet_score", "avg_price_score", "fund_score"):
        df[f"n_{col}"] = _norm(df[col]).where(df[col].notna())

    with_fund = 0.5 * df["n_wallet_score"] + 0.3 * df["n_avg_price_score"] + 0.2 * df["n_fund_score"]
    without = 0.75 * df["n_wallet_score"] + 0.25 * df["n_avg_price_score"]
    total = with_fund.where(df["n_fund_score"].notna(), without).where(df["n_avg_price_score"].notna())
    df["total_score"] = total / total.max()
    df["rank"] = df["total_score"].rank(ascending=False, method="first")
    return df


def model(dbt, session):
    dbt.config(materialized="table")
    portfolio = dbt.ref("mart_portfolio").df()
    fundamentals = dbt.ref("int_asset_fundamentals").df().drop(columns=["asset_class"])
    df = portfolio.merge(fundamentals, on="ticker", how="left")
    out = score(df)
    cols = ["rank", "ticker", "asset_class", "sector", "quantity", "avg_price", "last_price", "price_date",
            "weight_pct", "target_pct", "gap_pct", "gap_brl", "price_vs_avg",
            "p_l", "p_vp", "dividend_yield", "roe", "roic", "ebit_margin", "net_margin", "revenue_cagr",
            "wallet_score", "avg_price_score", "fund_score", "n_wallet_score", "n_avg_price_score",
            "n_fund_score", "total_score"]
    return out[cols].sort_values(["rank", "ticker"], na_position="last").reset_index(drop=True)
