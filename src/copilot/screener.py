"""Public screener page: every listed stock and FII, fundamentals from CVM filings and official B3 closes."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

COLUMNS = {
    "ticker": "Ticker", "name": "Company", "type": "Type", "close": "Price", "avg_volume_brl": "Avg daily volume",
    "market_cap": "Market cap", "p_l": "P/E", "p_vp": "P/B", "dividend_yield": "Dividend yield", "roe": "ROE",
    "roic": "ROIC", "ebit_margin": "EBIT margin", "net_margin": "Net margin", "revenue_cagr": "Revenue CAGR",
    "net_debt_ebit": "Net debt / EBIT", "earnings_yield": "Earnings yield",
}
PCT = ["dividend_yield", "roe", "roic", "ebit_margin", "net_margin", "revenue_cagr", "earnings_yield"]


@st.cache_data(ttl=3600)
def load(folder: str) -> tuple[pd.DataFrame, dict]:
    df = pd.read_parquet(Path(folder) / "screener.parquet")
    macro_path = Path(folder) / "macro.parquet"
    macro = pd.read_parquet(macro_path).iloc[0].to_dict() if macro_path.exists() else {}
    return df, macro


def magic_formula(df: pd.DataFrame) -> pd.Series:
    """Greenblatt: rank by earnings yield (EBIT/EV) and by ROIC, add the ranks; lower is better.
    Banks and insurers are left out, as in the original method: EBIT and EV do not describe them."""
    ok = df["earnings_yield"].gt(0) & df["roic"].gt(0) & ~df["is_financial"].fillna(False).astype(bool)
    ranks = df.loc[ok, "earnings_yield"].rank(ascending=False) + df.loc[ok, "roic"].rank(ascending=False)
    return ranks.rank(method="first").reindex(df.index)


def render(folder: str | Path) -> None:
    path = Path(folder)
    if not (path / "screener.parquet").exists():
        st.info("The market snapshot is not available yet. It is refreshed every weekday night.")
        return
    df, macro = load(str(path))

    st.title("Brazilian stock and REIT screener")
    asof = pd.to_datetime(df["trade_date"]).max()
    st.caption(f"{len(df)} assets · official B3 closes until {asof:%d/%m/%Y} · fundamentals computed from CVM "
               "filings (trailing twelve months) · refreshed every weekday by an automated pipeline")

    if macro:
        m = st.columns(5)

        def fmt(v, suffix="%", d=2):
            return "–" if v is None or pd.isna(v) else f"{v:.{d}f}{suffix}"

        m[0].metric("Selic target", fmt(macro.get("selic_pct")))
        m[1].metric("CDI, 12 months", fmt(macro.get("cdi_12m_pct")))
        m[2].metric("IPCA, 12 months", fmt(macro.get("ipca_12m_pct")))
        m[3].metric("Longest IPCA+ bond", fmt(macro.get("ipca_plus_long_pct")) + (" + IPCA" if macro.get(
            "ipca_plus_long_pct") else ""))
        m[4].metric("USD/BRL", fmt(macro.get("usdbrl"), "", 4))

    with st.sidebar:
        st.header("Filters")
        types = st.multiselect("Type", ["Stock", "Unit", "FII"], default=["Stock", "Unit", "FII"])
        liq = st.select_slider("Min. average daily volume (R$)", options=[0, 100_000, 500_000, 1_000_000,
                               5_000_000, 20_000_000], value=1_000_000,
                               format_func=lambda v: f"{v / 1e6:g} mi" if v >= 1e6 else f"{v / 1e3:g} mil")
        search = st.text_input("Search ticker or name")
        st.subheader("Stocks")
        pe = st.slider("P/E", 0.0, 50.0, (0.0, 50.0), 0.5)
        roe_min = st.slider("Min. ROE (%)", -20, 50, -20)
        nd = st.slider("Max. net debt / EBIT", -5.0, 10.0, 10.0, 0.5)
        st.subheader("All")
        pb_max = st.slider("Max. P/B", 0.0, 10.0, 10.0, 0.1)
        dy_min = st.slider("Min. dividend yield (%)", 0.0, 20.0, 0.0, 0.5)
        ranking = st.radio("Order by", ["Magic formula (Greenblatt)", "Dividend yield", "P/E", "P/B", "ROE",
                                        "Market cap"])

    view = df[df["type"].isin(types) & df["avg_volume_brl"].fillna(0).ge(liq)].copy()
    if search:
        s = search.strip().upper()
        view = view[view["ticker"].str.contains(s) | view["name"].fillna("").str.upper().str.contains(s)]
    is_stock = view["type"] != "FII"
    stock_ok = (view["p_l"].between(*pe) if pe != (0.0, 50.0) else True) & (
        view["roe"].fillna(-9) * 100 >= roe_min if roe_min > -20 else True) & (
        view["net_debt_ebit"].fillna(-99) <= nd if nd < 10 else True)
    view = view[~is_stock | stock_ok]
    if pb_max < 10:
        view = view[view["p_vp"] <= pb_max]
    if dy_min > 0:
        view = view[view["dividend_yield"].fillna(0) * 100 >= dy_min]

    view["magic_rank"] = magic_formula(view)
    order = {"Magic formula (Greenblatt)": ("magic_rank", True), "Dividend yield": ("dividend_yield", False),
             "P/E": ("p_l", True), "P/B": ("p_vp", True), "ROE": ("roe", False), "Market cap": ("market_cap", False)}
    col, asc = order[ranking]
    key = view[col].where(view[col] > 0) if col in ("p_l", "p_vp") else view[col]  # losses and negative book last
    view = view.assign(_k=key).sort_values("_k", ascending=asc, na_position="last").drop(columns="_k")

    st.subheader(f"{len(view)} assets")
    table = view[["magic_rank", *COLUMNS]].rename(columns={**COLUMNS, "magic_rank": "Magic #"})
    for c in PCT:
        table[COLUMNS[c]] = table[COLUMNS[c]] * 100
    st.dataframe(
        table, hide_index=True, width="stretch", height=640,
        column_config={
            "Magic #": st.column_config.NumberColumn(format="%d"),
            "Price": st.column_config.NumberColumn(format="R$ %.2f"),
            "Avg daily volume": st.column_config.NumberColumn(format="compact"),
            "Market cap": st.column_config.NumberColumn(format="compact"),
            "P/E": st.column_config.NumberColumn(format="%.1f"),
            "P/B": st.column_config.NumberColumn(format="%.2f"),
            "Net debt / EBIT": st.column_config.NumberColumn(format="%.1f"),
            **{COLUMNS[c]: st.column_config.NumberColumn(format="%.1f%%") for c in PCT},
        },
    )
    st.download_button("Download (CSV)", view.to_csv(index=False, sep=";", decimal=","), "screener.csv", "text/csv")
    with st.expander("How the numbers are computed"):
        st.markdown(
            "- **Prices**: official end-of-day closes from B3 (COTAHIST).\n"
            "- **Stocks**: trailing-twelve-month income and dividends paid from CVM DFP/ITR filings; market cap from "
            "shares outstanding by class times the official close; ROIC ≈ EBIT × (1 − 34%) / (equity + debt).\n"
            "- **FIIs**: P/B and 12-month yield from the CVM monthly report, matched to the ticker by ISIN.\n"
            "- **Magic formula**: Joel Greenblatt's ranking, the sum of the ranks of earnings yield (EBIT / enterprise "
            "value) and ROIC; banks and insurers are left out, as in the original method.\n\n"
            "Figures are approximations from public filings, for study only. Not investment advice."
        )
