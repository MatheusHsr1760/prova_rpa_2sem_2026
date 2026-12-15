from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any


class GerenciadorEstado:
    """Persiste progresso de execucao em JSON com trava por thread e escrita atomica."""

    def __init__(self, caminho: Path, logger: logging.Logger | None = None) -> None:
        self.caminho = caminho
        self.logger = logger
        self._lock = threading.Lock()
        self._dados: dict[str, dict[str, Any]] = self._carregar_disco()

    def _estrutura_vazia(self) -> dict[str, dict[str, Any]]:
        return {"erp": {}, "portal": {}}

    def _carregar_disco(self) -> dict[str, dict[str, Any]]:
        if not self.caminho.exists():
            return self._estrutura_vazia()
        try:
            with self.caminho.open("r", encoding="utf-8") as fh:
                bruto = json.load(fh)
            if not isinstance(bruto, dict):
                return self._estrutura_vazia()
            return {
                "erp": dict(bruto.get("erp", {})) if isinstance(bruto.get("erp"), dict) else {},
                "portal": dict(bruto.get("portal", {})) if isinstance(bruto.get("portal"), dict) else {},
            }
        except (OSError, json.JSONDecodeError) as exc:
            if self.logger:
                self.logger.warning("Arquivo de estado invalido ou ilegivel (%s); iniciando limpo.", exc)
            return self._estrutura_vazia()

    def _salvar_atomico(self) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.caminho.with_name(f"{self.caminho.name}.{threading.get_ident()}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                json.dump(self._dados, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.caminho)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def limpar(self) -> None:
        """Apaga o arquivo de estado e reinicia o cache em memoria."""
        with self._lock:
            self._dados = self._estrutura_vazia()
            if self.caminho.exists():
                self.caminho.unlink()
            if self.logger:
                self.logger.info("Estado limpo em %s", self.caminho)

    def obter_erp(self, numero: str) -> dict[str, Any] | None:
        with self._lock:
            registro = self._dados["erp"].get(numero)
            return dict(registro) if registro is not None else None

    def registrar_erp(self, numero: str, id_erp: str, status: str) -> None:
        with self._lock:
            previo = self._dados["erp"].get(numero, {})
            id_final = id_erp or str(previo.get("id_erp", ""))
            self._dados["erp"][numero] = {
                "id_erp": id_final,
                "status": status,
                "atualizado_em": datetime.now().isoformat(timespec="seconds"),
            }
            self._salvar_atomico()

    def obter_portal(self, numero: str) -> dict[str, Any] | None:
        with self._lock:
            registro = self._dados["portal"].get(numero)
            return dict(registro) if registro is not None else None

    def listar_portal(self) -> dict[str, dict[str, Any]]:
        """Retorna copia de todas as aprovacoes ja persistidas no estado do portal."""
        with self._lock:
            return {num: dict(dados) for num, dados in self._dados["portal"].items()}

    def registrar_portal(self, numero: str, centro_custo: str, status: str, protocolo: str) -> None:
        with self._lock:
            self._dados["portal"][numero] = {
                "centro_custo": centro_custo,
                "status": status,
                "protocolo": protocolo,
                "atualizado_em": datetime.now().isoformat(timespec="seconds"),
            }
            self._salvar_atomico()
