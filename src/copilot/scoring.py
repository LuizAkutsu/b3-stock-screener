"""Asset ranking for the monthly contribution.

priority = gap to target x (0.5 + fund score), divided by the best one, so the top asset scores 1

Gap to target  target weight - current weight, never negative: new money goes to what is underweight, and an asset
               above its target scores 0 whatever its fundamentals
Fund score     0 to 1, from the warehouse: quality and value for companies, price-to-NAV and yield for FIIs.
               Assets without one (ETFs, BDRs) are neutral, 0.5
Tilt           fundamentals move the priority by at most 50% either way. The limit is a judgement call

The distance to your average price is shown but does not count: what you paid says nothing about what the asset is
worth, and rewarding losers feeds the disposition effect (Shefrin & Statman 1985; Odean 1998).
"""

import numpy as np
import pandas as pd

NEUTRAL = 0.5


def price_vs_avg(price: pd.Series, avg: pd.Series) -> pd.Series:
    """Positive when above the average price, negative when below (column L of the original sheet)."""
    above = price / avg - 1
    below = -(avg / price - 1)
    out = np.where(price > avg, above, np.where(price < avg, below, 0.0))
    return pd.Series(out, index=price.index).where((avg > 0) & price.notna())


def score(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["price_vs_avg"] = price_vs_avg(df["last_price"], df["avg_price"])
    planned = df["last_price"].notna() & df["target_pct"].gt(0)
    df["gap_score"] = (df["target_pct"] - df["weight_pct"]).clip(lower=0).where(planned)
    df["fund_score"] = df["quality_value_score"].astype(float).where(planned)
    raw = df["gap_score"] * (0.5 + df["fund_score"].fillna(NEUTRAL))
    best = raw.max()
    df["total_score"] = raw / best if best > 0 else raw
    df["rank"] = df["total_score"].rank(ascending=False, method="first")
    return df
