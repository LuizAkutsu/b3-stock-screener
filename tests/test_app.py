"""The app renders every tab from exported marts and recomputes the order for any amount."""

import os
import pathlib
import subprocess

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def marts(tmp_path_factory):
    data = tmp_path_factory.mktemp("app")
    env = {**os.environ, "COPILOT_DATA_DIR": str(data)}
    subprocess.run(["copilot", "synthetic"], check=True, env=env, capture_output=True)
    subprocess.run(["dbt", "build", "--profiles-dir", "."], check=True, env=env, cwd=ROOT / "dbt",
                   capture_output=True)
    subprocess.run(["copilot", "export-marts"], check=True, env=env, capture_output=True)
    return data / "marts"


def test_app_renders_and_reacts_to_the_amount(marts):
    def page(folder):
        from copilot.dashboard import main

        main(marts_dir=folder, allow_demo=False)

    at = AppTest.from_function(page, kwargs={"folder": str(marts)}, default_timeout=60).run()
    assert not at.exception
    assert [t.label for t in at.tabs][:2] == ["Overview", "This month's contribution"]
    spent_before = [m.value for m in at.metric if m.label == "Spent"][0]
    at.number_input[0].set_value(20000.0).run()
    assert not at.exception
    spent_after = [m.value for m in at.metric if m.label == "Spent"][0]
    assert spent_after != spent_before
