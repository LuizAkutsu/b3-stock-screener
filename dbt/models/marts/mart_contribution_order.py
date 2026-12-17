"""This month's buy order.

1. How many assets: ceil(contribution / (portfolio + contribution) x 100) + 2, as in the sheet ("Qtd Tickers").
2. Which: the best total scores among assets still below target.
3. How much: split the contribution in proportion to each one's gap to target (in R$).
4. Whole shares only (rounded down); the leftover buys one more share of the best-ranked asset that still
   fits, until nothing fits. Every share counts: the fractional market accepts single units.

The contribution comes from the COPILOT_CONTRIBUTION environment variable (R$, default 5000).
"""

import math

import pandas as pd


def build_order(scores: pd.DataFrame, contribution: float) -> pd.DataFrame:
    portfolio = (scores["quantity"] * scores["last_price"]).sum()
    n = math.ceil(contribution / (portfolio + contribution) * 100) + 2
    pool = scores[scores["total_score"].notna() & scores["last_price"].gt(0) & scores["gap_brl"].gt(0)]
    picks = pool.sort_values("total_score", ascending=False).head(n).copy()
    if picks.empty:
        return picks.assign(planned_brl=[], shares=[], amount_brl=[], leftover_brl=[])

    picks["planned_brl"] = contribution * picks["gap_brl"] / picks["gap_brl"].sum()
    picks["shares"] = (picks["planned_brl"] // picks["last_price"]).astype(int)
    left = contribution - (picks["shares"] * picks["last_price"]).sum()
    while True:
        fits = picks[picks["last_price"] <= left + 1e-9]
        if fits.empty:
            break
        best = fits["total_score"].idxmax()
        picks.loc[best, "shares"] += 1
        left -= picks.loc[best, "last_price"]
    picks["amount_brl"] = picks["shares"] * picks["last_price"]
    picks["leftover_brl"] = round(left, 2)
    return picks


def model(dbt, session):
    dbt.config(materialized="table", contribution=5000)
    import os

    contribution = float(os.environ.get("COPILOT_CONTRIBUTION", dbt.config.get("contribution")))
    scores = dbt.ref("mart_asset_scores").df()
    order = build_order(scores, contribution)
    order["contribution_brl"] = contribution
    cols = ["ticker", "asset_class", "total_score", "last_price", "price_date", "gap_brl", "planned_brl",
            "shares", "amount_brl", "leftover_brl", "contribution_brl"]
    return order[cols].sort_values("amount_brl", ascending=False).reset_index(drop=True)
