"""Dagster: every dataset is an asset, with lineage from the source to the dbt marts.

Schedules
  daily_public    weekdays 21:30 BRT  B3 prices (last 7 days, idempotent), BCB, Tesouro, CVM filings, dbt
  monthly_cvm     day 5, 06:00 BRT    tickers (FCA), statements (DFP/ITR), FII monthly report, dbt
Sensor
  inbox_sensor    every 5 min         a new file in data/inbox triggers the load and a dbt rebuild
"""


from datetime import date, timedelta
from pathlib import Path

import dagster as dg
from dagster_dbt import DbtCliResource, DbtProject, dbt_assets

from copilot.settings import get_settings
from copilot.sources import b3_cotahist, bcb_sgs, cvm, investor, tesouro
from copilot.storage import ensure_all_datasets

ROOT = Path(__file__).resolve().parents[1]
DBT_DIR = ROOT / "dbt"
dbt_project = DbtProject(project_dir=DBT_DIR, profiles_dir=DBT_DIR)
dbt_project.prepare_if_dev()

INGESTION = "ingestion"

# Public sources go down for minutes at a time (BCB and Tesouro at night, mostly). Try again later in the same
# run before turning red: 3 attempts, 2 then 4 minutes apart.
SOURCE_RETRY = dg.RetryPolicy(max_retries=2, delay=120, backoff=dg.Backoff.EXPONENTIAL)


class LookbackConfig(dg.Config):
    days: int = 7


@dg.asset(group_name=INGESTION, retry_policy=SOURCE_RETRY, kinds={"python", "parquet"},
          description="B3 COTAHIST official closes. Reloads a rolling window, so late files and fixes are caught.")
def b3_prices_daily(context: dg.AssetExecutionContext, config: LookbackConfig) -> dg.MaterializeResult:
    st = get_settings()
    loaded = {}
    day = date.today() - timedelta(days=config.days)
    while day <= date.today():
        if day.weekday() < 5:
            loaded[day.isoformat()] = b3_cotahist.ingest_day(st, day)
        day += timedelta(days=1)
    sessions = {d: n for d, n in loaded.items() if n}
    context.log.info(f"sessions loaded: {sessions}")
    return dg.MaterializeResult(metadata={"sessions": len(sessions), "rows": sum(sessions.values()),
                                          "last_session": max(sessions) if sessions else None})


@dg.asset(group_name=INGESTION, retry_policy=SOURCE_RETRY, kinds={"python", "parquet"},
          description="CDI, Selic, IPCA and PTAX from BCB SGS.")
def bcb_series() -> dg.MaterializeResult:
    counts = bcb_sgs.ingest_all(get_settings(), date(2015, 1, 1), date.today())
    return dg.MaterializeResult(metadata={str(k): v for k, v in counts.items()})


@dg.asset(group_name=INGESTION, retry_policy=SOURCE_RETRY, kinds={"python", "parquet"},
          description="Tesouro Direto daily rates and prices.")
def tesouro_bonds() -> dg.MaterializeResult:
    return dg.MaterializeResult(metadata={"rows": tesouro.ingest(get_settings())})


@dg.asset(group_name=INGESTION, retry_policy=SOURCE_RETRY, kinds={"python", "parquet"},
          description="CVM IPE: material facts and filings, current and previous year.")
def cvm_ipe() -> dg.MaterializeResult:
    st, y = get_settings(), date.today().year
    return dg.MaterializeResult(metadata={str(y - 1): cvm.ingest_ipe(st, y - 1), str(y): cvm.ingest_ipe(st, y)})


@dg.asset(group_name=INGESTION, retry_policy=SOURCE_RETRY, kinds={"python", "parquet"},
          description="CVM FCA: ticker to company mapping.")
def cvm_tickers() -> dg.MaterializeResult:
    st, y = get_settings(), date.today().year
    return dg.MaterializeResult(metadata={str(y - 1): cvm.ingest_fca(st, y - 1), str(y): cvm.ingest_fca(st, y)})


@dg.multi_asset(
    group_name=INGESTION,
    retry_policy=SOURCE_RETRY,
    specs=[
        dg.AssetSpec("cvm_statements", kinds={"python", "parquet"},
                     description="CVM DFP (6 years) and ITR (2 years): income, balance and dividends paid."),
        dg.AssetSpec("cvm_share_count", kinds={"python", "parquet"},
                     description="Shares issued and in treasury per company, from the same filings."),
    ],
    can_subset=False,
)
def cvm_statements():
    st, y = get_settings(), date.today().year
    meta = {}
    # six annual reports for 5-year growth, two years of quarterlies for trailing-twelve-month figures
    for doc, year in [("DFP", y - k) for k in range(1, 7)] + [("ITR", y), ("ITR", y - 1)]:
        try:
            meta[f"{doc}_{year}"] = cvm.ingest_statements(st, doc, year)
        except Exception as exc:  # a year that is not published yet is expected early in January
            meta[f"{doc}_{year}"] = f"skipped: {exc.__class__.__name__}"
    yield dg.MaterializeResult(asset_key="cvm_statements", metadata=meta)
    yield dg.MaterializeResult(asset_key="cvm_share_count")


@dg.multi_asset(
    group_name=INGESTION,
    retry_policy=SOURCE_RETRY,
    specs=[
        dg.AssetSpec("cvm_fii_monthly", kinds={"python", "parquet"},
                     description="CVM monthly report of real-estate funds: NAV per share, dividend yield."),
        dg.AssetSpec("cvm_fii_registry", kinds={"python", "parquet"},
                     description="FII CNPJ to ISIN, to match each fund to its B3 ticker."),
    ],
    can_subset=False,
)
def cvm_fii_monthly():
    st, y = get_settings(), date.today().year
    meta = {str(y - 1): cvm.ingest_fii(st, y - 1), str(y): cvm.ingest_fii(st, y)}
    yield dg.MaterializeResult(asset_key="cvm_fii_monthly", metadata=meta)
    yield dg.MaterializeResult(asset_key="cvm_fii_registry")


@dg.multi_asset(
    group_name=INGESTION,
    retry_policy=SOURCE_RETRY,
    specs=[
        dg.AssetSpec("investor_trades", kinds={"python", "parquet"}, description="Trades from your B3 export."),
        dg.AssetSpec("investor_events", kinds={"python", "parquet"},
                     description="Dividends, JCP, splits and transfers from your B3 export."),
        dg.AssetSpec("balances", kinds={"python", "parquet"}, description="Month-end balances outside the exchange."),
    ],
    can_subset=False,
)
def investor_inbox():
    """Load every file dropped in data/inbox: B3 exports and the monthly balances form."""
    results = investor.process_inbox(get_settings())
    by_kind = {"trades": "investor_trades", "events": "investor_events", "balances": "balances"}
    for kind, key in by_kind.items():
        rows = sum(r.rows for r in results if r.kind == kind)
        yield dg.MaterializeResult(asset_key=key, metadata={"rows_loaded": rows})


@dbt_assets(manifest=dbt_project.manifest_path, project=dbt_project)
def warehouse(context: dg.AssetExecutionContext, dbt: DbtCliResource):
    ensure_all_datasets(get_settings())
    yield from dbt.cli(["build"], context=context).stream()


daily_public = dg.define_asset_job(
    "daily_public_job",
    selection=dg.AssetSelection.assets(b3_prices_daily, bcb_series, tesouro_bonds, cvm_ipe)
    | dg.AssetSelection.assets(warehouse),
)
monthly_cvm = dg.define_asset_job(
    "monthly_cvm_job",
    selection=dg.AssetSelection.assets(cvm_tickers, cvm_statements, cvm_fii_monthly)
    | dg.AssetSelection.assets(warehouse),
)
inbox_job = dg.define_asset_job(
    "inbox_job", selection=dg.AssetSelection.assets(investor_inbox) | dg.AssetSelection.assets(warehouse)
)


@dg.sensor(job=inbox_job, minimum_interval_seconds=300)
def inbox_sensor(context: dg.SensorEvaluationContext):
    inbox = get_settings().inbox_dir
    files = sorted(p.name for p in inbox.iterdir() if p.is_file() and not p.name.startswith("."))
    if files:
        yield dg.RunRequest(run_key="|".join(files))


defs = dg.Definitions(
    assets=[b3_prices_daily, bcb_series, tesouro_bonds, cvm_ipe, cvm_tickers, cvm_statements, cvm_fii_monthly,
            investor_inbox, warehouse],
    jobs=[daily_public, monthly_cvm, inbox_job],
    schedules=[
        dg.ScheduleDefinition(job=daily_public, cron_schedule="30 21 * * 1-5", execution_timezone="America/Sao_Paulo"),
        dg.ScheduleDefinition(job=monthly_cvm, cron_schedule="0 6 5 * *", execution_timezone="America/Sao_Paulo"),
    ],
    sensors=[inbox_sensor],
    resources={"dbt": DbtCliResource(project_dir=dbt_project)},
)
