from __future__ import annotations

import sys
from pathlib import Path

ROBO_DIR = Path(__file__).resolve().parents[1]
if str(ROBO_DIR) not in sys.path:
    sys.path.insert(0, str(ROBO_DIR))

from modules.estado import GerenciadorEstado
from modules.portal import obter_centro_custo


def test_obter_centro_custo_normaliza_acentos_e_caixa() -> None:
    assert obter_centro_custo("Tecnologia") == "CC-100"
    assert obter_centro_custo("Logística") == "CC-300"
    assert obter_centro_custo("LOGISTICA") == "CC-300"
    assert obter_centro_custo("Escritório") == "CC-400"
    assert obter_centro_custo("  marketing ") == "CC-500"
    assert obter_centro_custo("Desconhecida") is None


def test_estado_preserva_id_erp_e_lista_portal(tmp_path: Path) -> None:
    estado = GerenciadorEstado(tmp_path / "estado.json")
    estado.registrar_erp("NF-2026-0101", "ERP-ABC123", "LANCADO")
    # Uma resposta 409 sem id_erp nao deve apagar o id_erp ja salvo
    estado.registrar_erp("NF-2026-0101", "", "JA_LANCADO")
    salvo = estado.obter_erp("NF-2026-0101")
    assert salvo is not None
    assert salvo["id_erp"] == "ERP-ABC123"

    estado.registrar_portal("FT-5001", "CC-100", "APROVADA", "PRT-11111111")
    todos = estado.listar_portal()
    assert "FT-5001" in todos
    assert todos["FT-5001"]["protocolo"] == "PRT-11111111"
