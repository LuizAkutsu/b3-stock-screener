"""The scoring rules must match the original spreadsheet, formula by formula."""

import importlib.util
import pathlib

import pandas as pd
import pytest


def _load(name):
    path = pathlib.Path(__file__).parents[1] / "dbt" / "models" / "marts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scores = _load("mart_asset_scores")
orders = _load("mart_contribution_order")


def test_price_vs_avg_matches_column_L():
    price = pd.Series([12.0, 8.0, 10.0, 10.0])
    avg = pd.Series([10.0, 10.0, 10.0, 0.0])
    out = scores.price_vs_avg(price, avg)
    assert out[0] == pytest.approx(0.2)  # above: price/avg - 1
    assert out[1] == pytest.approx(-0.25)  # below: -(avg/price - 1)
    assert out[2] == 0 and pd.isna(out[3])  # equal; no position


def _frame(**cols):
    base = {"ticker": ["A", "B", "C"], "sector": ["Energia", "Energia", "Bancos"], "last_price": [10.0, 10.0, 10.0],
            "avg_price": [10.0, 12.5, 9.0], "target_pct": [0.5, 0.3, 0.2], "weight_pct": [0.25, 0.3, 0.45],
            "p_l": [8.0, 10.0, 6.0], "p_vp": [1.0, 2.0, 1.5], "dividend_yield": [0.05, 0.08, 0.1],
            "roe": [0.15, 0.2, 0.18], "roic": [0.12, 0.1, None], "ebit_margin": [0.3, 0.2, None],
            "revenue_cagr": [0.05, 0.1, -0.01]}
    base.update(cols)
    return pd.DataFrame(base)


def test_wallet_score_is_the_relative_gap_clamped():
    out = scores.score(_frame())
    assert out.wallet_score.tolist() == pytest.approx([0.5, 0.0, 0.0])


def test_avg_price_score_uses_the_cheapness_branch_when_something_is_below_average():
    out = scores.score(_frame())
    # B trades 20% below its average -> -L = 0.25, capped at 0.2 -> 1.0; A at its average -> 0; C above -> 0
    assert out.avg_price_score.tolist() == pytest.approx([0.0, 1.0, 0.0])


def test_bank_uses_the_financial_weights_and_skips_missing_growth():
    out = scores.score(_frame())
    # C: P/VP 1.5 within [1, 2] reversed -> .5; DY max -> 1; ROE .18 in [.15, .2] -> .6; growth < 0 drops out
    expected = (0.5 * 0.2 + 1.0 * 0.3 + 0.6 * 0.3) / (0.2 + 0.3 + 0.3)
    assert out.fund_score[2] == pytest.approx(expected)


def test_no_fund_score_without_p_l_and_the_75_25_rule():
    out = scores.score(_frame(p_l=[None, None, None]))
    assert out.fund_score.isna().all()
    assert out.total_score.max() == pytest.approx(1.0)


def test_order_spends_whole_shares_within_budget_and_follows_the_gap():
    df = pd.DataFrame({"ticker": ["A", "B", "C"], "asset_class": ["Ação"] * 3, "total_score": [1.0, 0.8, 0.1],
                       "last_price": [33.0, 101.0, 7.0], "price_date": [None] * 3, "quantity": [100, 10, 0],
                       "gap_brl": [3000.0, 1000.0, -50.0]})
    out = orders.build_order(df, 1000.0)
    assert "C" not in out.ticker.tolist()  # above target: never bought
    assert (out.shares * out.last_price).sum() <= 1000.0
    assert out.leftover_brl.iloc[0] < out.last_price.min()  # nothing else fits
    assert out.set_index("ticker").shares["A"] > out.set_index("ticker").shares["B"]
