import json
from datetime import date

import pandas as pd
import pytest

from copilot import contracts
from copilot.settings import get_settings
from copilot.sources import b3_cotahist, bcb_sgs, cvm, investor, tesouro
from copilot.storage import ContractViolation, land_raw, write_lake
from copilot.synthetic import cotahist_line


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_DATA_DIR", str(tmp_path))
    return get_settings()


def test_cotahist_parses_fixed_width_and_keeps_cash_market_only():
    line = cotahist_line(date(2026, 12, 15), "PETR4", "02", 38.10, 39.00, 37.95, 38.91, 41234, 52_000_000)
    option = line[:24] + "070" + line[27:]  # same line on the options market must be dropped
    text = "\n".join(["00COTAHIST.2026", line, option, "99COTAHIST.2026"])
    df = b3_cotahist.parse(text)
    assert len(df) == 1
    row = df.iloc[0]
    assert row.ticker == "PETR4" and row.close == 38.91 and row.trades == 41234
    contracts.b3_prices_daily.validate(df)


def test_cotahist_daily_url_format():
    assert b3_cotahist.daily_url(date(2026, 3, 9)).endswith("COTAHIST_D09032026.ZIP")


def test_bcb_parse():
    payload = json.dumps([{"data": "02/01/2026", "valor": "0.055131"}]).encode()
    df = bcb_sgs.parse(payload, 12)
    assert df.loc[0, "series_name"] == "cdi_daily_pct"
    assert df.loc[0, "ref_date"] == pd.Timestamp("2026-01-02")
    contracts.bcb_series.validate(df)


def test_tesouro_parse_brazilian_decimals():
    csv = ("Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;"
           "PU Venda Manha;PU Base Manha\n"
           "Tesouro IPCA+;15/05/2045;12/12/2026;7,21;7,33;1.234,56;1.220,10;1.219,90\n")
    df = tesouro.parse(csv.encode("latin-1"))
    assert df.loc[0, "rate_buy"] == pytest.approx(7.21)
    assert df.loc[0, "pu_buy"] == pytest.approx(1234.56)
    contracts.tesouro_bonds.validate(df)


def test_cvm_statement_keeps_current_period_and_applies_scale():
    raw = pd.DataFrame({
        "CNPJ_CIA": ["1", "1"], "DT_REFER": ["2026-09-30"] * 2, "VERSAO": ["1", "1"],
        "DENOM_CIA": ["X SA"] * 2, "CD_CVM": ["999"] * 2, "ESCALA_MOEDA": ["MIL"] * 2,
        "ORDEM_EXERC": ["ÚLTIMO", "PENÚLTIMO"], "DT_INI_EXERC": ["2026-01-01"] * 2,
        "DT_FIM_EXERC": ["2026-09-30", "2025-09-30"], "CD_CONTA": ["3.11", "3.11"],
        "DS_CONTA": ["Lucro"] * 2, "VL_CONTA": ["150.5", "120"],
    })
    df = cvm.parse_statement(raw, "ITR", "DRE")
    assert len(df) == 1 and df.iloc[0].value_brl == pytest.approx(150_500)
    contracts.cvm_statements.validate(df)


def test_cvm_fca_maps_tickers_to_cvm_codes():
    general = pd.DataFrame({"CNPJ_Companhia": ["1"], "Codigo_CVM": ["9512"]})
    sec = pd.DataFrame({"CNPJ_Companhia": ["1", "1"], "Nome_Empresarial": ["P SA", "P SA"],
                        "Codigo_Negociacao": ["PETR4", "N/A"], "Valor_Mobiliario": ["Ações"] * 2,
                        "Mercado": ["Bolsa"] * 2, "Data_Referencia": ["2026-01-01"] * 2})
    df = cvm.parse_fca(general, sec)
    assert df.ticker.tolist() == ["PETR4"] and df.cvm_code.iloc[0] == "9512"


def test_cvm_fii_tolerates_renamed_cnpj_column():
    raw = pd.DataFrame({"CNPJ_Fundo_Classe": ["11"], "Data_Referencia": ["2026-10-01"],
                        "Valor_Patrimonial_Cotas": ["101.2"], "Percentual_Dividend_Yield_Mes": ["0.0089"]})
    df = cvm.parse_fii(raw)
    assert df.iloc[0].cnpj == "11" and df.iloc[0].nav_per_share == pytest.approx(101.2)
    contracts.cvm_fii_monthly.validate(df)


def test_b3_trades_export_and_stable_ids_for_real_repeats():
    raw = pd.DataFrame({
        "Data do Negócio": ["24/11/2026", "24/11/2026"],
        "Tipo de Movimentação": ["Compra", "Compra"],
        "Mercado": ["Mercado Fracionário"] * 2, "Prazo/Vencimento": ["-"] * 2,
        "Instituição": [None, None], "Código de Negociação": ["GXUS11F", "GXUS11F"],
        "Quantidade": ["1", "1"], "Preço": ["118,35", "118,35"], "Valor": ["118,35", "118,35"],
    })
    df = investor.parse_trades(raw)
    assert df.ticker.tolist() == ["GXUS11", "GXUS11"]  # fractional suffix removed
    assert df.trade_id.nunique() == 2  # two identical real trades survive
    again = investor.parse_trades(raw)
    assert df.trade_id.tolist() == again.trade_id.tolist()  # re-importing gives the same ids
    contracts.investor_trades.validate(df)


def test_b3_events_export():
    raw = pd.DataFrame({
        "Entrada/Saída": ["Credito"], "Data": ["15/12/2026"], "Movimentação": ["Juros Sobre Capital Próprio"],
        "Produto": ["ITUB4 - ITAU UNIBANCO HOLDING S.A."], "Instituição": ["XP"],
        "Quantidade": ["423"], "Preço unitário": ["0,0153"], "Valor da Operação": ["6,47"],
    })
    df = investor.parse_events(raw)
    assert df.iloc[0].event_type == "jcp" and df.iloc[0].ticker == "ITUB4"
    assert df.iloc[0].amount_brl == pytest.approx(6.47)


def test_unknown_inbox_file_goes_to_quarantine(settings):
    (settings.inbox_dir / "random.csv").write_text("a,b\n1,2\n")
    with pytest.raises(ContractViolation):
        investor.process_inbox(settings)
    assert (settings.quarantine_dir / "inbox" / "random.csv").exists()


def test_contract_violation_is_quarantined_not_written(settings):
    bad = pd.DataFrame({"series_code": [12], "series_name": ["cdi"], "ref_date": ["not a date"], "value": [1.0]})
    with pytest.raises(ContractViolation):
        write_lake(settings, "bcb_series", "sgs_12", bad, contracts.bcb_series)
    assert not (settings.lake_dir / "bcb_series" / "sgs_12.parquet").exists()
    assert list((settings.quarantine_dir / "bcb_series").glob("*.txt"))


def test_raw_landing_is_idempotent(settings):
    a = land_raw(settings, "demo", "f.txt", b"same bytes")
    b = land_raw(settings, "demo", "f.txt", b"same bytes")
    assert a.is_new and not b.is_new and a.path == b.path
    manifest = (settings.raw_dir / "demo" / "_manifest.jsonl").read_text().strip().splitlines()
    assert len(manifest) == 1


def test_balances_csv(settings):
    pd.DataFrame({"month": ["2026-11-30"], "institution": ["Banco A"], "bucket": ["Reserva"],
                  "balance_brl": ["12.345,67"]}).to_csv(settings.inbox_dir / "balances_2026-11.csv", index=False)
    res = investor.process_inbox(settings)
    assert res[0].kind == "balances"
    out = pd.read_parquet(next((settings.lake_dir / "balances").glob("*.parquet")))
    assert out.balance_brl.iloc[0] == pytest.approx(12345.67)
    assert out.month.iloc[0] == pd.Timestamp("2026-11-01")




def test_cvm_ipe_handles_missing_protocol_and_bad_dates():
    raw = pd.DataFrame({
        "CNPJ_Companhia": ["1", "1"], "Nome_Companhia": ["X SA"] * 2, "Codigo_CVM": ["9"] * 2,
        "Data_Referencia": ["0201-12-31", "2025-03-01"], "Categoria": ["Fato Relevante"] * 2,
        "Tipo": [None, None], "Especie": [None, None], "Assunto": ["A", "B"],
        "Data_Entrega": ["2025-03-02", "2025-03-02"], "Protocolo_Entrega": [None, "123"],
        "Versao": ["1", "1"], "Link_Download": ["u1", "u2"],
    })
    df = cvm.parse_ipe(raw)
    assert df.protocol.iloc[0].startswith("NOPROT-") and pd.isna(df.ref_date.iloc[0])
    contracts.cvm_ipe.validate(df)


def test_empty_inbox_still_gives_typed_datasets(settings):
    assert investor.process_inbox(settings) == []
    for dataset in contracts.ALL:
        df = pd.read_parquet(settings.lake_dir / dataset / "_empty.parquet")
        assert df.empty and "_loaded_at" in df.columns


def test_cvm_keeps_only_the_lines_fundamentals_need():
    df = pd.DataFrame({"account_code": ["3.01", "3.01.01", "3.11.01", "6.03.05", "6.03.01"],
                       "account_name": ["Receita", "x", "Lucro controladora", "Dividendos pagos", "Empréstimos"]})
    assert cvm.keep_lines(df, "DRE").account_code.tolist() == ["3.01", "3.11.01"]
    assert cvm.keep_lines(df, "DFC").account_code.tolist() == ["6.03.05"]
    bpp = pd.DataFrame({"account_code": ["2", "2.07", "2.07.01", "2.07.09", "2.02.01"],
                        "account_name": ["Passivo", "Patrimônio Líquido Consolidado", "Capital",
                                         "Participação dos Não Controladores", "Empréstimos"]})
    assert cvm.keep_lines(bpp, "BPP").account_code.tolist() == ["2", "2.07", "2.07.09", "2.02.01"]


def test_cvm_share_count_and_fii_registry():
    raw = pd.DataFrame({"CNPJ_CIA": ["1"], "DT_REFER": ["2026-09-30"], "VERSAO": ["2"],
                        "QT_ACAO_ORDIN_CAP_INTEGR": ["1000"], "QT_ACAO_PREF_CAP_INTEGR": ["500"],
                        "QT_ACAO_TOTAL_CAP_INTEGR": ["1500"], "QT_ACAO_ORDIN_TESOURO": ["10"],
                        "QT_ACAO_PREF_TESOURO": ["0"]})
    shares = cvm.parse_share_count(raw, "ITR")
    contracts.cvm_share_count.validate(shares)
    assert shares.on_shares.iloc[0] == 1000 and shares.on_treasury.iloc[0] == 10
    reg = cvm.parse_fii_registry(pd.DataFrame({"CNPJ_Fundo_Classe": ["9"], "Nome_Fundo_Classe": ["F"],
                                               "Codigo_ISIN": [" brkncrctf000 "], "Data_Referencia": ["2026-10-01"]}))
    assert reg["isin"].tolist() == ["BRKNCRCTF000"]
    contracts.cvm_fii_registry.validate(reg)


def test_individual_statements_only_fill_companies_without_consolidated():
    import pandas as pd

    from copilot.sources.cvm import keep_lines, prefer_consolidated

    con = pd.DataFrame({"cnpj": ["A"], "v": [1]})
    ind = pd.DataFrame({"cnpj": ["A", "B"], "v": [9, 2]})
    assert prefer_consolidated(con, ind)["v"].tolist() == [1, 2]
    dfc = pd.DataFrame({"account_code": ["6.01", "6.01.01", "6.03.05", "6.03.06"],
                        "account_name": ["Caixa Operacional", "Ajustes", "Dividendos pagos", "Empréstimos"]})
    assert keep_lines(dfc, "DFC")["account_code"].tolist() == ["6.01", "6.03.05"]
