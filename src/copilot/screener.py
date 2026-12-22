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
    "quality_value_score": "Quality & value score", "value_score": "Value score",
    "profitability_score": "Profitability score", "strength_score": "Strength score", "f_score": "F-Score",
    "gross_profitability": "Gross profit / assets", "asset_growth": "Asset growth",
    "graham_margin": "Graham margin", "bazin_margin": "Bazin margin", "gordon_margin": "Gordon margin",
    "roe_5y": "ROE (5y avg)", "dividend_yield_5y": "Dividend yield (5y avg)",
}
PCT = ["dividend_yield", "roe", "roic", "ebit_margin", "net_margin", "revenue_cagr", "earnings_yield",
       "quality_value_score", "value_score", "profitability_score", "strength_score",
       "gross_profitability", "asset_growth", "graham_margin", "bazin_margin", "gordon_margin", "roe_5y",
       "dividend_yield_5y"]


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

    st.title("B3 Stock Screener")
    asof = pd.to_datetime(df["trade_date"]).max()
    st.caption(f"{len(df)} stocks, FIIs, ETFs and BDRs · official B3 closes until {asof:%d/%m/%Y} "
               "· fundamentals computed from CVM "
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

    numeric = [c for c in COLUMNS if c not in ("ticker", "name", "type")]
    with st.sidebar:
        st.header("Filters")
        all_types = ["Stock", "Unit", "FII", "ETF", "BDR"]
        types = st.multiselect("Type", all_types, default=["Stock", "Unit", "FII"])
        liq = st.select_slider("Min. average daily volume (R$)", options=[0, 100_000, 500_000, 1_000_000,
                               5_000_000, 20_000_000], value=500_000,
                               format_func=lambda v: f"{v / 1e6:g} mi" if v >= 1e6 else f"{v / 1e3:g} mil")
        search = st.text_input("Search ticker or name")
        chosen = st.multiselect("Filter by indicator", [COLUMNS[c] for c in numeric],
                                default=["P/E", "Dividend yield", "ROE"])
        ranges = {}
        for label in chosen:
            col = next(c for c, lab in COLUMNS.items() if lab == label)
            vals = df[col].dropna() * (100 if col in PCT else 1)
            if vals.empty:
                continue
            lo, hi = float(vals.quantile(0.01)), float(vals.quantile(0.99))
            if lo == hi:
                continue
            step = 0.1 if col not in ("close", "avg_volume_brl", "market_cap") else max((hi - lo) / 200, 0.01)
            suffix = " (%)" if col in PCT else ""
            ranges[col] = st.slider(label + suffix, lo, hi, (lo, hi), step=step,
                                    help="Assets without this indicator are hidden once you narrow the range.")
        st.divider()
        sort_options = ["Magic formula (Greenblatt)", *[COLUMNS[c] for c in numeric]]
        ranking = st.selectbox("Order by", sort_options)
        descending = st.toggle("Highest first", value=ranking in ("Dividend yield", "ROE", "ROIC",
                                                                   "Market cap", "Avg daily volume"))

    view = df[df["type"].isin(types) & df["avg_volume_brl"].fillna(0).ge(liq)].copy()
    if search:
        q = search.strip().upper()
        view = view[view["ticker"].str.contains(q, regex=False)
                    | view["name"].fillna("").str.upper().str.contains(q, regex=False)]
    for col, (lo, hi) in ranges.items():
        full = df[col].dropna() * (100 if col in PCT else 1)
        if (lo, hi) == (float(full.quantile(0.01)), float(full.quantile(0.99))):
            continue  # untouched slider: keep everything, including assets without this indicator
        v = view[col] * (100 if col in PCT else 1)
        view = view[v.between(lo, hi)]

    view["magic_rank"] = magic_formula(view)
    if ranking.startswith("Magic"):
        view = view.sort_values("magic_rank", na_position="last")
    else:
        col = next(c for c, lab in COLUMNS.items() if lab == ranking)
        key = view[col].where(view[col] > 0) if col in ("p_l", "p_vp") else view[col]  # losses last
        view = view.assign(_k=key).sort_values("_k", ascending=not descending, na_position="last").drop(
            columns="_k")
    view.insert(0, "row", range(1, len(view) + 1))

    st.subheader(f"{len(view)} assets")
    table = view[["row", *COLUMNS, "magic_rank"]].rename(columns={**COLUMNS, "row": "#", "magic_rank": "Magic #"})
    for c in PCT:
        table[COLUMNS[c]] = table[COLUMNS[c]] * 100
    st.dataframe(
        table, hide_index=True, width="stretch", height=640,
        column_config={
            "#": st.column_config.NumberColumn(format="%d", width="small"),
            "Magic #": st.column_config.NumberColumn(format="%d", help="Greenblatt rank within the filtered list; "
                                                     "blank for banks, insurers, losses and non-stocks"),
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
            "value) and ROIC; banks and insurers are left out, as in the original method.\n"
            "- **Quality & value score**: average of value, profitability and strength percentiles among liquid "
            "companies; for FIIs, only price-to-NAV and yield, ranked among FIIs.\n"
            "- **Margins**: how far a fair-value reference is above (+) or below (−) the price. Graham: P/E 15 × P/B "
            "1.5. Bazin: five-year average dividend over the long IPCA+ real rate. Gordon: fair P/B from the "
            "five-year average ROE, growth equal to inflation and a 5% equity risk premium.\n\n"
            "Figures are approximations from public filings, for study only. Not investment advice."
        )
