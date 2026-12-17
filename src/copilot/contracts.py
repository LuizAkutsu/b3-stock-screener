"""Data contracts: what every dataset must look like before it reaches the lake."""

from __future__ import annotations

import pandera.pandas as pa
from pandera.pandas import Check, Column, DataFrameSchema

TICKER = Check.str_matches(r"^[A-Z0-9]{4,12}$")

b3_prices_daily = DataFrameSchema(
    {
        "trade_date": Column("datetime64[ns]"),
        "ticker": Column(str, TICKER),
        "bdi_code": Column(str),
        "market_type": Column(str),
        "short_name": Column(str),
        "isin": Column(str, nullable=True),
        "open": Column(float, Check.ge(0)),
        "high": Column(float, Check.ge(0)),
        "low": Column(float, Check.ge(0)),
        "close": Column(float, Check.gt(0)),
        "avg": Column(float, Check.ge(0)),
        "trades": Column("int64", Check.ge(0)),
        "quantity": Column("int64", Check.ge(0)),
        "volume_brl": Column(float, Check.ge(0)),
    },
    checks=[Check(lambda d: (d["high"] >= d["low"]).all(), error="high below low")],
    unique=["trade_date", "ticker", "market_type"],
    strict=True,
    coerce=True,
)

bcb_series = DataFrameSchema(
    {
        "series_code": Column("int64"),
        "series_name": Column(str),
        "ref_date": Column("datetime64[ns]"),
        "value": Column(float),
    },
    unique=["series_code", "ref_date"],
    strict=True,
    coerce=True,
)

tesouro_bonds = DataFrameSchema(
    {
        "bond_type": Column(str),
        "maturity": Column("datetime64[ns]"),
        "base_date": Column("datetime64[ns]"),
        "rate_buy": Column(float, nullable=True),
        "rate_sell": Column(float, nullable=True),
        "pu_buy": Column(float, nullable=True),
        "pu_sell": Column(float, nullable=True),
        "pu_base": Column(float, nullable=True),
    },
    unique=["bond_type", "maturity", "base_date"],
    strict=True,
    coerce=True,
)

cvm_ipe = DataFrameSchema(
    {
        "cnpj": Column(str),
        "company": Column(str),
        "cvm_code": Column(str),
        "ref_date": Column("datetime64[ns]", nullable=True),
        "category": Column(str),
        "doc_type": Column(str, nullable=True),
        "species": Column(str, nullable=True),
        "subject": Column(str, nullable=True),
        "delivered_at": Column("datetime64[ns]", nullable=True),
        "protocol": Column(str),
        "version": Column("int64"),
        "url": Column(str, nullable=True),
    },
    unique=["protocol", "version"],
    strict=True,
    coerce=True,
)

cvm_tickers = DataFrameSchema(
    {
        "cnpj": Column(str),
        "company": Column(str),
        "cvm_code": Column(str),
        "ticker": Column(str, TICKER),
        "security_type": Column(str, nullable=True),
        "market": Column(str, nullable=True),
        "ref_date": Column("datetime64[ns]"),
    },
    strict=True,
    coerce=True,
)

cvm_statements = DataFrameSchema(
    {
        "doc": Column(str, Check.isin(["DFP", "ITR"])),
        "statement": Column(str),
        "cnpj": Column(str),
        "cvm_code": Column(str),
        "company": Column(str),
        "ref_date": Column("datetime64[ns]"),
        "version": Column("int64"),
        "period_start": Column("datetime64[ns]", nullable=True),
        "period_end": Column("datetime64[ns]"),
        "account_code": Column(str),
        "account_name": Column(str),
        "value_brl": Column(float, nullable=True),
    },
    strict=True,
    coerce=True,
)

cvm_fii_monthly = DataFrameSchema(
    {
        "cnpj": Column(str),
        "ref_date": Column("datetime64[ns]"),
        "nav_per_share": Column(float, nullable=True),
        "dividend_yield_month": Column(float, nullable=True),
        "shareholders": Column(float, nullable=True),
        "net_assets": Column(float, nullable=True),
    },
    unique=["cnpj", "ref_date"],
    strict=True,
    coerce=True,
)

cvm_share_count = DataFrameSchema(
    {
        "doc": Column(str, Check.isin(["DFP", "ITR"])),
        "cnpj": Column(str),
        "ref_date": Column("datetime64[ns]"),
        "version": Column("int64"),
        "on_shares": Column(float, Check.ge(0), nullable=True),
        "pn_shares": Column(float, Check.ge(0), nullable=True),
        "total_shares": Column(float, Check.ge(0), nullable=True),
        "on_treasury": Column(float, Check.ge(0), nullable=True),
        "pn_treasury": Column(float, Check.ge(0), nullable=True),
    },
    checks=[Check(lambda d: d["total_shares"].notna().mean() > 0.9 if len(d) else True,
                  error="share counts missing for most companies: layout changed?")],
    unique=["cnpj", "ref_date"],
    strict=True,
    coerce=True,
)

cvm_fii_registry = DataFrameSchema(
    {
        "cnpj": Column(str),
        "fund_name": Column(str, nullable=True),
        "isin": Column(str, Check.str_matches(r"^BR[A-Z0-9]{10}$")),
        "ref_date": Column("datetime64[ns]"),
    },
    unique=["isin"],
    strict=True,
    coerce=True,
)

investor_trades = DataFrameSchema(
    {
        "trade_date": Column("datetime64[ns]"),
        "side": Column(str, Check.isin(["buy", "sell"])),
        "ticker": Column(str, TICKER),
        "quantity": Column(float, Check.gt(0)),
        "price": Column(float, Check.gt(0)),
        "amount_brl": Column(float, Check.gt(0)),
        "broker": Column(str, nullable=True),
        "trade_id": Column(str),
    },
    unique=["trade_id"],
    strict=True,
    coerce=True,
)

investor_events = DataFrameSchema(
    {
        "event_date": Column("datetime64[ns]"),
        "direction": Column(str, Check.isin(["in", "out"])),
        "event_type": Column(str),
        "ticker": Column(str, nullable=True),
        "quantity": Column(float, nullable=True),
        "unit_price": Column(float, nullable=True),
        "amount_brl": Column(float, nullable=True),
        "broker": Column(str, nullable=True),
        "event_id": Column(str),
    },
    unique=["event_id"],
    strict=True,
    coerce=True,
)

balances = DataFrameSchema(
    {
        "month": Column("datetime64[ns]"),
        "institution": Column(str),
        "bucket": Column(str, Check.isin(["invest", "amazonia", "viagens", "reserva", "previdencia"])),
        "balance_brl": Column(float, Check.ge(0)),
    },
    unique=["month", "institution", "bucket"],
    strict=True,
    coerce=True,
)

ALL = {
    "b3_prices_daily": b3_prices_daily,
    "bcb_series": bcb_series,
    "tesouro_bonds": tesouro_bonds,
    "cvm_ipe": cvm_ipe,
    "cvm_tickers": cvm_tickers,
    "cvm_statements": cvm_statements,
    "cvm_fii_monthly": cvm_fii_monthly,
    "cvm_share_count": cvm_share_count,
    "cvm_fii_registry": cvm_fii_registry,
    "investor_trades": investor_trades,
    "investor_events": investor_events,
    "balances": balances,
}

__all__ = ["ALL", "pa"]
