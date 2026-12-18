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

    counts.update(_fundamentals(settings, rng, end, closes))

    for r in investor.process_inbox(settings):
        counts[r.kind] = r.rows
    return counts


# company fundamentals: revenue (R$ bn), EBIT margin, net margin, equity (R$ bn), shares (bn), payout
COMPANIES = {
    "BBAS3": (280.0, 0.22, 0.13, 190.0, 5.7, 0.40),
    "ABEV3": (85.0, 0.24, 0.17, 90.0, 15.7, 0.70),
    "B3SA3": (10.5, 0.55, 0.40, 20.0, 5.3, 0.80),
    "ELET3": (40.0, 0.28, 0.12, 110.0, 2.2, 0.30),
    "SUZB3": (48.0, 0.35, 0.18, 75.0, 1.24, 0.30),
    "RENT3": (40.0, 0.25, 0.05, 25.0, 1.07, 0.25),
}


def _fundamentals(settings: Settings, rng: np.random.Generator, end: date, closes: dict) -> dict[str, int]:
    """CVM-shaped tickers, statements, share counts and FII reports for the fictional universe."""
    y = end.year
    last_q = pd.Timestamp(end).to_period("Q").start_time - pd.Timedelta(days=1)  # last closed quarter
    if last_q.month == 12:
        last_q = last_q - pd.offsets.QuarterEnd()
    tickers, statements, shares = [], [], []
    for i, (ticker, (rev, m_ebit, m_net, equity, n_shares, payout)) in enumerate(COMPANIES.items()):
        cnpj, code = f"00.000.000/0001-{i:02d}", str(1000 + i)
        tickers.append({"cnpj": cnpj, "company": f"{ticker[:4]} SA", "cvm_code": code, "ticker": ticker,
                        "security_type": "Ações Ordinárias", "market": "Bolsa", "ref_date": pd.Timestamp(y, 1, 1)})

        def line(doc, st, ref, start, acct, name, value, _cnpj=cnpj, _code=code, _ticker=ticker):
            statements.append({"doc": doc, "statement": st, "cnpj": _cnpj, "cvm_code": _code,
                               "company": f"{_ticker[:4]} SA", "ref_date": ref, "version": 1,
                               "period_start": start, "period_end": ref, "account_code": acct,
                               "account_name": name, "value_brl": value})

        def flows(doc, ref, frac, growth, _rev=rev, _me=m_ebit, _mn=m_net, _po=payout):
            r = _rev * 1e9 * growth * frac
            jan1 = pd.Timestamp(ref.year, 1, 1)
            line(doc, "DRE", ref, jan1, "3.01", "Receita de Venda de Bens e/ou Serviços", r)
            line(doc, "DRE", ref, jan1, "3.05", "Resultado Antes do Resultado Financeiro e dos Tributos", r * _me)
            line(doc, "DRE", ref, jan1, "3.11", "Lucro/Prejuízo Consolidado do Período", r * _mn)
            line(doc, "DFC", ref, jan1, "6.03.05", "Dividendos pagos", -r * _mn * _po)

        for k in range(1, 7):  # six annual reports, ~6% a year growth
            flows("DFP", pd.Timestamp(y - k, 12, 31), 1.0, (1.06 + rng.normal(0, 0.01)) ** (-k))
        for yy in (last_q.year, last_q.year - 1):  # year-to-date at the last closed quarter, this and last year
            ref = pd.Timestamp(yy, last_q.month, last_q.day)
            flows("ITR", ref, last_q.month / 12, 1.06 ** (yy - y))
        ref = pd.Timestamp(last_q)
        for st, acct, name, val in (("BPP", "2.03", "Patrimônio Líquido Consolidado", equity * 1e9),
                                    ("BPP", "2.02.01", "Empréstimos e Financiamentos", equity * 0.4e9),
                                    ("BPA", "1.01.01", "Caixa e Equivalentes de Caixa", equity * 0.1e9)):
            statements.append({"doc": "ITR", "statement": st, "cnpj": cnpj, "cvm_code": code,
                               "company": f"{ticker[:4]} SA", "ref_date": ref, "version": 1, "period_start": None,
                               "period_end": ref, "account_code": acct, "account_name": name, "value_brl": val})
        shares.append({"doc": "ITR", "cnpj": cnpj, "ref_date": ref, "version": 1, "on_shares": n_shares * 1e9,
                       "pn_shares": 0.0, "total_shares": n_shares * 1e9, "on_treasury": 0.0, "pn_treasury": 0.0})

    write_lake(settings, "cvm_tickers", "synthetic", pd.DataFrame(tickers), contracts.cvm_tickers)
    write_lake(settings, "cvm_statements", "synthetic", pd.DataFrame(statements), contracts.cvm_statements)
    write_lake(settings, "cvm_share_count", "synthetic", pd.DataFrame(shares), contracts.cvm_share_count)

    registry, monthly = [], []
    for j, (ticker, nav) in enumerate((("MXRF11", 9.6), ("VISC11", 112.0))):
        cnpj = f"11.111.111/0001-{j:02d}"
        registry.append({"cnpj": cnpj, "fund_name": ticker, "isin": f"BR{ticker[:4]}ACNOR0",
                         "ref_date": pd.Timestamp(y, 1, 1)})
        for m in pd.date_range(end=pd.Timestamp(end), periods=12, freq="MS"):
            monthly.append({"cnpj": cnpj, "ref_date": m, "nav_per_share": nav * (1 + rng.normal(0, 0.01)),
                            "dividend_yield_month": 0.009 + rng.normal(0, 0.0005), "shareholders": 1e5,
                            "net_assets": nav * 1e8})
    write_lake(settings, "cvm_fii_registry", "synthetic", pd.DataFrame(registry), contracts.cvm_fii_registry)
    write_lake(settings, "cvm_fii_monthly", "synthetic", pd.DataFrame(monthly), contracts.cvm_fii_monthly)
    return {"cvm_statements": len(statements), "cvm_share_count": len(shares), "cvm_fii_monthly": len(monthly)}


def default_window(today: date | None = None) -> tuple[date, date]:
    end = (today or date.today()) - timedelta(days=1)
    return end - timedelta(days=540), end
