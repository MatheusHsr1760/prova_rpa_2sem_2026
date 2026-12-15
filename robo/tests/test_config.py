from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROBO_DIR = Path(__file__).resolve().parents[1]
if str(ROBO_DIR) not in sys.path:
    sys.path.insert(0, str(ROBO_DIR))

from config.logger import mascarar_email
from config.settings import parse_bool, parse_float, parse_int


def test_parse_bool_evita_armadilha_string_false() -> None:
    assert parse_bool("false", True) is False
    assert parse_bool("False", True) is False
    assert parse_bool("0", True) is False
    assert parse_bool("nao", True) is False
    assert parse_bool("true", False) is True
    assert parse_bool("1", False) is True
    assert parse_bool("sim", False) is True
    assert parse_bool(None, False) is False
    with pytest.raises(ValueError):
        parse_bool("talvez", False)


def test_parse_int_e_float() -> None:
    assert parse_int("5", 1) == 5
    assert parse_int("", 3) == 3
    assert parse_float("10000.00", 1.0) == 10000.00
    assert parse_float("10000,50", 1.0) == 10000.50
    assert parse_float("10.000,50", 1.0) == 10000.50
    assert parse_float("10,000.50", 1.0) == 10000.50
    with pytest.raises(ValueError):
        parse_int("abc", 1)
    with pytest.raises(ValueError):
        parse_float("invalido", 1.0)


def test_mascarar_email_lgpd() -> None:
    mascarado = mascarar_email("faturamento@alfatec.com.br")
    assert "faturamento" not in mascarado
    assert "alfatec" not in mascarado
    assert mascarado.startswith("fa***@a***")
    assert mascarar_email("invalido") == "***"
