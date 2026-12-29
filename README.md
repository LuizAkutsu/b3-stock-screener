# B3 Stock Screener + MCP Server

**Live app: [b3-stock-screener.streamlit.app](https://b3-stock-screener.streamlit.app)**

A free screener for every stock, FII, ETF and BDR listed on B3, with fundamentals computed from official CVM filings, plus the data platform behind it and an
**MCP (Model Context Protocol) server** that lets AI assistants query the same governed numbers.


It started as a personal investment data platform that replaced a 17-tab spreadsheet. Official Brazilian market data is ingested on a
schedule, validated against data contracts, modelled in dbt on DuckDB and orchestrated by Dagster. Every rule that used to
live in spreadsheet formulas (average price, target allocation, contribution order) is now a tested SQL or Python model.

> This repository runs on a **fictional portfolio**. Real positions and balances live in a separate private repository
> that reuses this code; nothing personal is ever committed here.

## Quality & value score

One score per company, built only from signals with published evidence, each a percentile among liquid B3 companies:

| Pillar | Signals | Source |
|---|---|---|
| Value | EBIT/EV, book-to-market | Greenblatt; Fama & French (1992) |
| Profitability | gross profit / assets, ROIC | Novy-Marx (2013); Greenblatt |
| Strength | F-Score, low asset growth | Piotroski (2000); Fama & French (2015) |

Pillars weigh the same, so no weight is fitted to the past. Banks and insurers use E/P, book-to-market and ROE.
It has not been backtested on B3 here, and it is not investment advice.

## MCP server

Ask Claude, or any MCP client, "which liquid companies trade below 10x earnings with ROE above 15%?" and it calls the
same snapshot the app uses.

| Primitive | Name | What it does |
|---|---|---|
| Tool | `search_assets` | company name to ticker |
| Tool | `screen_assets` | filter and rank the market by metric ranges |
| Tool | `compare_assets` | every metric for one to eight tickers |
| Resource | `b3://metrics` | definition and unit of each metric |
| Prompt | `company_review` | structured reading of one company |

- **No free-form SQL.** The model picks from a closed list of metrics; anything else is refused by the schema.
- **Read only.** The server reads the public snapshot and never touches portfolio data.
- **Dated answers.** Prices and fundamentals carry their own dates; a missing metric is returned as null, not guessed.
- **Useful errors.** An unknown ticker comes back with close matches, so the model can correct itself.

```bash
git clone https://github.com/LuizAkutsu/b3-stock-screener && cd b3-stock-screener
python3 -m venv .venv && .venv/bin/pip install -e ".[mcp]"
claude mcp add b3-screener -- "$PWD/.venv/bin/b3-mcp"      # Claude Code, over stdio
.venv/bin/b3-mcp --http                                    # or Streamable HTTP on 127.0.0.1:8000/mcp
```

Design decisions and limits: [docs/mcp.md](docs/mcp.md).

## Architecture

```mermaid
flowchart TB
    subgraph S[1 · Sources]
        B3[B3 COTAHIST<br/>official closes]
        CVM[CVM open data<br/>IPE · FCA · DFP/ITR · FII]
        BCB[Banco Central SGS<br/>CDI · Selic · IPCA · PTAX]
        TD[Tesouro Transparente<br/>NTN-B rates]
        INBOX[data/inbox<br/>B3 investor exports · balances]
    end
    subgraph I[2 · Ingestion · Python]
        RAW[(raw/<br/>immutable, sha256)]
        CON{Pandera<br/>contracts}
        LAKE[(lake/<br/>parquet partitions)]
        Q[(quarantine/)]
    end
    subgraph W[3 · Warehouse · DuckDB + dbt]
        STG[staging<br/>typed + deduplicated]
        INT[intermediate<br/>position + avg price per trade]
        FUND[fundamentals<br/>TTM P/L · P/VP · DY · ROE · ROIC · margins · growth]
        MART[marts<br/>portfolio · scores · monthly buy order · net worth]
    end
    S --> RAW --> CON
    CON -- valid --> LAKE --> STG --> INT --> MART
    STG --> FUND --> MART
    CON -- broken --> Q
    subgraph A[4 · Serving]
        SNAP[(public snapshot<br/>parquet)]
        APP[Streamlit app]
        MCP[MCP server<br/>read-only tools]
    end
    MART --> SNAP
    SNAP --> APP
    SNAP --> MCP --> LLM[Claude and other<br/>MCP clients]
    DAG[Dagster<br/>schedules · inbox sensor · lineage] -.orchestrates.-> I
    DAG -.-> W
```

## Data sources

| Source | Dataset | Cadence | Contract highlights |
| --- | --- | --- | --- |
| B3 COTAHIST (fixed-width, 245 cols) | `b3_prices_daily` | weekdays, rolling 7-day reload | unique (date, ticker), close > 0, high ≥ low |
| Banco Central SGS API | `bcb_series` | daily | unique (series, date); 10-year request windows |
| Tesouro Transparente | `tesouro_bonds` | daily | Brazilian decimals parsed, unique (bond, maturity, date) |
| CVM IPE | `cvm_ipe` | daily | material facts, unique (protocol, version) |
| CVM FCA | `cvm_tickers` | monthly | ticker ↔ company ↔ CVM code |
| CVM DFP / ITR | `cvm_statements` | monthly | current period only, currency scale applied |
| CVM FII monthly report | `cvm_fii_monthly` | monthly | tolerant to the CVM 175 column renames |
| B3 investor area exports | `investor_trades`, `investor_events` | file drop | deterministic ids: overlapping exports never duplicate |
| Monthly balances form | `balances` | file drop | one row per (month, institution, bucket) |

## Reliability by design

- **Immutable raw layer.** Every downloaded file is stored as served, addressed by its sha256, with a manifest.
  Re-running a load is a no-op.
- **Contracts at the door.** Each dataset has a Pandera schema. A file that breaks it is quarantined with an error report
  and the run turns red. Nothing is silently written as zero.
- **Idempotent partitions.** The lake is one parquet file per (dataset, partition), rewritten atomically on reload.
- **Real repeats survive deduplication.** Two identical trades on the same day get distinct, stable ids; the same export
  loaded twice does not.
- **dbt tests on business rules.** Targets add up to 100%, no position goes negative, every held asset has a fresh
  official price, every traded asset has a target.
- **Same code path everywhere.** The CLI, the Dagster assets and CI call the same functions.

## From filings to a buy order

Fundamentals are computed from CVM filings instead of scraped: trailing-twelve-month flows
(`YTD this year + last annual − YTD same quarter last year`), market cap from shares outstanding by class times the
official close, dividends from the cash-flow statement. FIIs get P/VP and 12-month yield from the CVM monthly report,
matched to their B3 ticker by ISIN.

`mart_asset_scores` ranks every asset by `gap to target x (0.5 + fund score)`: new money goes to what is underweight and
fundamentals tilt it by at most 50%. The distance to your average price is shown but does not count (see the
disposition effect, Odean 1998). FIIs are scored on price-to-NAV and yield; ETFs and BDRs are neutral.
`mart_contribution_order` turns the month's contribution into whole shares of the best-ranked assets still below
target, split by their gap in R$.

## Run it

```bash
make install
make demo     # fictional portfolio through the real parsers, then dbt build
make app      # the dashboard (builds the fictional portfolio on first run)
make ui       # Dagster UI: lineage, schedules and the inbox sensor
```

`make demo` generates COTAHIST files, SGS payloads and B3 investor exports for a fictional portfolio, so the whole
pipeline runs offline, in CI and on any laptop.

## Project layout

```
src/copilot/          ingestion (sources/, contracts, storage), scoring, allocation, dashboard, CLI, synthetic data
app/                  Streamlit entry point for the demo
orchestration/        Dagster assets, jobs, schedules and the inbox sensor
dbt/                  staging → intermediate → marts, seeds (target allocation) and data tests
tests/                parser and contract tests
.github/workflows/    ci (every push) · public-sources (scheduled pull of the live sources)
```

## Roadmap

- [x] Phase 0 · ingestion, contracts, warehouse, CI
- [x] Phase 1 · fundamentals from CVM filings, asset scoring and the monthly buy order
- [x] Phase 1b · Streamlit app: allocation vs target, an interactive monthly order, ranking, net worth, theses
- [x] Public app · market-wide screener (≈590 stocks and FIIs, CVM-based fundamentals, Greenblatt magic formula, macro rates), refreshed every weekday
- [ ] Phase 2 · budget buckets, goals with Monte Carlo, dividends, tax, returns vs CDI and IBOV
- [x] Phase 3a · MCP server: read-only tools over the public snapshot
- [ ] Phase 3b · MCP evaluation set: does the model pick the right tool and quote the right number?
- [ ] Phase 3c · remote MCP server with authentication
- [ ] Phase 3d · GenAI: investment theses as code, material-fact monitor (RAG) and a read-only portfolio agent

## Disclaimer

Educational project. Nothing here is investment advice.
