"""A fictional portfolio that runs through the exact same parsers as real data.

It writes files in the B3 layouts (COTAHIST fixed-width, Área do Investidor exports, SGS JSON), so CI
exercises every parser and contract without touching the network or anyone's real portfolio.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np
import pandas as pd

from copilot import contracts
from copilot.settings import Settings
from copilot.sources import b3_cotahist, bcb_sgs, investor
from copilot.storage import land_raw, write_lake

SEED = 42

# ticker, start price, annual drift, annual vol, BDI code (02 stock lot, 12 FII, 14 ETF)
UNIVERSE = [
    ("BBAS3", 27.0, 0.08, 0.28, "02"),
    ("ABEV3", 13.5, 0.03, 0.20, "02"),
    ("B3SA3", 12.0, 0.06, 0.30, "02"),
    ("ELET3", 40.0, 0.07, 0.32, "02"),
    ("SUZB3", 55.0, 0.05, 0.30, "02"),
    ("RENT3", 48.0, 0.04, 0.38, "02"),
    ("KLBN11", 21.0, 0.05, 0.25, "02"),
    ("MXRF11", 9.8, 0.01, 0.08, "12"),
    ("VISC11", 105.0, 0.02, 0.12, "12"),
    ("BOVA11", 125.0, 0.06, 0.22, "14"),
    ("IVVB11", 330.0, 0.10, 0.18, "14"),
]


def business_days(start: date, end: date) -> list[date]:
    return [d.date() for d in pd.bdate_range(start, end)]


def _fw(value: str, width: int, right: bool = False) -> str:
    return value.rjust(width, "0") if right else value.ljust(width)


def cotahist_line(day: date, ticker: str, bdi: str, o: float, h: float, lo: float, c: float, n: int,
                  q: int) -> str:
    line = [" "] * 245

    def put(start: int, text: str) -> None:
        for i, ch in enumerate(text):
            line[start - 1 + i] = ch

    cents = lambda v: _fw(str(round(v * 100)), 13, right=True)  # noqa: E731
    put(1, "01")
    put(3, day.strftime("%Y%m%d"))
    put(11, bdi)
    put(13, _fw(ticker, 12))
    put(25, "010")
    put(28, _fw(f"{ticker[:4]} SA", 12))
    put(40, _fw("ON NM", 10))
    put(57, cents(o))
    put(70, cents(h))
    put(83, cents(lo))
    put(96, cents((h + lo) / 2))
    put(109, cents(c))
    put(148, _fw(str(n), 5, right=True))
    put(153, _fw(str(q), 18, right=True))
    put(171, _fw(str(round(q * c * 100)), 18, right=True))
    put(231, _fw(f"BR{ticker[:4]}ACNOR0", 12))
    return "".join(line)


def generate(settings: Settings, start: date, end: date) -> dict[str, int]:
    rng = np.random.default_rng(SEED)
    days = business_days(start, end)
    counts: dict[str, int] = {}

    # 1) Prices: one COTAHIST file per day, parsed by the real parser.
    state = {t: p for t, p, *_ in UNIVERSE}
    closes: dict[tuple[date, str], float] = {}
    n_rows = 0
    for day in days:
        lines = ["00COTAHIST.SYNTHETIC"]
        for ticker, _p0, mu, sigma, bdi in UNIVERSE:
            ret = rng.normal(mu / 252, sigma / np.sqrt(252))
            o = state[ticker]
            c = max(0.5, o * float(np.exp(ret)))
            h, lo = max(o, c) * 1.006, min(o, c) * 0.994
            state[ticker] = c
            closes[(day, ticker)] = round(c, 2)
            lines.append(cotahist_line(day, ticker, bdi, o, h, lo, c, int(rng.integers(800, 9000)),
                                       int(rng.integers(10_000, 900_000))))
        lines.append("99COTAHIST.SYNTHETIC")
        text = "\n".join(lines)
        raw = land_raw(settings, "b3_cotahist", f"COTAHIST_D{day:%d%m%Y}.TXT", text.encode("latin-1"))
        df = b3_cotahist.parse(text)
        write_lake(settings, "b3_prices_daily", f"{day:%Y-%m-%d}", df, contracts.b3_prices_daily,
                   source_sha256=raw.sha256)
        n_rows += len(df)
    counts["b3_prices_daily"] = n_rows

    # 2) Macro: SGS-shaped JSON, parsed by the real parser.
    cdi = [{"data": f"{d:%d/%m/%Y}", "valor": f"{0.0551 + rng.normal(0, 0.0003):.6f}"} for d in days]
    months = pd.date_range(start, end, freq="MS")
    ipca = [{"data": f"{m:%d/%m/%Y}", "valor": f"{rng.normal(0.38, 0.15):.2f}"} for m in months]
    for code, payload in ((12, cdi), (433, ipca)):
        df = bcb_sgs.parse(json.dumps(payload).encode(), code)
        write_lake(settings, "bcb_series", f"sgs_{code}", df, contracts.bcb_series)
        counts[f"bcb_{code}"] = len(df)

    # 3) Trades: a monthly contribution spread over a few assets, written as a B3 "Negociação" export.
    rows = []
    for m in months:
        day = next((d for d in days if d >= m.date()), None)
        if day is None:
            continue
        picks = rng.choice(len(UNIVERSE), size=3, replace=False)
        for i in picks:
            ticker = UNIVERSE[i][0]
            price = closes[(day, ticker)]
            qty = max(1, int(1500 / price))
            rows.append({"Data do Negócio": f"{day:%d/%m/%Y}", "Tipo de Movimentação": "Compra",
                         "Mercado": "Mercado à Vista", "Prazo/Vencimento": "-",
                         "Instituição": "CORRETORA FICTICIA S.A.", "Código de Negociação": ticker,
                         "Quantidade": str(qty), "Preço": f"{price:.2f}".replace(".", ","),
                         "Valor": f"{qty * price:.2f}".replace(".", ",")})
    # one partial sale, so average-price logic is exercised
    sale_day = days[int(len(days) * 0.8)]
    first = rows[0]
    rows.append({**first, "Data do Negócio": f"{sale_day:%d/%m/%Y}", "Tipo de Movimentação": "Venda",
                 "Quantidade": str(max(1, int(first["Quantidade"]) // 2)),
                 "Preço": f"{closes[(sale_day, first['Código de Negociação'])]:.2f}".replace(".", ","),
                 "Valor": "0,01"})
    rows[-1]["Valor"] = f"{int(rows[-1]['Quantidade']) * float(rows[-1]['Preço'].replace(',', '.')):.2f}" \
        .replace(".", ",")
    pd.DataFrame(rows).to_csv(settings.inbox_dir / "negociacao_ficticia.csv", sep=";", index=False)

    # 4) Dividends as a B3 "Movimentação" export.
    events = []
    for m in months[2::3]:
        day = next((d for d in days if d >= m.date()), None)
        if day is None:
            continue
        events.append({"Entrada/Saída": "Credito", "Data": f"{day:%d/%m/%Y}", "Movimentação": "Dividendo",
                       "Produto": "BBAS3 - BANCO DO BRASIL S/A", "Instituição": "CORRETORA FICTICIA S.A.",
                       "Quantidade": "100", "Preço unitário": "0,45", "Valor da Operação": "45,00"})
    pd.DataFrame(events).to_csv(settings.inbox_dir / "movimentacao_ficticia.csv", sep=";", index=False)

    # 5) Monthly balances outside the exchange (the 2-minute form).
    bal = []
    for k, m in enumerate(months):
        for inst, bucket, base in (("Banco A", "reserva", 30000), ("Caixinha B", "amazonia", 8000),
                                   ("Conta C", "viagens", 6000), ("Previdencia D", "previdencia", 15000)):
            bal.append({"month": f"{m:%Y-%m-%d}", "institution": inst, "bucket": bucket,
                        "balance_brl": f"{base * (1.008 ** k) + rng.normal(0, 200):.2f}"})
    pd.DataFrame(bal).to_csv(settings.inbox_dir / "balances_ficticios.csv", index=False)

    for r in investor.process_inbox(settings):
        counts[r.kind] = r.rows
    return counts


def default_window(today: date | None = None) -> tuple[date, date]:
    end = (today or date.today()) - timedelta(days=1)
    return end - timedelta(days=540), end
