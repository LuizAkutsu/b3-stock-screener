"""The public app opens on the screener, filters it, and keeps the portfolio demo as a second page."""

import os
import pathlib
import subprocess

import pandas as pd
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from copilot.screener import magic_formula  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_magic_formula_skips_financials_and_losses():
    df = pd.DataFrame({"earnings_yield": [0.2, 0.1, 0.3, -0.1], "roic": [0.3, 0.2, 0.1, 0.2],
                       "is_financial": [False, False, True, False]})
    r = magic_formula(df)
    assert r[0] == 1 and r[1] == 2 and pd.isna(r[2]) and pd.isna(r[3])


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    data = tmp_path_factory.mktemp("pub")
    env = {**os.environ, "COPILOT_DATA_DIR": str(data / "data")}
    subprocess.run(["copilot", "synthetic"], check=True, env=env, capture_output=True)
    subprocess.run(["dbt", "build", "--profiles-dir", "."], check=True, env=env, cwd=ROOT / "dbt",
                   capture_output=True)
    subprocess.run(["copilot", "export-public", "--min-rows", "1", "--out", str(data / "snapshots")],
                   check=True, env=env, capture_output=True)
    return data / "snapshots"


def test_screener_page_renders_and_filters(snapshot):
    def page(folder):
        from copilot import screener

        screener.render(folder)

    at = AppTest.from_function(page, kwargs={"folder": str(snapshot)}, default_timeout=60).run()
    assert not at.exception
    total = at.subheader[0].value
    at.multiselect[0].set_value(["FII"]).run()
    assert not at.exception
    at.selectbox[0].set_value("P/B").run()
    assert not at.exception and at.subheader[0].value != total


def test_demo_data_is_never_published(snapshot):
    env = {**os.environ, "COPILOT_DATA_DIR": str(snapshot.parent / "data")}
    out = snapshot.parent / "refused"
    r = subprocess.run(["copilot", "export-public", "--out", str(out)], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "refusing to publish" in r.stderr
    assert not (out / "screener.parquet").exists()
