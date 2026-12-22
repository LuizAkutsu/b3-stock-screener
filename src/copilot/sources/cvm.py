"""CVM open data (dados.cvm.gov.br): material facts (IPE), tickers (FCA), financial statements (DFP/ITR)
and the monthly report of real-estate funds (FII). All yearly ZIPs of semicolon-separated CSVs.
"""

from __future__ import annotations

import hashlib
import io
import zipfile

import pandas as pd

from copilot import contracts
from copilot.http import get_bytes
from copilot.settings import Settings
from copilot.storage import land_raw, write_lake

BASE = "https://dados.cvm.gov.br/dados"

# assets, liabilities + equity, income statement, cash flow (direct or indirect method)
STATEMENTS = ("BPA", "BPP", "DRE", "DFC_MD", "DFC_MI")

# Bump when the parsing or filtering changes: already-downloaded files are then reprocessed.
STATEMENTS_PARSER = "4"

# Only the lines the fundamentals need: keeps the lake small and the private repo light.
# Banks and insurers use another chart of accounts (equity is 2.07 or 2.08, not 2.03), so the top-level lines
# are kept and equity is found by name in the warehouse.
BALANCE_LINES = {
    "BPA": {"1.01.01", "1.01.02"},  # cash, short-term investments
    "BPP": {"2.01.04", "2.02.01"},  # loans, short and long term
}
MINORITY_NAME = r"(?i)n[aã]o controladores"
PARENT_NAME = r"(?i)controladora"  # net income attributable to the controlling shareholders (3.11.01, 3.09.01...)
DIVIDEND_NAME = r"(?i)dividend|juros sobre (o )?capital|\bjcp\b"


def keep_lines(df: pd.DataFrame, statement: str) -> pd.DataFrame:
    code = df["account_code"].astype(str)
    if statement in BALANCE_LINES:
        top = code.str.count(r"\.") <= 1
        minority = df["account_name"].fillna("").str.contains(MINORITY_NAME) & (code.str.count(r"\.") == 2)
        return df[top | code.isin(BALANCE_LINES[statement]) | minority]
    if statement == "DRE":
        parent = (code.str.count(r"\.") == 2) & df["account_name"].fillna("").str.contains(PARENT_NAME)
        return df[code.str.startswith("3") & ((code.str.count(r"\.") <= 1) | parent)]
    # cash flow: operating cash flow, plus dividends and interest on capital paid inside financing activities
    paid = code.str.startswith("6.03") & df["account_name"].fillna("").str.contains(DIVIDEND_NAME)
    return df[paid | code.eq("6.01")]


def _read_csv(zf: zipfile.ZipFile, name: str) -> pd.DataFrame:
    data = zf.read(name)
    for enc in ("utf-8", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(data), sep=";", dtype=str, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"could not decode {name}")


def _find(zf: zipfile.ZipFile, contains: str) -> str:
    matches = [n for n in zf.namelist() if contains in n.lower()]
    if not matches:
        raise FileNotFoundError(f"no file containing {contains!r} in {zf.namelist()[:10]}")
    return sorted(matches, key=len)[0]


def _col(df: pd.DataFrame, *candidates: str) -> pd.Series:
    """First matching column, tolerating renames across CVM layout versions."""
    for c in candidates:
        if c in df.columns:
            return df[c]
    for c in df.columns:
        if any(c.lower().startswith(x.lower()) for x in candidates):
            return df[c]
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def _dt(series: pd.Series) -> pd.Series:
    """Parse dates; typos in the source (e.g. year 0201) become NaT instead of breaking the load."""
    d = pd.to_datetime(series, errors="coerce")
    return d.where((d >= pd.Timestamp("1990-01-01")) & (d <= pd.Timestamp("2100-12-31")))


def _fetch_zip(settings: Settings, source: str, url: str) -> tuple[zipfile.ZipFile, str]:
    content = get_bytes(url, timeout=300)
    raw = land_raw(settings, source, url.rsplit("/", 1)[-1], content, {"url": url})
    return zipfile.ZipFile(io.BytesIO(content)), raw.sha256


# --- IPE: material facts and other filings -------------------------------------------------------

def parse_ipe(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "cnpj": _col(df, "CNPJ_Companhia"),
            "company": _col(df, "Nome_Companhia"),
            "cvm_code": _col(df, "Codigo_CVM"),
            "ref_date": _dt(_col(df, "Data_Referencia")),
            "category": _col(df, "Categoria"),
            "doc_type": _col(df, "Tipo"),
            "species": _col(df, "Especie"),
            "subject": _col(df, "Assunto"),
            "delivered_at": _dt(_col(df, "Data_Entrega")),
            "protocol": _col(df, "Protocolo_Entrega"),
            "version": pd.to_numeric(_col(df, "Versao"), errors="coerce").fillna(1).astype("int64"),
            "url": _col(df, "Link_Download"),
        }
    )
    # A few filings come without a protocol number; give them a stable surrogate built from their content.
    missing = out["protocol"].isna() | (out["protocol"].astype(str).str.strip() == "")
    keys = out[["cnpj", "ref_date", "category", "subject", "url"]].apply(
        lambda r: "|".join("" if pd.isna(x) else str(x) for x in r), axis=1)
    surrogate = (keys
                 .map(lambda k: "NOPROT-" + hashlib.sha1(k.encode()).hexdigest()[:16]))
    out.loc[missing, "protocol"] = surrogate[missing]
    return out.drop_duplicates(["protocol", "version"])


def ingest_ipe(settings: Settings, year: int) -> int:
    zf, sha = _fetch_zip(settings, "cvm_ipe", f"{BASE}/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip")
    df = parse_ipe(_read_csv(zf, _find(zf, "ipe_cia_aberta")))
    write_lake(settings, "cvm_ipe", str(year), df, contracts.cvm_ipe, source_sha256=sha)
    return len(df)


# --- FCA: ticker <-> company mapping ------------------------------------------------------------

def parse_fca(general: pd.DataFrame, securities: pd.DataFrame) -> pd.DataFrame:
    codes = pd.DataFrame(
        {"cnpj": _col(general, "CNPJ_Companhia"), "cvm_code": _col(general, "Codigo_CVM")}
    ).drop_duplicates("cnpj")
    sec = pd.DataFrame(
        {
            "cnpj": _col(securities, "CNPJ_Companhia"),
            "company": _col(securities, "Nome_Empresarial"),
            "ticker": _col(securities, "Codigo_Negociacao").str.strip().str.upper(),
            "security_type": _col(securities, "Valor_Mobiliario"),
            "market": _col(securities, "Mercado"),
            "ref_date": pd.to_datetime(_col(securities, "Data_Referencia"), errors="coerce"),
        }
    )
    sec = sec[sec["ticker"].fillna("").str.fullmatch(r"[A-Z0-9]{4,12}")]
    out = sec.merge(codes, on="cnpj", how="left")
    out["cvm_code"] = out["cvm_code"].fillna("")
    out = out.sort_values("ref_date").drop_duplicates(["ticker"], keep="last")
    return out[["cnpj", "company", "cvm_code", "ticker", "security_type", "market", "ref_date"]]


def ingest_fca(settings: Settings, year: int) -> int:
    zf, sha = _fetch_zip(settings, "cvm_fca", f"{BASE}/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{year}.zip")
    general = _read_csv(zf, _find(zf, "_geral_"))
    securities = _read_csv(zf, _find(zf, "valor_mobiliario"))
    df = parse_fca(general, securities)
    write_lake(settings, "cvm_tickers", str(year), df, contracts.cvm_tickers, source_sha256=sha)
    return len(df)


# --- DFP / ITR: financial statements ------------------------------------------------------------

def parse_statement(df: pd.DataFrame, doc: str, statement: str) -> pd.DataFrame:
    order = (_col(df, "ORDEM_EXERC").fillna("").str.normalize("NFKD")
             .str.encode("ascii", "ignore").str.decode("ascii").str.upper())
    df = df[order == "ULTIMO"]  # keep the current period, drop the prior-year comparison column
    scale = _col(df, "ESCALA_MOEDA").map({"MIL": 1000.0, "UNIDADE": 1.0}).fillna(1.0)
    return pd.DataFrame(
        {
            "doc": doc,
            "statement": statement,
            "cnpj": _col(df, "CNPJ_CIA"),
            "cvm_code": _col(df, "CD_CVM"),
            "company": _col(df, "DENOM_CIA"),
            "ref_date": pd.to_datetime(_col(df, "DT_REFER")),
            "version": pd.to_numeric(_col(df, "VERSAO")).astype("int64"),
            "period_start": pd.to_datetime(_col(df, "DT_INI_EXERC"), errors="coerce"),
            "period_end": pd.to_datetime(_col(df, "DT_FIM_EXERC")),
            "account_code": _col(df, "CD_CONTA"),
            "account_name": _col(df, "DS_CONTA"),
            "value_brl": pd.to_numeric(_col(df, "VL_CONTA"), errors="coerce") * scale,
        }
    )


def _statements(zf: zipfile.ZipFile, doc: str, scope: str) -> pd.DataFrame:
    frames = []
    for st in STATEMENTS:
        try:
            name = _find(zf, f"_{st.lower()}_{scope}_")
        except FileNotFoundError:
            continue
        kind = "DFC" if st.startswith("DFC") else st
        frames.append(keep_lines(parse_statement(_read_csv(zf, name), doc, kind), kind))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["cnpj"])


def prefer_consolidated(con: pd.DataFrame, ind: pd.DataFrame) -> pd.DataFrame:
    """Companies without subsidiaries (Sanepar, for one) only file individual statements."""
    only_ind = ind[~ind["cnpj"].isin(con["cnpj"])]
    return pd.concat([con, only_ind], ignore_index=True) if len(only_ind) else con


def ingest_statements(settings: Settings, doc: str, year: int) -> int:
    doc_l = doc.lower()
    zf, sha = _fetch_zip(settings, f"cvm_{doc_l}",
                         f"{BASE}/CIA_ABERTA/DOC/{doc}/DADOS/{doc_l}_cia_aberta_{year}.zip")
    df = prefer_consolidated(_statements(zf, doc, "con"), _statements(zf, doc, "ind"))
    write_lake(settings, "cvm_statements", f"{doc_l}_{year}", df, contracts.cvm_statements, source_sha256=sha,
               parser_version=STATEMENTS_PARSER)
    shares = parse_share_count(_read_csv(zf, _find(zf, "composicao_capital")), doc)
    write_lake(settings, "cvm_share_count", f"{doc_l}_{year}", shares, contracts.cvm_share_count, source_sha256=sha,
               parser_version=STATEMENTS_PARSER)
    return len(df)


def parse_share_count(df: pd.DataFrame, doc: str) -> pd.DataFrame:
    def num(*names: str) -> pd.Series:
        for n in names:
            if n in df.columns:
                v = pd.to_numeric(df[n], errors="coerce")
                return v.where(v >= 0)  # a few filings carry negative treasury counts: treat as unknown
        return pd.Series([float("nan")] * len(df), index=df.index)

    out = pd.DataFrame(
        {
            "doc": doc,
            "cnpj": _col(df, "CNPJ_CIA"),
            "ref_date": pd.to_datetime(_col(df, "DT_REFER")),
            "version": pd.to_numeric(_col(df, "VERSAO")).astype("int64"),
            "on_shares": num("QT_ACAO_ORDIN_CAP_INTEGR", "QT_ACAO_ORDINARIA_CAP_INTEGR"),
            "pn_shares": num("QT_ACAO_PREF_CAP_INTEGR", "QT_ACAO_PREFERENCIAL_CAP_INTEGR"),
            "total_shares": num("QT_ACAO_TOTAL_CAP_INTEGR"),
            "on_treasury": num("QT_ACAO_ORDIN_TESOURO", "QT_ACAO_ORDINARIA_TESOURO"),
            "pn_treasury": num("QT_ACAO_PREF_TESOURO", "QT_ACAO_PREFERENCIAL_TESOURO"),
        }
    )
    return out.sort_values("version").drop_duplicates(["cnpj", "ref_date"], keep="last")


# --- FII monthly report -------------------------------------------------------------------------

def parse_fii(df: pd.DataFrame) -> pd.DataFrame:
    def num(*names: str) -> pd.Series:
        return pd.to_numeric(_col(df, *names), errors="coerce")

    out = pd.DataFrame(
        {
            "cnpj": _col(df, "CNPJ_Fundo_Classe", "CNPJ_Fundo"),
            "ref_date": pd.to_datetime(_col(df, "Data_Referencia")),
            "nav_per_share": num("Valor_Patrimonial_Cotas"),
            "dividend_yield_month": num("Percentual_Dividend_Yield_Mes"),
            "shareholders": num("Total_Numero_Cotistas"),
            "net_assets": num("Patrimonio_Liquido"),
        }
    )
    if "Versao" in df.columns:
        out["_v"] = pd.to_numeric(df["Versao"], errors="coerce")
        out = out.sort_values("_v").drop(columns="_v")
    return out.drop_duplicates(["cnpj", "ref_date"], keep="last")


def parse_fii_registry(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "cnpj": _col(df, "CNPJ_Fundo_Classe", "CNPJ_Fundo"),
            "fund_name": _col(df, "Nome_Fundo_Classe", "Nome_Fundo"),
            "isin": _col(df, "Codigo_ISIN").fillna("").str.strip().str.upper(),
            "ref_date": pd.to_datetime(_col(df, "Data_Referencia")),
        }
    )
    out = out[out["isin"].str.fullmatch(r"BR[A-Z0-9]{10}")]
    return out.sort_values("ref_date").drop_duplicates(["isin"], keep="last")


def ingest_fii(settings: Settings, year: int) -> int:
    zf, sha = _fetch_zip(settings, "cvm_fii", f"{BASE}/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{year}.zip")
    df = parse_fii(_read_csv(zf, _find(zf, "complemento")))
    write_lake(settings, "cvm_fii_monthly", str(year), df, contracts.cvm_fii_monthly, source_sha256=sha)
    reg = parse_fii_registry(_read_csv(zf, _find(zf, "_geral_")))
    write_lake(settings, "cvm_fii_registry", str(year), reg, contracts.cvm_fii_registry, source_sha256=sha)
    return len(df)
