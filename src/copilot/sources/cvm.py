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

STATEMENTS = ("BPA", "BPP", "DRE")  # assets, liabilities + equity, income statement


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


def ingest_statements(settings: Settings, doc: str, year: int) -> int:
    doc_l = doc.lower()
    zf, sha = _fetch_zip(settings, f"cvm_{doc_l}",
                         f"{BASE}/CIA_ABERTA/DOC/{doc}/DADOS/{doc_l}_cia_aberta_{year}.zip")
    frames = []
    for st in STATEMENTS:
        name = _find(zf, f"_{st.lower()}_con_")
        frames.append(parse_statement(_read_csv(zf, name), doc, st))
    df = pd.concat(frames, ignore_index=True)
    write_lake(settings, "cvm_statements", f"{doc_l}_{year}", df, contracts.cvm_statements, source_sha256=sha)
    return len(df)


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


def ingest_fii(settings: Settings, year: int) -> int:
    zf, sha = _fetch_zip(settings, "cvm_fii", f"{BASE}/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{year}.zip")
    df = parse_fii(_read_csv(zf, _find(zf, "complemento")))
    write_lake(settings, "cvm_fii_monthly", str(year), df, contracts.cvm_fii_monthly, source_sha256=sha)
    return len(df)
