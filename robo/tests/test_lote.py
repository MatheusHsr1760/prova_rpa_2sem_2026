from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROBO_DIR = Path(__file__).resolve().parents[1]
if str(ROBO_DIR) not in sys.path:
    sys.path.insert(0, str(ROBO_DIR))

from modules.lote import (
    formatar_cnpj,
    ler_arquivo_lote,
    normalizar_data,
    normalizar_valor,
    processar_registros_lote,
    validar_cnpj,
)


class TestValidarCnpj:
    @pytest.mark.parametrize(
        "cnpj",
        [
            "11.222.333/0001-81",
            "11222333000181",
            "22333444000181",
            "88.999.000/0001-98",
            " 44.555.666/0001-81 ",
        ],
    )
    def test_cnpj_valido(self, cnpj: str) -> None:
        assert validar_cnpj(cnpj) is True

    @pytest.mark.parametrize(
        "cnpj",
        [
            "",
            None,
            "11.222.333/0001-00",  # digito verificador invalido
            "12.345.678/0001",     # menos de 14 digitos
            "123456789012345",     # mais de 14 digitos
            "00.000.000/0000-00",  # todos digitos iguais
            "11111111111111",      # todos digitos iguais
            "abc",
        ],
    )
    def test_cnpj_invalido(self, cnpj: str | None) -> None:
        assert validar_cnpj(cnpj) is False

    def test_formatar_cnpj(self) -> None:
        assert formatar_cnpj("11222333000181") == "11.222.333/0001-81"


class TestNormalizarValor:
    @pytest.mark.parametrize(
        "entrada,esperado",
        [
            ("1.250,00", 1250.00),
            ("R$ 12.500,00", 12500.00),
            ("  830.40 ", 830.40),
            ("450,9", 450.90),
            ("10000.00", 10000.00),
            ("R$ 10.000,01", 10000.01),
            ("-50,00", -50.00),
            ("0,00", 0.00),
        ],
    )
    def test_valores_numericos(self, entrada: str, esperado: float) -> None:
        assert normalizar_valor(entrada) == esperado

    @pytest.mark.parametrize("entrada", ["", "   ", None, "abc", "R$ ", "NaN", "inf"])
    def test_valores_invalidos(self, entrada: str | None) -> None:
        assert normalizar_valor(entrada) is None


class TestNormalizarData:
    @pytest.mark.parametrize(
        "entrada,esperado",
        [
            ("05/12/2026", "05/12/2026"),
            ("2026-12-06", "06/12/2026"),
            (" 2026-01-09 ", "09/01/2026"),
        ],
    )
    def test_datas_validas(self, entrada: str, esperado: str) -> None:
        assert normalizar_data(entrada) == esperado

    @pytest.mark.parametrize("entrada", ["", None, "31/02/2026", "2026/12/06", "data-invalida"])
    def test_datas_invalidas(self, entrada: str | None) -> None:
        assert normalizar_data(entrada) is None


class TestRegrasLote:
    def test_break_erro_critico_marca_restante_nao_processado(self) -> None:
        linhas = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "500,00", "vencimento": "05/12/2026"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "22.333.444/0001-81", "valor": "-10,00", "vencimento": "06/12/2026"},
            {"id_pagamento": "PG-3", "cnpj_fornecedor": "33.444.555/0001-81", "valor": "200,00", "vencimento": "07/12/2026"},
        ]
        res = processar_registros_lote("lote_x", linhas, {}, 10000.0, 5000.0)
        assert [r["status"] for r in res] == ["APROVADO", "ERRO_CRITICO", "NAO_PROCESSADO"]
        assert res[1]["cnpj"] == ""
        assert res[2]["valor"] == ""

    def test_valor_vazio_e_zero_geram_erro_critico(self) -> None:
        linhas = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "", "vencimento": "05/12/2026"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "0,00", "vencimento": "06/12/2026"},
        ]
        res = processar_registros_lote("lote_vazio", linhas, {}, 10000.0, 5000.0)
        assert [r["status"] for r in res] == ["ERRO_CRITICO", "NAO_PROCESSADO"]

    def test_cnpj_invalido_preserva_original_sem_espacos(self) -> None:
        linhas = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": " 11.222.333/0001-00 ", "valor": "300,00", "vencimento": "09/12/2026"},
        ]
        res = processar_registros_lote("lote_c", linhas, {}, 10000.0, 5000.0)
        assert res[0]["status"] == "REJEITADO_CADASTRO"
        assert res[0]["cnpj"] == "11.222.333/0001-00"

    def test_alteracao_limite_alcada(self) -> None:
        linhas = [
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "11222333000181", "valor": "5000.00", "vencimento": "2026-12-10"},
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "11222333000181", "valor": "5000.01", "vencimento": "2026-12-10"},
        ]
        res_padrao = processar_registros_lote("lote_a", linhas, {}, 10000.0, 5000.0)
        assert [r["status"] for r in res_padrao] == ["APROVADO", "APROVADO"]

        res_reduzido = processar_registros_lote("lote_a", linhas, {}, 5000.0, 5000.0)
        assert [r["status"] for r in res_reduzido] == ["APROVADO", "AUDITORIA"]

    def test_regra_marketing_cadastrado_vs_nao_cadastrado(self) -> None:
        categorias = {"55666777000181": "Marketing"}
        linhas = [
            # Marketing igual ao limite -> APROVADO (regra e estritamente >)
            {"id_pagamento": "PG-1", "cnpj_fornecedor": "55666777000181", "valor": "5000.00", "vencimento": "10/12/2026"},
            # Marketing acima do limite -> AUDITORIA
            {"id_pagamento": "PG-2", "cnpj_fornecedor": "55.666.777/0001-81", "valor": "5000.01", "vencimento": "10/12/2026"},
            # CNPJ valido NAO cadastrado no fornecedores.xlsx acima de 5000 -> APROVADO
            {"id_pagamento": "PG-3", "cnpj_fornecedor": "11.222.333/0001-81", "valor": "7500.00", "vencimento": "10/12/2026"},
        ]
        res = processar_registros_lote("lote_m", linhas, categorias, 10000.0, 5000.0)
        assert [r["status"] for r in res] == ["APROVADO", "AUDITORIA", "APROVADO"]

    def test_arquivo_ausente_nao_derruba_robo(self, tmp_path: Path) -> None:
        assert ler_arquivo_lote(tmp_path / "inexistente.csv") is None
