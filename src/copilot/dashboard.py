"""Portfolio Copilot dashboard. `main()` renders it from the parquet tables exported by `copilot export-marts`.

Used by app/streamlit_app.py in this repo (demo) and by the private data repo (real portfolio).
"""

from __future__ import annotations

import os
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from copilot.allocation import build_order

REPO = Path(__file__).resolve().parents[2]  # source checkout; deployed apps pass repo_root explicitly


def brl(v: float) -> str:
    if pd.isna(v):
        return "–"
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def pct(v: float, digits: int = 1) -> str:
    return "–" if pd.isna(v) else f"{v * 100:.{digits}f}%"


@st.cache_resource(show_spinner="Building the demo portfolio (first run only, about a minute)...")
def build_demo(repo_root: str) -> Path:
    """Fictional portfolio through the real parsers and dbt, in-process (no shell commands needed)."""
    from dbt.cli.main import dbtRunner

    from copilot.marts import export
    from copilot.settings import get_settings
    from copilot.synthetic import default_window, generate

    root = Path(repo_root)
    os.environ["COPILOT_DATA_DIR"] = str(root / "data" / "demo")
    settings = get_settings()
    if not (settings.data_dir / "marts" / "asset_scores.parquet").exists():
        generate(settings, *default_window())
        project = str(root / "dbt")
        result = dbtRunner().invoke(["build", "--project-dir", project, "--profiles-dir", project, "--quiet"])
        if not result.success:
            raise RuntimeError(f"dbt build failed: {result.exception}")
        export(settings)
    return settings.data_dir / "marts"


@st.cache_data(ttl=600)
def load(folder: str) -> dict[str, pd.DataFrame]:
    return {p.stem: pd.read_parquet(p) for p in Path(folder).glob("*.parquet")}


def main(marts_dir: str | Path | None = None, allow_demo: bool = True, repo_root: str | Path | None = None) -> None:
    try:
        st.set_page_config(page_title="Portfolio Copilot", page_icon="📈", layout="wide")
    except st.errors.StreamlitAPIException:
        pass  # already set by a multipage entry point
    root = Path(repo_root or REPO)
    folder = Path(marts_dir or os.environ.get("COPILOT_MARTS_DIR") or root / "data" / "marts")
    demo = not (folder / "asset_scores.parquet").exists()
    if demo:
        if not allow_demo:
            st.error(f"No exported tables in {folder}. Run the pipeline and `copilot export-marts` first.")
            st.stop()
        folder = build_demo(str(root))
    data = load(str(folder))
    render(data, demo)


def render(data: dict[str, pd.DataFrame], demo: bool) -> None:
    scores = data["asset_scores"]
    # closed positions with no target stay in the history but not on screen
    scores = scores[(scores["quantity"] > 0) | (scores["target_pct"] > 0)].reset_index(drop=True)
    fresh = data["freshness"].iloc[0]

    # ---------------------------------------------------------------- header

    st.title("Portfolio Copilot")
    caption = (f"Official B3 closes until **{pd.Timestamp(fresh['prices_until']):%d/%m/%Y}** · "
               f"last trade {pd.Timestamp(fresh['last_trade']):%d/%m/%Y}")
    if pd.notna(fresh.get("filings_until")):
        caption += f" · CVM filings until {pd.Timestamp(fresh['filings_until']):%m/%Y}"
    st.caption(caption + (" · **demo with a fictional portfolio**" if demo else ""))

    held = scores[scores["quantity"] > 0].copy()
    held["value"] = held["quantity"] * held["last_price"]
    total = held["value"].sum()
    unrealized = ((held["last_price"] - held["avg_price"]) * held["quantity"]).sum()
    income = data["income"]["amount_brl"].sum() if len(data["income"]) else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Portfolio on the exchange", brl(total))
    k2.metric("Unrealized result", brl(unrealized), pct(unrealized / (total - unrealized)) if total else None)
    k3.metric("Dividends and JCP received", brl(income))
    k4.metric("Assets held", f"{len(held)} of {int((scores['target_pct'] > 0).sum())} in the plan")

    tab_overview, tab_order, tab_rank, tab_worth, tab_theses = st.tabs(
        ["Overview", "This month's contribution", "Ranking", "Net worth", "Theses"])

    # ---------------------------------------------------------------- overview

    with tab_overview:
        st.subheader("Weight vs target")
        st.caption("Assets above target are not bought until the rest catches up.")
        wt = scores[["ticker", "asset_class", "weight_pct", "target_pct"]].copy()
        wt["gap"] = wt["target_pct"] - wt["weight_pct"].fillna(0)
        long = wt.melt(id_vars=["ticker", "asset_class", "gap"], value_vars=["weight_pct", "target_pct"],
                       var_name="kind", value_name="share")
        long["kind"] = long["kind"].map({"weight_pct": "Weight", "target_pct": "Target"})
        order = wt.sort_values("gap", ascending=False)["ticker"].tolist()
        chart = (
            alt.Chart(long)
            .mark_bar()
            .encode(
                y=alt.Y("ticker:N", sort=order, title=None),
                x=alt.X("share:Q", axis=alt.Axis(format="%"), title=None),
                yOffset=alt.YOffset("kind:N", sort=["Target", "Weight"]),
                color=alt.Color("kind:N", scale=alt.Scale(domain=["Target", "Weight"], range=["#c7d2de", "#2563eb"]),
                                legend=alt.Legend(orient="top", title=None)),
                tooltip=["ticker", "kind", alt.Tooltip("share:Q", format=".1%")],
            )
            .properties(height=max(320, 26 * len(wt)))
        )
        st.altair_chart(chart, width="stretch")

        st.subheader("By asset class")
        alloc = data["allocation"].copy()
        alloc_view = pd.DataFrame({
            "Class": alloc["asset_class"],
            "Value": alloc["market_value_brl"].map(brl),
            "Weight": alloc["weight_pct"].map(pct),
            "Target": alloc["target_pct"].map(pct),
            "Gap": alloc["gap_pct"].map(pct),
        })
        st.dataframe(alloc_view, hide_index=True, width="stretch")

    # ---------------------------------------------------------------- contribution

    with tab_order:
        default = float(data["contribution_order"]["contribution_brl"].iloc[0]) if len(data["contribution_order"]) \
            else 5000.0
        amount = st.number_input("How much are you investing this month (R$)?", min_value=100.0, step=100.0,
                                 value=default, format="%.2f")
        order_df = build_order(scores, amount)
        if order_df.empty:
            st.info("Every asset is at or above target: nothing to buy with these rules.")
        else:
            spent = order_df["amount_brl"].sum()
            c1, c2, c3 = st.columns(3)
            c1.metric("Assets", len(order_df))
            c2.metric("Spent", brl(spent))
            c3.metric("Left over", brl(amount - spent))
            view = order_df.sort_values("amount_brl", ascending=False)
            st.dataframe(
                pd.DataFrame({
                    "Ticker": view["ticker"],
                    "Class": view["asset_class"],
                    "Shares": view["shares"],
                    "Price": view["last_price"].map(brl),
                    "Amount": view["amount_brl"].map(brl),
                    "Score": view["total_score"],
                    "Gap to target": view["gap_brl"].map(brl),
                }),
                hide_index=True, width="stretch",
                column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=1, format="%.2f")},
            )
            csv = view[["ticker", "shares", "last_price", "amount_brl"]].to_csv(index=False, sep=";", decimal=",")
            st.download_button("Download the order (CSV)", csv, file_name="buy_order.csv", mime="text/csv")
        st.caption("Best total scores among assets below target, split by their gap in R$, whole shares only; "
                   "the leftover buys one more share of the best-ranked asset that still fits.")

    # ---------------------------------------------------------------- ranking

    with tab_rank:
        st.caption("Same formulas as the original spreadsheet: wallet gap, price vs your average price and "
                   "sector-weighted fundamentals from CVM filings.")
        r = scores.sort_values("rank").copy()
        num_cols = ["weight_pct", "target_pct", "price_vs_avg", "p_l", "p_vp", "dividend_yield", "roe", "wallet_score",
                    "avg_price_score", "fund_score", "total_score"]
        r[num_cols] = r[num_cols].apply(pd.to_numeric, errors="coerce")
        table = pd.DataFrame({
            "#": r["rank"],
            "Ticker": r["ticker"],
            "Weight": r["weight_pct"] * 100,
            "Target": r["target_pct"] * 100,
            "vs avg price": r["price_vs_avg"] * 100,
            "P/L": r["p_l"],
            "P/VP": r["p_vp"],
            "DY": r["dividend_yield"] * 100,
            "ROE": r["roe"] * 100,
            "Wallet": r["wallet_score"],
            "Avg price": r["avg_price_score"],
            "Fundamentals": r["fund_score"],
            "Total": r["total_score"],
        })
        def fmt(col: str, spec: str) -> None:
            table[col] = table[col].map(lambda v: "–" if pd.isna(v) else format(v, spec))

        for col, spec in {"Weight": ".1f", "Target": ".1f", "vs avg price": "+.1f", "DY": ".1f", "ROE": ".1f"}.items():
            fmt(col, spec)
            table[col] = table[col].where(table[col] == "–", table[col] + "%")
        fmt("P/L", ".1f")
        fmt("P/VP", ".2f")
        table["#"] = table["#"].astype("Int64")
        styled = table
        st.dataframe(
            styled, hide_index=True, width="stretch", height=36 * (len(r) + 1),
            column_config={c: st.column_config.ProgressColumn(min_value=0, max_value=1, format="%.2f") for c in
                           ("Wallet", "Avg price", "Fundamentals", "Total")},
        )
        st.caption("– means the metric does not apply (ETFs, FIIs without that figure) or the filing is missing; "
                   "without fundamentals the total uses 75% wallet + 25% average price, as in the sheet.")

    # ---------------------------------------------------------------- net worth

    with tab_worth:
        nw = data["net_worth_monthly"]
        if nw.empty:
            st.info("No month-end balances yet. Send the monthly balances form to see net worth over time.")
        else:
            nw = nw.copy()
            nw["month"] = pd.to_datetime(nw["month"])
            last = nw.iloc[-1]
            st.metric("Net worth", brl(last["net_worth_brl"]),
                      brl(last["net_worth_brl"] - nw.iloc[-2]["net_worth_brl"]) if len(nw) > 1 else None)
            stacked = nw.melt(id_vars="month", value_vars=["exchange_brl", "outside_brl"], var_name="where",
                              value_name="brl")
            stacked["where"] = stacked["where"].map({"exchange_brl": "Exchange", "outside_brl": "Outside the exchange"})
            st.altair_chart(
                alt.Chart(stacked).mark_area().encode(
                    x=alt.X("month:T", title=None),
                    y=alt.Y("brl:Q", title="R$", stack=True),
                    color=alt.Color("where:N", legend=alt.Legend(orient="top", title=None)),
                    tooltip=[alt.Tooltip("month:T", format="%m/%Y"), "where", alt.Tooltip("brl:Q", format=",.0f")],
                ).properties(height=320),
                width="stretch",
            )

        inc = data["income"]
        if len(inc):
            st.subheader("Dividends and JCP by month")
            inc = inc.copy()
            inc["month"] = pd.to_datetime(inc["event_date"]).dt.to_period("M").dt.to_timestamp()
            st.altair_chart(
                alt.Chart(inc).mark_bar().encode(
                    x=alt.X("yearmonth(month):O", title=None, axis=alt.Axis(format="%m/%Y", labelAngle=0)),
                    y=alt.Y("sum(amount_brl):Q", title="R$"),
                    color=alt.Color("ticker:N", legend=alt.Legend(orient="right", title=None)),
                    tooltip=["ticker", alt.Tooltip("sum(amount_brl):Q", format=",.2f")],
                ).properties(height=260),
                width="stretch",
            )

    # ---------------------------------------------------------------- theses

    with tab_theses:
        a = data["assets"].merge(scores[["ticker", "weight_pct", "quantity"]], on="ticker", how="left")
        a = a.sort_values("target_pct", ascending=False)
        st.dataframe(
            pd.DataFrame({
                "Ticker": a["ticker"],
                "Class": a["asset_class"],
                "Block": a["block"],
                "Target": a["target_pct"] * 100,
                "Weight": a["weight_pct"].fillna(0) * 100,
                "Thesis": a["thesis"],
            }),
            hide_index=True, width="stretch",
            column_config={c: st.column_config.NumberColumn(format="%.1f%%") for c in ("Target", "Weight")},
        )
