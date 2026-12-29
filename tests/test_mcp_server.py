"""The MCP server, called through a real client session."""

import asyncio
import sys

import pandas as pd
import pytest

pytest.importorskip("mcp")
from mcp import Client, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from copilot import mcp_server as srv  # noqa: E402


@pytest.fixture(autouse=True)
def snapshot(tmp_path, monkeypatch):
    base = {c: 1.0 for c in srv.METRICS} | {"type": "Stock", "is_financial": False, "avg_volume_brl": 1e6,
                                            "trade_date": pd.Timestamp("2026-01-05"),
                                            "ttm_end": pd.Timestamp("2025-09-30")}
    pd.DataFrame([
        base | {"ticker": "GOOD3", "name": "GOOD SA", "p_l": 8.0, "roe": 0.20},
        base | {"ticker": "LOSS3", "name": "LOSS SA", "p_l": -3.0, "roe": -0.10},
        base | {"ticker": "GAPS3", "name": "GAPS SA", "p_l": None, "roe": None},
        base | {"ticker": "BANK4", "name": "BANK SA", "p_l": 6.0, "roe": 0.15, "is_financial": True},
        base | {"ticker": "THIN3", "name": "THIN SA", "p_l": 5.0, "roe": 0.30, "avg_volume_brl": 10.0},
    ]).to_parquet(tmp_path / "screener.parquet")
    monkeypatch.setattr(srv, "SNAPSHOTS", tmp_path)
    srv._read.cache_clear()
    return tmp_path


def call(name, **args):
    async def go():
        async with Client(srv.mcp) as c:
            return await c.call_tool(name, args)
    return asyncio.run(go())


def tickers(r):
    return [x["ticker"] for x in r.structured_content["rows"]]


def test_every_tool_is_declared_read_only():
    async def go():
        async with Client(srv.mcp) as c:
            return (await c.list_tools()).tools
    tools = asyncio.run(go())
    assert {t.name for t in tools} == {"search_assets", "compare_assets", "screen_assets"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_low_pe_excludes_losses_gaps_and_illiquid():
    r = call("screen_assets", filters=[{"metric": "p_l", "max": 10}], sort_by="p_l", descending=False)
    assert tickers(r) == ["BANK4", "GOOD3"]
    assert any("no p_l" in n for n in r.structured_content["notes"])


def test_answers_carry_dates_and_nulls():
    r = call("compare_assets", tickers=["gaps3.sa"]).structured_content
    assert r["prices_as_of"] == "2026-01-05" and r["rows"][0]["fundamentals_as_of"] == "2025-09-30"
    assert r["rows"][0]["roe"] is None


def test_unknown_ticker_is_an_error_the_model_can_fix():
    r = call("compare_assets", tickers=["GOOD4"])
    assert r.is_error and "GOOD3" in r.content[0].text


@pytest.mark.parametrize("args", [
    {"filters": [{"metric": "roe; DROP TABLE x", "min": 0}]},
    {"filters": [], "limit": 5000},
    {"filters": [{"metric": "roe"}]},
    {"filters": [{"metric": "roe", "min": 2, "max": 1}]},
])
def test_bad_input_is_refused(args):
    assert call("screen_assets", **args).is_error


def test_missing_snapshot_is_an_error(snapshot):
    (snapshot / "screener.parquet").unlink()
    assert call("search_assets", query="good").is_error


def test_stdio_process(snapshot):
    async def go():
        p = StdioServerParameters(command=sys.executable, args=["-m", "copilot.mcp_server"],
                                  env={"B3_SNAPSHOT_DIR": str(snapshot)})
        async with Client(stdio_client(p)) as c:
            return await c.call_tool("search_assets", {"query": "good"})
    assert tickers(asyncio.run(go())) == ["GOOD3"]
