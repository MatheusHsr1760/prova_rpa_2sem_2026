from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import openpyxl
from pypdf import PdfReader

from config.logger import mascarar_email
from config.settings import Settings
from modules.lote import formatar_cnpj, normalizar_data, somente_digitos

REGEX_NUMERO = re.compile(r"\b(NF-\d{4}-\d{4})\b", re.IGNORECASE)
REGEX_DOCUMENTO_ROTULADO = re.compile(
    r"(?:CNPJ|Supplier\s+ID|Tax\s+ID|NIF)\s*[:.]?\s*([0-9./-]{9,18})",
    re.IGNORECASE,
)
REGEX_CNPJ_MASCARADO = re.compile(r"\b(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\b")
REGEX_EMISSAO = re.compile(
    r"(?:Emiss[aã]o|Issue\s+date|(?<!Due\s)Date)\s*[:.]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
REGEX_VENCIMENTO = re.compile(
    r"(?:Vencimento|Due\s+date|Due)\s*[:.]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
REGEX_VALOR_TOTAL = re.compile(
    r"(?:^|\b)(?:VALOR\s+TOTAL|Total)\s*[:.]?\s*(?:(?:R\$|USD|EUR|BRL)\s*)?([0-9][0-9.,]*)",
    re.IGNORECASE | re.MULTILINE,
)
REGEX_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

CAMPOS_OBRIGATORIOS = (
    "numero",
    "documento",
    "emissao",
    "vencimento",
    "valor_original",
    "email_contato",
)


def parse_valor_fatura(valor_bruto: str | None) -> float | None:
    """Converte valores monetarios BR (1.500,00) ou EN (1,200.00 / 850.50) para float."""
    if not valor_bruto:
        return None
    texto = valor_bruto.strip().replace(" ", "")
    if not texto:
        return None

    if "," in texto and "." in texto:
        if texto.rfind(",") > texto.rfind("."):
            # Padrao BR: 1.500,00
            texto = texto.replace(".", "").replace(",", ".")
        else:
            # Padrao EN: 1,200.00
            texto = texto.replace(",", "")
    elif "," in texto:
        texto = texto.replace(",", ".")

    try:
        return round(float(texto), 2)
    except ValueError:
        return None


def normalizar_documento_fatura(doc_bruto: str | None) -> str | None:
    """Normaliza CNPJ (14 digitos com mascara) ou NIF estrangeiro (9 digitos)."""
    digitos = somente_digitos(doc_bruto)
    if len(digitos) == 14:
        return formatar_cnpj(digitos)
    if len(digitos) == 9:
        return digitos
    return None


def extrair_campos_texto_fatura(texto: str) -> dict[str, Any]:
    """Aplica expressoes regulares para extrair os campos obrigatorios dos 3 leiautes."""
    m_num = REGEX_NUMERO.search(texto)
    numero = m_num.group(1).upper() if m_num else None

    m_doc = REGEX_DOCUMENTO_ROTULADO.search(texto) or REGEX_CNPJ_MASCARADO.search(texto)
    documento = normalizar_documento_fatura(m_doc.group(1)) if m_doc else None

    m_emissao = REGEX_EMISSAO.search(texto)
    emissao = normalizar_data(m_emissao.group(1)) if m_emissao else None

    m_venc = REGEX_VENCIMENTO.search(texto)
    vencimento = normalizar_data(m_venc.group(1)) if m_venc else None

    m_valor = REGEX_VALOR_TOTAL.search(texto)
    valor_original = parse_valor_fatura(m_valor.group(1)) if m_valor else None

    m_email = REGEX_EMAIL.search(texto)
    email_contato = m_email.group(0).strip() if m_email else None

    return {
        "numero": numero,
        "documento": documento,
        "emissao": emissao,
        "vencimento": vencimento,
        "valor_original": valor_original,
        "email_contato": email_contato,
    }


def detectar_anomalias(faturas: list[dict[str, Any]], limite_alcada: float) -> list[dict[str, str]]:
    """Identifica NUMERO_DUPLICADO, VENCIMENTO_ANTES_EMISSAO e VALOR_ACIMA_ALCADA."""
    anomalias: list[dict[str, str]] = []
    contagem_numeros = Counter(f["numero"] for f in faturas)

    for fatura in faturas:
        arquivo = fatura["arquivo"]
        numero = fatura["numero"]

        if contagem_numeros[numero] > 1:
            anomalias.append(
                {
                    "arquivo": arquivo,
                    "tipo": "NUMERO_DUPLICADO",
                    "detalhe": f"Numero {numero} encontrado em {contagem_numeros[numero]} arquivos.",
                }
            )

        dt_emissao = datetime.strptime(fatura["emissao"], "%d/%m/%Y").date()
        dt_vencimento = datetime.strptime(fatura["vencimento"], "%d/%m/%Y").date()
        if dt_vencimento < dt_emissao:
            anomalias.append(
                {
                    "arquivo": arquivo,
                    "tipo": "VENCIMENTO_ANTES_EMISSAO",
                    "detalhe": f"Vencimento ({fatura['vencimento']}) anterior a emissao ({fatura['emissao']}).",
                }
            )

        valor_brl = float(fatura["valor_brl"])
        if valor_brl > limite_alcada:
            anomalias.append(
                {
                    "arquivo": arquivo,
                    "tipo": "VALOR_ACIMA_ALCADA",
                    "detalhe": f"Valor BRL {valor_brl:.2f} acima da alcada ({limite_alcada:.2f}).",
                }
            )

    anomalias.sort(key=lambda item: (item["arquivo"], item["tipo"]))
    return anomalias


def _celula_segura(row: tuple[Any, ...], indice: int) -> Any:
    return row[indice] if 0 <= indice < len(row) else None


def carregar_fornecedores(fornecedores_path: Path, logger: logging.Logger) -> dict[str, dict[str, str]]:
    """Carrega fornecedores.xlsx indexado pelo documento sem mascara (CNPJ ou NIF)."""
    fornecedores: dict[str, dict[str, str]] = {}
    wb = None
    try:
        wb = openpyxl.load_workbook(fornecedores_path, data_only=True, read_only=True)
        ws = wb.active
        linhas = ws.iter_rows(values_only=True)
        cabecalho = next(linhas, None)
        if not cabecalho:
            return fornecedores
        idx = {str(col).strip().lower(): i for i, col in enumerate(cabecalho) if col is not None}
        idx_doc = idx.get("documento", 0)
        idx_razao = idx.get("razao_social", 1)
        idx_cat = idx.get("categoria", 2)
        idx_email = idx.get("email", 3)
        idx_moeda = idx.get("moeda", 4)
        for row in linhas:
            if not row:
                continue
            val_doc = _celula_segura(row, idx_doc)
            if val_doc is None:
                continue
            chave = somente_digitos(str(val_doc))
            if not chave:
                continue
            fornecedores[chave] = {
                "razao_social": str(_celula_segura(row, idx_razao) or "").strip(),
                "categoria": str(_celula_segura(row, idx_cat) or "").strip(),
                "email": str(_celula_segura(row, idx_email) or "").strip(),
                "moeda": str(_celula_segura(row, idx_moeda) or "BRL").strip().upper(),
            }
    except (OSError, Exception) as exc:
        logger.error("Erro ao ler cadastro de fornecedores %s: %s", fornecedores_path, exc)
    finally:
        if wb is not None:
            wb.close()
        logger.info("Fim da tentativa de leitura de fornecedores (%d registros).", len(fornecedores))
    return fornecedores


async def _buscar_cotacao_unitaria(
    client: httpx.AsyncClient,
    cotacao_api_url: str,
    moeda: str,
) -> tuple[str, float]:
    par = f"{moeda}-BRL"
    url = f"{cotacao_api_url.rstrip('/')}/{par}"
    resp = await client.get(url)
    resp.raise_for_status()
    dados = resp.json()
    chave = f"{moeda}BRL"
    if chave not in dados or "bid" not in dados[chave]:
        raise ValueError(f"Resposta inesperada da API de cotacao para {par}: {dados!r}")
    return moeda, float(dados[chave]["bid"])


async def buscar_cotacoes_async(
    cotacao_api_url: str,
    moedas: list[str],
    timeout_segundos: float,
    user_agent: str,
    logger: logging.Logger,
) -> dict[str, float]:
    """Busca cotacoes de moedas estrangeiras em paralelo com asyncio.gather."""
    cotacoes: dict[str, float] = {"BRL": 1.0}
    estrangeiras = sorted({m.upper() for m in moedas if m.upper() != "BRL"})
    if not estrangeiras:
        return cotacoes

    inicio = time.perf_counter()
    async with httpx.AsyncClient(
        timeout=timeout_segundos,
        headers={"User-Agent": user_agent},
    ) as client:
        tarefas = [
            _buscar_cotacao_unitaria(client, cotacao_api_url, moeda)
            for moeda in estrangeiras
        ]
        resultados = await asyncio.gather(*tarefas)
    duracao = time.perf_counter() - inicio

    for moeda, bid in resultados:
        cotacoes[moeda] = bid
    logger.info(
        "Cotacoes paralelas (%s) obtidas em %.2fs: %s",
        ", ".join(estrangeiras),
        duracao,
        {m: cotacoes[m] for m in estrangeiras},
    )
    return cotacoes


def _extrair_texto_pdf(caminho_pdf: Path) -> str:
    reader = PdfReader(str(caminho_pdf))
    partes = [(pagina.extract_text() or "") for pagina in reader.pages]
    texto = "\n".join(partes).strip()
    if not texto:
        raise ValueError("PDF sem texto extraivel")
    return texto


def _salvar_relatorio_excel(
    destino: Path,
    faturas: list[dict[str, Any]],
    pendencias: list[dict[str, str]],
    resumo_fornecedor: list[dict[str, Any]],
    anomalias: list[dict[str, str]],
) -> None:
    wb = openpyxl.Workbook()

    # Aba 1: faturas
    ws_fat = wb.active
    ws_fat.title = "faturas"
    colunas_fat = [
        "arquivo",
        "numero",
        "documento",
        "razao_social",
        "categoria",
        "emissao",
        "vencimento",
        "moeda",
        "valor_original",
        "cotacao",
        "valor_brl",
        "email_contato",
    ]
    ws_fat.append(colunas_fat)
    for item in faturas:
        ws_fat.append([item[col] for col in colunas_fat])

    # Aba 2: pendencias
    ws_pend = wb.create_sheet(title="pendencias")
    ws_pend.append(["arquivo", "motivo"])
    for item in pendencias:
        ws_pend.append([item["arquivo"], item["motivo"]])

    # Aba 3: resumo_fornecedor
    ws_res = wb.create_sheet(title="resumo_fornecedor")
    ws_res.append(["razao_social", "qtd_faturas", "total_brl"])
    for item in resumo_fornecedor:
        ws_res.append([item["razao_social"], item["qtd_faturas"], item["total_brl"]])

    # Aba 4: anomalias
    ws_anom = wb.create_sheet(title="anomalias")
    ws_anom.append(["arquivo", "tipo", "detalhe"])
    for item in anomalias:
        ws_anom.append([item["arquivo"], item["tipo"], item["detalhe"]])

    wb.save(destino)


def executar_faturas(settings: Settings, logger: logging.Logger) -> bool:
    """Le PDFs em dados/faturas/, busca cotacoes em paralelo e gera relatorio_faturas.xlsx."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)

    if not settings.faturas_dir.exists():
        logger.error("Diretorio de faturas nao encontrado: %s", settings.faturas_dir)
        return False

    fornecedores = carregar_fornecedores(settings.fornecedores_path, logger)
    moedas_necessarias = {"USD", "EUR"}
    moedas_necessarias.update(
        info["moeda"] for info in fornecedores.values() if info.get("moeda") and info["moeda"] != "BRL"
    )

    try:
        cotacoes = asyncio.run(
            buscar_cotacoes_async(
                cotacao_api_url=settings.cotacao_api_url,
                moedas=sorted(moedas_necessarias),
                timeout_segundos=settings.timeout_segundos,
                user_agent=settings.user_agent,
                logger=logger,
            )
        )
    except Exception as exc:
        logger.error("Falha ao consultar API de cotacoes: %s", exc)
        return False

    faturas_validas: list[dict[str, Any]] = []
    pendencias: list[dict[str, str]] = []

    pdfs = sorted(settings.faturas_dir.glob("*.pdf"))
    for caminho_pdf in pdfs:
        nome_arquivo = caminho_pdf.name
        try:
            texto = _extrair_texto_pdf(caminho_pdf)
        except Exception as exc:
            logger.warning("PDF ilegivel %s: %s", nome_arquivo, exc)
            pendencias.append({"arquivo": nome_arquivo, "motivo": "ARQUIVO_ILEGIVEL"})
            continue

        campos = extrair_campos_texto_fatura(texto)
        campo_faltando = next((c for c in CAMPOS_OBRIGATORIOS if campos.get(c) is None), None)
        if campo_faltando is not None:
            motivo = f"CAMPO_AUSENTE:{campo_faltando}"
            logger.warning("Fatura %s enviada para pendencias: %s", nome_arquivo, motivo)
            pendencias.append({"arquivo": nome_arquivo, "motivo": motivo})
            continue

        chave_doc = somente_digitos(campos["documento"])
        fornecedor = fornecedores.get(chave_doc)
        if fornecedor is None:
            logger.warning("Fatura %s enviada para pendencias: FORNECEDOR_NAO_CADASTRADO", nome_arquivo)
            pendencias.append({"arquivo": nome_arquivo, "motivo": "FORNECEDOR_NAO_CADASTRADO"})
            continue

        moeda = fornecedor["moeda"]
        cotacao = cotacoes.get(moeda)
        if cotacao is None:
            logger.error("Cotacao ausente para moeda %s na fatura %s", moeda, nome_arquivo)
            pendencias.append({"arquivo": nome_arquivo, "motivo": f"COTACAO_INDISPONIVEL:{moeda}"})
            continue

        valor_original = round(float(campos["valor_original"]), 2)
        valor_brl = round(valor_original * cotacao, 2)

        faturas_validas.append(
            {
                "arquivo": nome_arquivo,
                "numero": campos["numero"],
                "documento": campos["documento"],
                "razao_social": fornecedor["razao_social"],
                "categoria": fornecedor["categoria"],
                "emissao": campos["emissao"],
                "vencimento": campos["vencimento"],
                "moeda": moeda,
                "valor_original": valor_original,
                "cotacao": cotacao,
                "valor_brl": valor_brl,
                "email_contato": campos["email_contato"],
            }
        )
        logger.info(
            "Fatura %s (%s) extraida | %s | %.2f %s -> BRL %.2f | contato=%s",
            nome_arquivo,
            campos["numero"],
            fornecedor["razao_social"],
            valor_original,
            moeda,
            valor_brl,
            mascarar_email(campos["email_contato"]),
        )

    faturas_validas.sort(key=lambda item: (item["numero"], item["arquivo"]))
    pendencias.sort(key=lambda item: item["arquivo"])

    agregado: dict[str, dict[str, Any]] = defaultdict(lambda: {"qtd_faturas": 0, "total_brl": 0.0})
    for fat in faturas_validas:
        grupo = agregado[fat["razao_social"]]
        grupo["qtd_faturas"] += 1
        grupo["total_brl"] = round(grupo["total_brl"] + float(fat["valor_brl"]), 2)

    resumo_fornecedor = [
        {
            "razao_social": razao,
            "qtd_faturas": dados["qtd_faturas"],
            "total_brl": round(dados["total_brl"], 2),
        }
        for razao, dados in agregado.items()
    ]
    resumo_fornecedor.sort(key=lambda item: (-item["total_brl"], item["razao_social"]))

    anomalias = detectar_anomalias(faturas_validas, settings.limite_alcada)
    for anom in anomalias:
        logger.warning("Anomalia em %s | %s: %s", anom["arquivo"], anom["tipo"], anom["detalhe"])

    destino_xlsx = settings.saida_dir / "relatorio_faturas.xlsx"
    _salvar_relatorio_excel(
        destino=destino_xlsx,
        faturas=faturas_validas,
        pendencias=pendencias,
        resumo_fornecedor=resumo_fornecedor,
        anomalias=anomalias,
    )
    logger.info(
        "Relatorio %s gerado (%d faturas, %d pendencias, %d anomalias).",
        destino_xlsx,
        len(faturas_validas),
        len(pendencias),
        len(anomalias),
    )
    return True
