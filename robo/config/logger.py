from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def mascarar_email(email: str) -> str:
    """Mascara um endereco de e-mail para conformidade com a LGPD em logs."""
    texto = (email or "").strip()
    if "@" not in texto:
        return "***"
    usuario, dominio = texto.split("@", 1)
    prefixo = usuario[:2] if len(usuario) > 2 else usuario[:1]
    partes_dominio = dominio.split(".")
    if len(partes_dominio) >= 2:
        host_mascarado = partes_dominio[0][:1] + "***"
        sufixo = ".".join(partes_dominio[1:])
        dominio_mascarado = f"{host_mascarado}.{sufixo}"
    else:
        dominio_mascarado = "***"
    return f"{prefixo}***@{dominio_mascarado}"


def configurar_logger(logs_dir: Path, nome: str = "robo_contafacil") -> logging.Logger:
    """Configura logger centralizado com RotatingFileHandler (1 MB, 3 backups) e console."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(nome)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        return logger

    formato = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(threadName)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    arquivo_handler = RotatingFileHandler(
        filename=logs_dir / "robo.log",
        maxBytes=1_048_576,
        backupCount=3,
        encoding="utf-8",
    )
    arquivo_handler.setLevel(logging.INFO)
    arquivo_handler.setFormatter(formato)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formato)

    logger.addHandler(arquivo_handler)
    logger.addHandler(console_handler)
    return logger
