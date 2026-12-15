from __future__ import annotations

import csv
import logging
import time
from pathlib import Path

import pyautogui
import pygetwindow as gw
import pyperclip

from config.settings import Settings


def _carregar_pagamentos_aprovados(lote_csv: Path) -> list[dict[str, str]]:
    aprovados: list[dict[str, str]] = []
    with lote_csv.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if str(row.get("status", "")).strip() == "APROVADO":
                aprovados.append(
                    {
                        "id_pagamento": str(row.get("id_pagamento", "")).strip(),
                        "cnpj": str(row.get("cnpj", "")).strip(),
                        "valor": f"{float(row['valor']):.2f}".replace(".", ","),
                        "vencimento": str(row.get("vencimento", "")).strip(),
                    }
                )
    return aprovados


def _colar_campo(texto: str) -> None:
    """Preenche um campo via area de transferencia + Ctrl+V para suportar qualquer layout de teclado."""
    pyperclip.copy(texto)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.hotkey("ctrl", "v")


def _localizar_e_ativar_janela(titulo: str, logger: logging.Logger):
    janelas = gw.getWindowsWithTitle(titulo)
    if not janelas:
        return None
    janela = janelas[0]
    try:
        if janela.isMinimized:
            janela.restore()
        janela.activate()
        time.sleep(0.5)
    except Exception as exc:
        logger.warning("Aviso ao ativar janela '%s': %s", titulo, exc)
    return janela


def executar_desktop(settings: Settings, logger: logging.Logger) -> bool:
    """Lanca pagamentos APROVADO de lote_resultado.csv no ERP Legado via PyAutoGUI."""
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = settings.pyautogui_pause

    lote_csv = settings.saida_dir / "lote_resultado.csv"
    if not lote_csv.exists():
        logger.error("Arquivo %s nao encontrado. Execute 'lote' antes de 'desktop'.", lote_csv)
        return False

    aprovados = _carregar_pagamentos_aprovados(lote_csv)
    if not aprovados:
        logger.warning("Nenhum pagamento com status APROVADO em %s.", lote_csv)
        return True

    janela = _localizar_e_ativar_janela(settings.erp_desktop_titulo, logger)
    if janela is None:
        logger.error(
            "Janela '%s' nao encontrada. Abra 'python sistema/erp_desktop.py' antes de executar 'desktop'.",
            settings.erp_desktop_titulo,
        )
        return False

    settings.evidencias_dir.mkdir(parents=True, exist_ok=True)

    # Foca o primeiro campo (ID do pagamento) dentro da janela do ERP (480x300)
    alvo_x = int(janela.left + janela.width * 0.55)
    alvo_y = int(janela.top + 92)
    pyautogui.click(alvo_x, alvo_y)
    time.sleep(0.3)

    evidencia_antes = settings.evidencias_dir / "antes_primeiro_lancamento.png"
    pyautogui.screenshot(str(evidencia_antes))
    logger.info("Evidencia inicial salva em %s", evidencia_antes)

    total_lancados = 0
    for item in aprovados:
        # Ordem do TAB documentada em erp_desktop.py:
        # ID do pagamento -> CNPJ -> Valor -> Vencimento -> ENTER (salva e volta o foco para ID)
        _colar_campo(item["id_pagamento"])
        pyautogui.press("tab")
        _colar_campo(item["cnpj"])
        pyautogui.press("tab")
        _colar_campo(item["valor"])
        pyautogui.press("tab")
        _colar_campo(item["vencimento"])
        pyautogui.press("enter")
        time.sleep(0.35)

        total_lancados += 1
        logger.info(
            "ERP Desktop | %d/%d lancado: %s | valor=%s | vencimento=%s",
            total_lancados,
            len(aprovados),
            item["id_pagamento"],
            item["valor"],
            item["vencimento"],
        )

    evidencia_depois = settings.evidencias_dir / "depois_ultimo_lancamento.png"
    pyautogui.screenshot(str(evidencia_depois))
    logger.info("Evidencia final salva em %s", evidencia_depois)

    print(f"Total de registros lancados no ERP Desktop: {total_lancados}")
    logger.info("Etapa desktop finalizada com %d registros lancados.", total_lancados)
    return True
