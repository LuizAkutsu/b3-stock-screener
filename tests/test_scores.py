"""Ranking, fair-value references and the monthly order."""

import pandas as pd
import pytest

from copilot import allocation as orders
from copilot import scoring as scores
from copilot.valuation import margins


def test_price_vs_avg_matches_column_L():
    price = pd.Series([12.0, 8.0, 10.0, 10.0])
    avg = pd.Series([10.0, 10.0, 10.0, 0.0])
    out = scores.price_vs_avg(price, avg)
    assert out[0] == pytest.approx(0.2)  # above: price/avg - 1
    assert out[1] == pytest.approx(-0.25)  # below: -(avg/price - 1)
    assert out[2] == 0 and pd.isna(out[3])  # equal; no position


def _frame(**cols):
    base = {"ticker": ["A", "B", "C"], "last_price": [10.0, 10.0, 10.0], "avg_price": [10.0, 12.5, 9.0],
            "target_pct": [0.5, 0.3, 0.2], "weight_pct": [0.4, 0.2, 0.4], "quality_value_score": [0.2, 0.9, 1.0]}
    base.update(cols)
    return pd.DataFrame(base)


def test_priority_is_the_gap_tilted_by_fundamentals():
    out = scores.score(_frame())
    # same 10 pp gap: A x 0.7, B x 1.4; C is above target, so perfect fundamentals still score zero
    assert out.total_score.tolist() == pytest.approx([0.5, 1.0, 0.0])
    assert out["rank"].tolist() == [2, 1, 3]


def test_missing_fund_score_is_neutral_and_average_price_does_not_matter():
    out = scores.score(_frame(quality_value_score=[None, 0.5, 1.0], avg_price=[99.0, 1.0, 9.0]))
    assert out.total_score.tolist() == pytest.approx([1.0, 1.0, 0.0])


def test_fair_value_margins():
    df = pd.DataFrame({"p_l": [15.0, -3.0], "p_vp": [1.5, 1.0], "dividend_yield_5y": [0.07, 0.14],
                       "roe_5y": [0.20, 0.01]})
    out = margins(df, {"ipca_plus_long_pct": 7.0, "ipca_12m_pct": 5.0})
    assert out.graham_margin[0] == pytest.approx(0) and pd.isna(out.graham_margin[1])
    assert out.bazin_margin.tolist() == pytest.approx([0.0, 1.0])
    ke = 1.07 * 1.05 - 1 + 0.05
    assert out.gordon_margin[0] == pytest.approx(0.15 / (ke - 0.05) / 1.5 - 1)
    assert out.gordon_margin[1] == -1  # returns below inflation: no value above zero


def test_order_spends_whole_shares_within_budget_and_follows_the_gap():
    df = pd.DataFrame({"ticker": ["A", "B", "C"], "asset_class": ["Ação"] * 3, "total_score": [1.0, 0.8, 0.1],
                       "last_price": [33.0, 101.0, 7.0], "price_date": [None] * 3, "quantity": [100, 10, 0],
                       "gap_brl": [3000.0, 1000.0, -50.0]})
    out = orders.build_order(df, 1000.0)
    assert "C" not in out.ticker.tolist()  # above target: never bought
    assert (out.shares * out.last_price).sum() <= 1000.0
    assert out.leftover_brl.iloc[0] < out.last_price.min()  # nothing else fits
    assert out.set_index("ticker").shares["A"] > out.set_index("ticker").shares["B"]
