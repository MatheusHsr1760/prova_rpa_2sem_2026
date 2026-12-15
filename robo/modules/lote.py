from __future__ import annotations

import csv
import logging
import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl

from config.settings import Settings

PESOS_CNPJ_1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
PESOS_CNPJ_2 = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
COLUNAS_SAIDA = ("lote", "id_pagamento", "cnpj", "valor", "vencimento", "status")


def somente_digitos(texto: str | None) -> str:
    """Retorna apenas os caracteres numericos de uma string."""
    return re.sub(r"\D", "", texto or "")


def normalizar_chave_texto(texto: str | None) -> str:
    """Remove acentos e normaliza para minusculas sem espacos nas pontas."""
    sem_acentos = "".join(
        ch for ch in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(ch)
    )
    return sem_acentos.strip().lower()


def _celula_segura(row: tuple[Any, ...], indice: int) -> Any:
    """Retorna o valor da celula no indice informado ou None se a linha for curta."""
    return row[indice] if 0 <= indice < len(row) else None


def limpar_campos(registro: dict[str | None, str | None]) -> dict[str, str]:
    """Remove espacos nas pontas de chaves e valores de um registro CSV."""
    limpo: dict[str, str] = {}
    for chave, valor in registro.items():
        if chave is None:
            continue
        limpo[chave.strip()] = (valor or "").strip()
    return limpo


def normalizar_valor(valor_bruto: str | None) -> float | None:
    """Normaliza valores monetarios nos formatos BR/EN (ex.: 'R$ 1.250,00', '830.40', '450,9')."""
    if valor_bruto is None:
        return None
    texto = valor_bruto.strip()
    if not texto:
        return None
    texto = re.sub(r"(?i)r\$", "", texto).replace(" ", "")
    if not texto:
        return None

    if "," in texto:
        # Formato brasileiro: ponto e milhar, virgula e decimal
        texto = texto.replace(".", "").replace(",", ".")

    try:
        numero = float(texto)
    except ValueError:
        return None

    if math.isnan(numero) or math.isinf(numero):
        return None
    return round(numero, 2)


def _calcular_digito_cnpj(base: str, pesos: tuple[int, ...]) -> str:
    soma = sum(int(digito) * peso for digito, peso in zip(base, pesos))
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def validar_cnpj(cnpj_bruto: str | None) -> bool:
    """Valida CNPJ com 14 digitos e os dois digitos verificadores oficiais."""
    digitos = somente_digitos(cnpj_bruto)
    if len(digitos) != 14:
        return False
    if len(set(digitos)) == 1:
        return False
    d1 = _calcular_digito_cnpj(digitos[:12], PESOS_CNPJ_1)
    d2 = _calcular_digito_cnpj(digitos[:12] + d1, PESOS_CNPJ_2)
    return digitos[12:] == f"{d1}{d2}"


def formatar_cnpj(cnpj_bruto: str) -> str:
    """Aplica a mascara oficial 00.000.000/0000-00 a um CNPJ de 14 digitos."""
    digitos = somente_digitos(cnpj_bruto)
    if len(digitos) != 14:
        return (cnpj_bruto or "").strip()
    return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"


def normalizar_data(data_bruta: str | None) -> str | None:
    """Aceita dd/mm/aaaa ou aaaa-mm-dd e devolve sempre dd/mm/aaaa."""
    texto = (data_bruta or "").strip()
    if not texto:
        return None
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(texto, formato)
            return dt.strftime("%d/%m/%Y")
        except ValueError:
            continue
    return None


def processar_registros_lote(
    nome_lote: str,
    linhas: list[dict[str | None, str | None]],
    categorias_fornecedores: dict[str, str],
    limite_alcada: float,
    limite_marketing: float,
    logger: logging.Logger | None = None,
) -> list[dict[str, str]]:
    """Aplica as 5 regras de negocio do lote linha a linha na ordem exata."""
    resultados: list[dict[str, str]] = []
    indice_interrupcao: int | None = None

    for idx, linha_bruta in enumerate(linhas):
        linha = limpar_campos(linha_bruta)
        id_pagamento = linha.get("id_pagamento", "")
        cnpj_limpo = linha.get("cnpj_fornecedor", "")
        valor = normalizar_valor(linha.get("valor", ""))
        vencimento = normalizar_data(linha.get("vencimento", "")) or linha.get("vencimento", "")

        # Regra 1: Valor invalido ou <= 0 -> ERRO_CRITICO e interrompe o lote com break
        if valor is None or valor <= 0:
            resultados.append(
                {
                    "lote": nome_lote,
                    "id_pagamento": id_pagamento,
                    "cnpj": "",
                    "valor": "",
                    "vencimento": "",
                    "status": "ERRO_CRITICO",
                }
            )
            if logger:
                logger.error(
                    "Lote %s | %s | status=ERRO_CRITICO (valor invalido ou <= 0: %r). Interrompendo lote.",
                    nome_lote,
                    id_pagamento,
                    linha.get("valor", ""),
                )
            indice_interrupcao = idx
            break

        valor_formatado = f"{valor:.2f}"

        # Regra 2: CNPJ invalido -> REJEITADO_CADASTRO e continue
        if not validar_cnpj(cnpj_limpo):
            resultados.append(
                {
                    "lote": nome_lote,
                    "id_pagamento": id_pagamento,
                    "cnpj": cnpj_limpo,
                    "valor": valor_formatado,
                    "vencimento": vencimento,
                    "status": "REJEITADO_CADASTRO",
                }
            )
            if logger:
                logger.info("Lote %s | %s processado -> REJEITADO_CADASTRO", nome_lote, id_pagamento)
                logger.warning("Lote %s | %s | REJEITADO_CADASTRO (CNPJ invalido)", nome_lote, id_pagamento)
            continue

        cnpj_mascarado = formatar_cnpj(cnpj_limpo)
        cnpj_digitos = somente_digitos(cnpj_limpo)

        # Regra 3: Valor > LIMITE_ALCADA -> AUDITORIA e continue
        if valor > limite_alcada:
            resultados.append(
                {
                    "lote": nome_lote,
                    "id_pagamento": id_pagamento,
                    "cnpj": cnpj_mascarado,
                    "valor": valor_formatado,
                    "vencimento": vencimento,
                    "status": "AUDITORIA",
                }
            )
            if logger:
                logger.info("Lote %s | %s processado -> AUDITORIA", nome_lote, id_pagamento)
                logger.warning(
                    "Lote %s | %s | AUDITORIA (valor %s > limite_alcada %.2f)",
                    nome_lote,
                    id_pagamento,
                    valor_formatado,
                    limite_alcada,
                )
            continue

        # Regra 4: Categoria Marketing e valor > LIMITE_MARKETING -> AUDITORIA e continue
        categoria = normalizar_chave_texto(categorias_fornecedores.get(cnpj_digitos, ""))
        if categoria == "marketing" and valor > limite_marketing:
            resultados.append(
                {
                    "lote": nome_lote,
                    "id_pagamento": id_pagamento,
                    "cnpj": cnpj_mascarado,
                    "valor": valor_formatado,
                    "vencimento": vencimento,
                    "status": "AUDITORIA",
                }
            )
            if logger:
                logger.info("Lote %s | %s processado -> AUDITORIA", nome_lote, id_pagamento)
                logger.warning(
                    "Lote %s | %s | AUDITORIA (Marketing com valor %s > limite_marketing %.2f)",
                    nome_lote,
                    id_pagamento,
                    valor_formatado,
                    limite_marketing,
                )
            continue

        # Regra 5: Demais casos -> APROVADO
        resultados.append(
            {
                "lote": nome_lote,
                "id_pagamento": id_pagamento,
                "cnpj": cnpj_mascarado,
                "valor": valor_formatado,
                "vencimento": vencimento,
                "status": "APROVADO",
            }
        )
        if logger:
            logger.info("Lote %s | %s processado -> APROVADO (valor=%s)", nome_lote, id_pagamento, valor_formatado)

    # Linhas apos break recebem NAO_PROCESSADO
    if indice_interrupcao is not None:
        for linha_restante in linhas[indice_interrupcao + 1 :]:
            limpa = limpar_campos(linha_restante)
            id_restante = limpa.get("id_pagamento", "")
            resultados.append(
                {
                    "lote": nome_lote,
                    "id_pagamento": id_restante,
                    "cnpj": "",
                    "valor": "",
                    "vencimento": "",
                    "status": "NAO_PROCESSADO",
                }
            )
            if logger:
                logger.info("Lote %s | %s marcado como NAO_PROCESSADO", nome_lote, id_restante)

    return resultados


def carregar_categorias_fornecedores(
    fornecedores_path: Path,
    logger: logging.Logger | None = None,
) -> dict[str, str]:
    """Carrega mapa {documento_sem_mascara: categoria} de dados/fornecedores.xlsx."""
    categorias: dict[str, str] = {}
    wb = None
    try:
        wb = openpyxl.load_workbook(fornecedores_path, data_only=True, read_only=True)
        ws = wb.active
        linhas = ws.iter_rows(values_only=True)
        cabecalho = next(linhas, None)
        if not cabecalho:
            return categorias
        indices = {str(col).strip().lower(): i for i, col in enumerate(cabecalho) if col is not None}
        idx_doc = indices.get("documento", 0)
        idx_cat = indices.get("categoria", 2)
        for row in linhas:
            if not row:
                continue
            val_doc = _celula_segura(row, idx_doc)
            if val_doc is None:
                continue
            doc = somente_digitos(str(val_doc))
            val_cat = _celula_segura(row, idx_cat)
            cat = str(val_cat).strip() if val_cat is not None else ""
            if doc:
                categorias[doc] = cat
    except (OSError, Exception) as exc:
        if logger:
            logger.error("Erro ao ler cadastro de fornecedores %s: %s", fornecedores_path, exc)
    finally:
        if wb is not None:
            wb.close()
        if logger:
            logger.info("Fim da tentativa de leitura de fornecedores (%s registros).", len(categorias))
    return categorias


def ler_arquivo_lote(caminho: Path, logger: logging.Logger | None = None) -> list[dict[str | None, str | None]] | None:
    """Le um arquivo CSV de lote (separador ';') com resiliencia try/except/finally."""
    try:
        with caminho.open("r", encoding="utf-8-sig", newline="") as fh:
            leitor = csv.DictReader(fh, delimiter=";")
            return list(leitor)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        if logger:
            logger.error("Falha ao ler arquivo de lote %s: %s", caminho, exc)
        return None
    finally:
        if logger:
            logger.info("Fim da tentativa de leitura do lote %s.", caminho.name)


def executar_lote(settings: Settings, logger: logging.Logger) -> bool:
    """Processa todos os arquivos de lote em dados/lotes/ e gera robo/saida/lote_resultado.csv."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    categorias = carregar_categorias_fornecedores(settings.fornecedores_path, logger=logger)

    if not settings.lotes_dir.exists():
        logger.error("Diretorio de lotes nao encontrado: %s", settings.lotes_dir)
        return False

    arquivos = sorted(settings.lotes_dir.glob("*.csv"))
    if not arquivos:
        logger.warning("Nenhum arquivo .csv encontrado em %s", settings.lotes_dir)
        return False

    todos_resultados: list[dict[str, str]] = []
    for arquivo in arquivos:
        linhas = ler_arquivo_lote(arquivo, logger=logger)
        if linhas is None:
            continue
        resultados_lote = processar_registros_lote(
            nome_lote=arquivo.stem,
            linhas=linhas,
            categorias_fornecedores=categorias,
            limite_alcada=settings.limite_alcada,
            limite_marketing=settings.limite_marketing,
            logger=logger,
        )
        todos_resultados.extend(resultados_lote)

    saida_csv = settings.saida_dir / "lote_resultado.csv"
    with saida_csv.open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=COLUNAS_SAIDA, lineterminator="\n")
        escritor.writeheader()
        escritor.writerows(todos_resultados)

    logger.info("Arquivo %s gerado com %d registros.", saida_csv, len(todos_resultados))
    return True
