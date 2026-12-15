from __future__ import annotations

import sys
from pathlib import Path

ROBO_DIR = Path(__file__).resolve().parents[1]
if str(ROBO_DIR) not in sys.path:
    sys.path.insert(0, str(ROBO_DIR))

from modules.faturas import (
    detectar_anomalias,
    extrair_campos_texto_fatura,
    normalizar_documento_fatura,
    parse_valor_fatura,
)


def test_parse_valor_fatura_br_e_en() -> None:
    assert parse_valor_fatura("1.500,00") == 1500.00
    assert parse_valor_fatura("1,200.00") == 1200.00
    assert parse_valor_fatura("2380.75") == 2380.75
    assert parse_valor_fatura("850,50") == 850.50
    assert parse_valor_fatura("invalido") is None


def test_normalizar_documento_cnpj_e_nif() -> None:
    assert normalizar_documento_fatura("22333444000181") == "22.333.444/0001-81"
    assert normalizar_documento_fatura("512345678") == "512345678"
    assert normalizar_documento_fatura("12345") is None


def test_extrair_tres_leiautes() -> None:
    texto_br = """
    Numero: NF-2026-0101
    Emissao: 03/11/2026        Vencimento: 03/12/2026
    CNPJ: 11.222.333/0001-81
    Contato: faturamento@alfatec.com.br
    VALOR TOTAL: R$ 1.500,00
    """
    c1 = extrair_campos_texto_fatura(texto_br)
    assert c1["numero"] == "NF-2026-0101"
    assert c1["documento"] == "11.222.333/0001-81"
    assert c1["emissao"] == "03/11/2026"
    assert c1["vencimento"] == "03/12/2026"
    assert c1["valor_original"] == 1500.00
    assert c1["email_contato"] == "faturamento@alfatec.com.br"

    texto_en = """
    Invoice number: NF-2026-0109
    Tax ID: 512345678
    Date: 2026-11-11   Due date: 2026-12-11
    Billing contact: billing@cloudnorth.io
    Total: USD 1,200.00
    """
    c3 = extrair_campos_texto_fatura(texto_en)
    assert c3["numero"] == "NF-2026-0109"
    assert c3["documento"] == "512345678"
    assert c3["emissao"] == "11/11/2026"
    assert c3["vencimento"] == "11/12/2026"
    assert c3["valor_original"] == 1200.00
    assert c3["email_contato"] == "billing@cloudnorth.io"


def test_regex_nao_captura_subtotal_em_vez_de_total() -> None:
    texto = """
    INVOICE
    Invoice number: NF-2026-0999
    Tax ID: 512345678
    Date: 2026-11-11   Due date: 2026-12-11
    Billing contact: billing@cloudnorth.io
    Subtotal: USD 1,000.00
    Taxes: USD 200.00
    Total: USD 1,200.00
    """
    campos = extrair_campos_texto_fatura(texto)
    assert campos["valor_original"] == 1200.00


def test_carregar_fornecedores_linha_curta_e_arquivo_ausente(tmp_path: Path) -> None:
    import logging
    import openpyxl
    from modules.faturas import carregar_fornecedores

    logger = logging.getLogger("test_faturas")
    assert carregar_fornecedores(tmp_path / "nao_existe.xlsx", logger) == {}

    xlsx = tmp_path / "fornecedores_parcial.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["documento", "razao_social", "categoria", "email", "moeda"])
    ws.append(["11.222.333/0001-81", "Empresa Curta"])  # faltam 3 colunas
    wb.save(xlsx)

    dados = carregar_fornecedores(xlsx, logger)
    assert "11222333000181" in dados
    assert dados["11222333000181"]["razao_social"] == "Empresa Curta"
    assert dados["11222333000181"]["moeda"] == "BRL"


def test_detectar_anomalias_duplicado_data_e_alcada() -> None:
    faturas = [
        {"arquivo": "a.pdf", "numero": "NF-2026-0001", "emissao": "10/11/2026", "vencimento": "05/11/2026", "valor_brl": 15000.00},
        {"arquivo": "b.pdf", "numero": "NF-2026-0001", "emissao": "01/11/2026", "vencimento": "30/11/2026", "valor_brl": 500.00},
    ]
    anomalias = detectar_anomalias(faturas, limite_alcada=10000.00)
    pares = [(a["arquivo"], a["tipo"]) for a in anomalias]
    assert ("a.pdf", "NUMERO_DUPLICADO") in pares
    assert ("b.pdf", "NUMERO_DUPLICADO") in pares
    assert ("a.pdf", "VENCIMENTO_ANTES_EMISSAO") in pares
    assert ("a.pdf", "VALOR_ACIMA_ALCADA") in pares
