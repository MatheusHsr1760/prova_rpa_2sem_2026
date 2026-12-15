from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Callable

# Garante importacao correta tanto rodando dentro de robo/ quanto a partir da raiz
ROBO_DIR = Path(__file__).resolve().parent
if str(ROBO_DIR) not in sys.path:
    sys.path.insert(0, str(ROBO_DIR))

from config import Settings, carregar_configuracoes, configurar_logger, exibir_configuracoes
from modules.estado import GerenciadorEstado

COMANDOS_VALIDOS = (
    "config",
    "lote",
    "desktop",
    "catalogo",
    "faturas",
    "erp",
    "portal",
    "email",
    "tudo",
)

OPCOES_MENU: list[tuple[str, str, str]] = [
    ("1", "config", "Exibir configuracoes carregadas"),
    ("2", "lote", "Processar lotes de pagamento"),
    ("3", "desktop", "Lancar pagamentos aprovados no ERP desktop"),
    ("4", "catalogo", "Raspar catalogo de precos"),
    ("5", "faturas", "Extrair faturas PDF e gerar relatorio Excel"),
    ("6", "erp", "Lancar faturas na API REST do ERP"),
    ("7", "portal", "Extrair pendencias e aprovar faturas no Portal"),
    ("8", "email", "Enviar e-mail de resumo com anexo"),
    ("9", "tudo", "Executar pipeline completo (lote -> catalogo -> faturas -> erp -> portal -> email)"),
    ("10", "limpar", "Limpar estado salvo (estado.json)"),
    ("0", "sair", "Sair"),
]


def _obter_executor(comando: str) -> Callable[[Settings, logging.Logger, GerenciadorEstado], bool] | None:
    """Importa sob demanda apenas o modulo necessario para o comando solicitado."""
    if comando == "lote":
        from modules.lote import executar_lote

        return lambda cfg, log, _est: executar_lote(cfg, log)
    if comando == "desktop":
        from modules.desktop import executar_desktop

        return lambda cfg, log, _est: executar_desktop(cfg, log)
    if comando == "catalogo":
        from modules.catalogo import executar_catalogo

        return lambda cfg, log, _est: executar_catalogo(cfg, log)
    if comando == "faturas":
        from modules.faturas import executar_faturas

        return lambda cfg, log, _est: executar_faturas(cfg, log)
    if comando == "erp":
        from modules.erp_api import executar_erp

        return lambda cfg, log, est: executar_erp(cfg, log, est)
    if comando == "portal":
        from modules.portal import executar_portal

        return lambda cfg, log, est: executar_portal(cfg, log, est)
    if comando == "email":
        from modules.email_resumo import executar_email

        return lambda cfg, log, _est: executar_email(cfg, log)
    return None


def executar_comando(
    comando: str,
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
    limpar_estado: bool = False,
) -> bool:
    """Despacha um comando da CLI ou do menu interativo."""
    if limpar_estado:
        estado.limpar()

    if comando == "config":
        exibir_configuracoes(settings)
        logger.info("Comando 'config' executado com sucesso.")
        return True

    if comando == "tudo":
        sequencia = ("lote", "catalogo", "faturas", "erp", "portal", "email")
        logger.info("Iniciando pipeline completo ('tudo'): %s", " -> ".join(sequencia))
        sucesso_geral = True
        for etapa in sequencia:
            logger.info("--- Etapa: %s ---", etapa)
            try:
                executor_etapa = _obter_executor(etapa)
                ok = bool(executor_etapa and executor_etapa(settings, logger, estado))
                if not ok:
                    sucesso_geral = False
                    logger.error("Etapa '%s' concluiu com falhas.", etapa)
            except Exception as exc:
                sucesso_geral = False
                logger.exception("Erro inesperado na etapa '%s': %s", etapa, exc)
        logger.info("Pipeline 'tudo' finalizado. Sucesso geral: %s", sucesso_geral)
        return sucesso_geral

    executor = _obter_executor(comando)
    if executor is None:
        logger.error("Comando desconhecido: %s", comando)
        return False

    return executor(settings, logger, estado)


def executar_menu_interativo(
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
) -> int:
    """Menu interativo em laco while True com todas as etapas e opcao 0 - Sair."""
    mapa = {tecla: cmd for tecla, cmd, _ in OPCOES_MENU}
    while True:
        print("\n=== Robo de Contas a Pagar - ContaFacil BPO ===")
        for tecla, _cmd, descricao in OPCOES_MENU:
            print(f"  {tecla:>2} - {descricao}")
        try:
            escolha = input("\nEscolha uma opcao: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nEncerrando menu interativo.")
            return 0

        acao = mapa.get(escolha)
        if acao is None:
            print("Opcao invalida. Tente novamente.")
            continue
        if acao == "sair":
            print("Saindo...")
            return 0
        if acao == "limpar":
            estado.limpar()
            print("Estado salvo limpo com sucesso.")
            continue

        try:
            ok = executar_comando(acao, settings, logger, estado)
            print(f"Comando '{acao}' finalizado ({'SUCESSO' if ok else 'FALHA'}).")
        except Exception as exc:
            logger.exception("Erro nao tratado ao executar '%s' no menu: %s", acao, exc)
            print(f"Falha ao executar '{acao}': {exc}")


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Robo de Contas a Pagar da ContaFacil BPO",
    )
    parser.add_argument(
        "comando",
        nargs="?",
        choices=COMANDOS_VALIDOS,
        help="Etapa a executar (sem argumento abre o menu interativo).",
    )
    parser.add_argument(
        "--limpar-estado",
        action="store_true",
        help="Apaga robo/estado/estado.json antes de executar o comando.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = criar_parser()
    args = parser.parse_args(argv)

    logger: logging.Logger | None = None
    try:
        settings = carregar_configuracoes()
        logger = configurar_logger(settings.logs_dir)
        estado = GerenciadorEstado(settings.estado_path, logger=logger)

        if args.comando is None:
            if args.limpar_estado:
                estado.limpar()
            return executar_menu_interativo(settings, logger, estado)

        ok = executar_comando(
            comando=args.comando,
            settings=settings,
            logger=logger,
            estado=estado,
            limpar_estado=args.limpar_estado,
        )
        return 0 if ok else 1
    except KeyboardInterrupt:
        if logger:
            logger.warning("Execucao interrompida pelo usuario (KeyboardInterrupt).")
        else:
            print("Execucao interrompida pelo usuario.", file=sys.stderr)
        return 130
    except Exception as exc:
        if logger:
            logger.exception("Erro fatal nao tratado: %s", exc)
        else:
            print(f"Erro fatal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
