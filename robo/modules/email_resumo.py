from __future__ import annotations

import csv
import logging
import smtplib
from collections import Counter
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import openpyxl

from config.logger import mascarar_email
from config.settings import Settings


def _contar_csv_por_coluna(caminho: Path, coluna: str) -> tuple[int, Counter[str]]:
    if not caminho.exists():
        return 0, Counter()
    contagem: Counter[str] = Counter()
    total = 0
    with caminho.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            total += 1
            contagem[str(row.get(coluna, "")).strip()] += 1
    return total, contagem


def _contar_linhas_csv(caminho: Path) -> int:
    if not caminho.exists():
        return 0
    with caminho.open("r", encoding="utf-8", newline="") as fh:
        return sum(1 for _ in csv.DictReader(fh))


def _contar_abas_relatorio(caminho_xlsx: Path) -> dict[str, int]:
    resumo = {"faturas": 0, "pendencias": 0, "anomalias": 0, "faturas_com_anomalias": 0}
    if not caminho_xlsx.exists():
        return resumo
    wb = openpyxl.load_workbook(caminho_xlsx, data_only=True, read_only=True)
    try:
        for aba in ("faturas", "pendencias"):
            if aba in wb.sheetnames:
                ws = wb[aba]
                resumo[aba] = sum(1 for row in ws.iter_rows(min_row=2, values_only=True) if any(row))
        if "anomalias" in wb.sheetnames:
            ws = wb["anomalias"]
            arquivos_anomalos: set[str] = set()
            total_anom = 0
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not any(row):
                    continue
                total_anom += 1
                if row[0] is not None:
                    arquivos_anomalos.add(str(row[0]).strip())
            resumo["anomalias"] = total_anom
            resumo["faturas_com_anomalias"] = len(arquivos_anomalos)
    finally:
        wb.close()
    return resumo


def montar_corpo_resumo(saida_dir: Path) -> str:
    """Consolida metricas das etapas anteriores em um resumo textual legivel."""
    total_lote, status_lote = _contar_csv_por_coluna(saida_dir / "lote_resultado.csv", "status")
    total_catalogo = _contar_linhas_csv(saida_dir / "catalogo.csv")
    metricas_xlsx = _contar_abas_relatorio(saida_dir / "relatorio_faturas.xlsx")
    total_erp, status_erp = _contar_csv_por_coluna(saida_dir / "lancamentos_erp.csv", "status")
    total_portal, status_portal = _contar_csv_por_coluna(saida_dir / "portal_aprovacoes.csv", "status")

    linhas = [
        "Resumo da Execucao - Robo de Contas a Pagar (ContaFacil BPO)",
        f"Data/Hora: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        "",
        f"1. Lotes de Pagamento (total: {total_lote}):",
        f"   - APROVADO: {status_lote.get('APROVADO', 0)}",
        f"   - AUDITORIA: {status_lote.get('AUDITORIA', 0)}",
        f"   - REJEITADO_CADASTRO: {status_lote.get('REJEITADO_CADASTRO', 0)}",
        f"   - ERRO_CRITICO: {status_lote.get('ERRO_CRITICO', 0)}",
        f"   - NAO_PROCESSADO: {status_lote.get('NAO_PROCESSADO', 0)}",
        "",
        f"2. Catalogo de Precos:",
        f"   - Produtos coletados: {total_catalogo}",
        "",
        "3. Faturas em PDF e Relatorio Excel:",
        f"   - Faturas validas extraidas: {metricas_xlsx['faturas']}",
        f"   - Faturas pendentes: {metricas_xlsx['pendencias']}",
        f"   - Faturas distintas com anomalias: {metricas_xlsx['faturas_com_anomalias']}",
        f"   - Total de registros de anomalias: {metricas_xlsx['anomalias']}",
        "",
        f"4. Lancamentos na API do ERP (total: {total_erp}):",
        f"   - LANCADO: {status_erp.get('LANCADO', 0)}",
        f"   - JA_LANCADO: {status_erp.get('JA_LANCADO', 0)}",
        f"   - FALHA: {status_erp.get('FALHA', 0)}",
        "",
        f"5. Aprovacoes no Portal de Fornecedores (total: {total_portal}):",
        f"   - APROVADA: {status_portal.get('APROVADA', 0)}",
        f"   - AGUARDANDO_HUMANO: {status_portal.get('AGUARDANDO_HUMANO', 0)}",
        "",
        "Segue em anexo o relatorio completo relatorio_faturas.xlsx.",
    ]
    return "\n".join(linhas)


def executar_email(settings: Settings, logger: logging.Logger) -> bool:
    """Monta o e-mail de resumo com anexo relatorio_faturas.xlsx e envia via SMTP."""
    relatorio_xlsx = settings.saida_dir / "relatorio_faturas.xlsx"
    if not relatorio_xlsx.exists():
        logger.error("Anexo obrigatorio nao encontrado: %s", relatorio_xlsx)
        return False

    msg = EmailMessage()
    msg["From"] = settings.email_remetente
    msg["To"] = settings.email_destinatario
    msg["Subject"] = f"[RPA ContaFacil] Resumo da execucao - {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    msg.set_content(montar_corpo_resumo(settings.saida_dir))

    with relatorio_xlsx.open("rb") as fh:
        conteudo = fh.read()
    msg.add_attachment(
        conteudo,
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=relatorio_xlsx.name,
    )

    try:
        with smtplib.SMTP(
            host=settings.smtp_host,
            port=settings.smtp_port,
            timeout=settings.timeout_segundos,
        ) as smtp:
            smtp.ehlo()
            if settings.smtp_use_tls:
                smtp.starttls()
                smtp.ehlo()
            if settings.smtp_usuario and settings.smtp_senha:
                smtp.login(settings.smtp_usuario, settings.smtp_senha)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Erro ao enviar e-mail via SMTP (%s:%d): %s", settings.smtp_host, settings.smtp_port, exc)
        return False

    logger.info(
        "E-mail de resumo enviado de %s para %s via %s:%d (TLS=%s) com anexo %s.",
        mascarar_email(settings.email_remetente),
        mascarar_email(settings.email_destinatario),
        settings.smtp_host,
        settings.smtp_port,
        settings.smtp_use_tls,
        relatorio_xlsx.name,
    )
    return True
