"""Public app: a market-wide screener (snapshots/ refreshed by the scheduled pipeline) and the portfolio demo."""

from pathlib import Path

import streamlit as st

from copilot import dashboard, screener

ROOT = Path(__file__).resolve().parents[1]

st.set_page_config(page_title="Portfolio Copilot", page_icon="📈", layout="wide")
page = st.navigation([
    st.Page(lambda: screener.render(ROOT / "snapshots"), title="Screener", icon="🔎", url_path="screener",
            default=True),
    st.Page(lambda: dashboard.main(repo_root=ROOT), title="Portfolio demo", icon="📊", url_path="portfolio"),
])
page.run()
