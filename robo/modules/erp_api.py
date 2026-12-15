from __future__ import annotations

import csv
import logging
import queue
import threading
from pathlib import Path
from typing import Any

import openpyxl
import requests
from tenacity import RetryError, Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from config.settings import Settings
from modules.estado import GerenciadorEstado

COLUNAS_LANCAMENTOS = ("numero", "status", "id_erp", "tentativas")


class ErroTemporarioERP(Exception):
    """Excecao levantada apenas em HTTP 503 para disparar retry com backoff."""


def _ler_faturas_relatorio(caminho_xlsx: Path) -> list[dict[str, Any]]:
    wb = openpyxl.load_workbook(caminho_xlsx, data_only=True, read_only=True)
    try:
        ws = wb["faturas"]
        linhas = ws.iter_rows(values_only=True)
        cabecalho = next(linhas, None)
        if not cabecalho:
            return []
        idx = {str(col).strip(): i for i, col in enumerate(cabecalho) if col is not None}
        registros: list[dict[str, Any]] = []
        for row in linhas:
            if not row or row[idx["numero"]] is None:
                continue
            registros.append(
                {
                    "numero": str(row[idx["numero"]]).strip(),
                    "documento": str(row[idx["documento"]]).strip(),
                    "vencimento": str(row[idx["vencimento"]]).strip(),
                    "valor_brl": round(float(row[idx["valor_brl"]]), 2),
                }
            )
        return registros
    finally:
        wb.close()


def _enviar_fatura_com_retry(
    session: requests.Session,
    payload: dict[str, Any],
    settings: Settings,
    estado: GerenciadorEstado,
    logger: logging.Logger,
) -> dict[str, Any]:
    numero = payload["numero"]
    headers = {
        "Authorization": f"Bearer {settings.erp_token}",
        "Content-Type": "application/json",
        "User-Agent": settings.user_agent,
    }
    tentativas_executadas = 0

    def _tentativa() -> dict[str, Any]:
        nonlocal tentativas_executadas
        tentativas_executadas += 1
        resp = session.post(
            settings.erp_api_url,
            json=payload,
            headers=headers,
            timeout=settings.timeout_segundos,
        )

        if resp.status_code == 201:
            dados = resp.json()
            id_erp = str(dados.get("id_erp", "")).strip()
            estado.registrar_erp(numero=numero, id_erp=id_erp, status="LANCADO")
            logger.info(
                "Fatura %s lancada no ERP com sucesso (id_erp=%s, tentativas=%d).",
                numero,
                id_erp,
                tentativas_executadas,
            )
            return {
                "numero": numero,
                "status": "LANCADO",
                "id_erp": id_erp,
                "tentativas": tentativas_executadas,
            }

        if resp.status_code == 409:
            dados = resp.json() if resp.content else {}
            id_erp = str(dados.get("id_erp", "")).strip()
            estado.registrar_erp(numero=numero, id_erp=id_erp, status="JA_LANCADO")
            logger.info(
                "Fatura %s ja existia no ERP (HTTP 409, tentativas=%d).",
                numero,
                tentativas_executadas,
            )
            return {
                "numero": numero,
                "status": "JA_LANCADO",
                "id_erp": id_erp,
                "tentativas": tentativas_executadas,
            }

        if resp.status_code == 503:
            logger.warning(
                "ERP indisponivel (HTTP 503) para %s na tentativa %d/%d; agendando backoff.",
                numero,
                tentativas_executadas,
                settings.max_retries,
            )
            raise ErroTemporarioERP(f"HTTP 503 ao lancar {numero}")

        # 400, 401 ou outros erros definitivos: NAO repetir
        logger.error(
            "Erro definitivo (HTTP %d) ao lancar %s (sem retry): %s",
            resp.status_code,
            numero,
            resp.text[:200],
        )
        return {
            "numero": numero,
            "status": "FALHA",
            "id_erp": "",
            "tentativas": tentativas_executadas,
        }

    retrier = Retrying(
        stop=stop_after_attempt(settings.max_retries),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        retry=retry_if_exception_type((ErroTemporarioERP, requests.RequestException)),
        reraise=False,
    )

    try:
        return retrier(_tentativa)
    except RetryError as exc:
        logger.error(
            "Fatura %s falhou apos %d tentativas: %s",
            numero,
            tentativas_executadas,
            exc.last_attempt.exception(),
        )
        return {
            "numero": numero,
            "status": "FALHA",
            "id_erp": "",
            "tentativas": tentativas_executadas,
        }
    except Exception as exc:
        logger.error("Erro inesperado ao lancar %s: %s", numero, exc)
        return {
            "numero": numero,
            "status": "FALHA",
            "id_erp": "",
            "tentativas": tentativas_executadas,
        }


def executar_erp(
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
) -> bool:
    """Consome aba 'faturas' do Excel e envia ao ERP usando queue.Queue + threads + retry."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    relatorio_xlsx = settings.saida_dir / "relatorio_faturas.xlsx"
    if not relatorio_xlsx.exists():
        logger.error("Relatorio %s nao encontrado. Execute a etapa 'faturas' primeiro.", relatorio_xlsx)
        return False

    faturas = _ler_faturas_relatorio(relatorio_xlsx)
    if not faturas:
        logger.warning("Nenhuma fatura encontrada na aba 'faturas' de %s.", relatorio_xlsx)

    fila: queue.Queue[tuple[int, dict[str, Any]] | None] = queue.Queue()
    resultados_por_indice: dict[int, dict[str, Any]] = {}
    resultados_lock = threading.Lock()

    # Produtor: verifica idempotencia no estado.json e evita corrida entre numeros duplicados
    enfileiradas = 0
    numeros_enfileirados: set[str] = set()
    duplicadas_execucao: list[tuple[int, str]] = []

    for idx, fatura in enumerate(faturas):
        numero = fatura["numero"]
        previo = estado.obter_erp(numero)
        if previo is not None:
            logger.info(
                "Fatura %s ja consta em estado.json (id_erp=%s); pulando POST.",
                numero,
                previo.get("id_erp", ""),
            )
            resultados_por_indice[idx] = {
                "numero": numero,
                "status": "JA_LANCADO",
                "id_erp": previo.get("id_erp", ""),
                "tentativas": 0,
            }
        elif numero in numeros_enfileirados:
            logger.warning(
                "Fatura %s duplicada na mesma execucao; aguardando conclusao da primeira ocorrencia sem corrida.",
                numero,
            )
            duplicadas_execucao.append((idx, numero))
        else:
            numeros_enfileirados.add(numero)
            fila.put((idx, fatura))
            enfileiradas += 1

    num_workers = max(2, settings.erp_workers)
    logger.info(
        "Fila ERP iniciada: %d enfileiradas, %d ja lancadas em estado, %d duplicadas no lote, %d workers.",
        enfileiradas,
        len(faturas) - enfileiradas - len(duplicadas_execucao),
        len(duplicadas_execucao),
        num_workers,
    )

    def _worker() -> None:
        with requests.Session() as session:
            while True:
                item = fila.get()
                try:
                    if item is None:
                        return
                    idx_item, payload = item
                    resultado = _enviar_fatura_com_retry(
                        session=session,
                        payload=payload,
                        settings=settings,
                        estado=estado,
                        logger=logger,
                    )
                    with resultados_lock:
                        resultados_por_indice[idx_item] = resultado
                finally:
                    fila.task_done()

    threads: list[threading.Thread] = []
    for i in range(1, num_workers + 1):
        t = threading.Thread(target=_worker, name=f"Worker-{i}", daemon=False)
        t.start()
        threads.append(t)

    # Envia uma sentinela None por worker para encerramento limpo
    for _ in range(num_workers):
        fila.put(None)

    fila.join()
    for t in threads:
        t.join()

    # Resolve ocorrencias duplicadas apos a primeira chamada ter sido persistida no estado
    for idx_dup, numero_dup in duplicadas_execucao:
        salvo = estado.obter_erp(numero_dup)
        if salvo is not None:
            resultados_por_indice[idx_dup] = {
                "numero": numero_dup,
                "status": "JA_LANCADO",
                "id_erp": salvo.get("id_erp", ""),
                "tentativas": 0,
            }
        else:
            resultados_por_indice[idx_dup] = {
                "numero": numero_dup,
                "status": "FALHA",
                "id_erp": "",
                "tentativas": 0,
            }

    resultados_ordenados = [resultados_por_indice[i] for i in sorted(resultados_por_indice)]
    saida_csv = settings.saida_dir / "lancamentos_erp.csv"
    with saida_csv.open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=COLUNAS_LANCAMENTOS, lineterminator="\n")
        escritor.writeheader()
        escritor.writerows(resultados_ordenados)

    falhas = sum(1 for r in resultados_ordenados if r["status"] == "FALHA")
    logger.info(
        "Arquivo %s gerado (%d registros, %d falhas).",
        saida_csv,
        len(resultados_ordenados),
        falhas,
    )
    return falhas == 0
