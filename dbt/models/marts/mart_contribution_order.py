"""This month's buy order. The rules live in copilot.allocation (shared with the app)."""

from copilot.allocation import build_order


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
