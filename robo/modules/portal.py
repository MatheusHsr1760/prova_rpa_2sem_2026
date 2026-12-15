from __future__ import annotations

import csv
import logging
from typing import Any

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from config.settings import Settings
from modules.estado import GerenciadorEstado
from modules.lote import normalizar_chave_texto, normalizar_valor

COLUNAS_PENDENCIAS = ("numero", "fornecedor", "cnpj", "categoria", "valor", "vencimento")
COLUNAS_APROVACOES = ("numero", "centro_custo", "status", "protocolo")

MAPA_CENTRO_CUSTO: dict[str, str] = {
    "tecnologia": "CC-100",
    "limpeza": "CC-200",
    "logistica": "CC-300",
    "escritorio": "CC-400",
    "marketing": "CC-500",
}


def obter_centro_custo(categoria: str | None) -> str | None:
    """Resolve centro de custo normalizando acentos e caixa (ex.: 'Logística' -> 'CC-300')."""
    return MAPA_CENTRO_CUSTO.get(normalizar_chave_texto(categoria))


def _recuperar_janela_principal(driver: webdriver.Remote, aba_principal: str) -> None:
    """Fecha eventuais abas extras abertas apos falha parcial e retorna a janela principal."""
    try:
        for handle in list(driver.window_handles):
            if handle != aba_principal:
                driver.switch_to.window(handle)
                driver.close()
        if aba_principal in driver.window_handles:
            driver.switch_to.window(aba_principal)
        driver.switch_to.default_content()
    except Exception:
        pass


def _criar_driver(headless: bool, logger: logging.Logger) -> webdriver.Remote:
    """Instancia WebDriver Chrome (com fallback para Edge) gerenciado pelo Selenium Manager."""
    chrome_opts = ChromeOptions()
    if headless:
        chrome_opts.add_argument("--headless=new")
    chrome_opts.add_argument("--no-sandbox")
    chrome_opts.add_argument("--disable-dev-shm-usage")
    chrome_opts.add_argument("--window-size=1280,900")
    try:
        driver = webdriver.Chrome(options=chrome_opts)
        logger.info("WebDriver Chrome inicializado (headless=%s).", headless)
        return driver
    except WebDriverException as exc_chrome:
        logger.warning("Chrome indisponivel (%s); tentando Edge...", exc_chrome)

    edge_opts = EdgeOptions()
    if headless:
        edge_opts.add_argument("--headless=new")
    edge_opts.add_argument("--window-size=1280,900")
    driver = webdriver.Edge(options=edge_opts)
    logger.info("WebDriver Edge inicializado (headless=%s).", headless)
    return driver


def _realizar_login(
    driver: webdriver.Remote,
    wait: WebDriverWait,
    settings: Settings,
    logger: logging.Logger,
) -> None:
    driver.get(settings.portal_url)
    campo_usuario = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input#usuario")))
    campo_senha = wait.until(EC.visibility_of_element_located((By.XPATH, "//input[@id='senha']")))
    botao_entrar = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "button#entrar")))

    campo_usuario.clear()
    campo_usuario.send_keys(settings.portal_usuario)
    campo_senha.clear()
    campo_senha.send_keys(settings.portal_senha)
    botao_entrar.click()

    wait.until(EC.url_contains("faturas.html"))
    logger.info("Login no Portal de Fornecedores concluido com sucesso.")


def _extrair_pendencias_paginadas(
    driver: webdriver.Remote,
    wait: WebDriverWait,
    logger: logging.Logger,
) -> list[dict[str, Any]]:
    pendencias: list[dict[str, Any]] = []
    pagina_numero = 0

    while True:
        wait.until(EC.invisibility_of_element_located((By.CSS_SELECTOR, "#carregando")))
        wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "#conteudo")))
        wait.until(EC.presence_of_element_located((By.XPATH, "//table[@id='tabela-faturas']/tbody")))
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, "#info-pagina").text.strip() != "")

        pagina_numero += 1
        info_pagina_atual = driver.find_element(By.CSS_SELECTOR, "#info-pagina").text.strip()
        linhas = driver.find_elements(By.XPATH, "//table[@id='tabela-faturas']/tbody/tr")

        for tr in linhas:
            numero = tr.find_element(By.CSS_SELECTOR, "td.numero").text.strip()
            fornecedor = tr.find_element(By.CSS_SELECTOR, "td.fornecedor").text.strip()
            cnpj = tr.find_element(By.CSS_SELECTOR, "td.cnpj").text.strip()
            categoria = tr.find_element(By.CSS_SELECTOR, "td.categoria").text.strip()
            valor_bruto = tr.find_element(By.CSS_SELECTOR, "td.valor").text.strip()
            vencimento = tr.find_element(By.CSS_SELECTOR, "td.vencimento").text.strip()
            href_aprovar = tr.find_element(By.XPATH, ".//a[contains(@class, 'aprovar')]").get_attribute("href") or ""

            valor_num = normalizar_valor(valor_bruto)
            valor_fmt = f"{valor_num:.2f}" if valor_num is not None else valor_bruto

            pendencias.append(
                {
                    "numero": numero,
                    "fornecedor": fornecedor,
                    "cnpj": cnpj,
                    "categoria": categoria,
                    "valor": valor_fmt,
                    "valor_float": valor_num if valor_num is not None else 0.0,
                    "vencimento": vencimento,
                    "url_aprovar": href_aprovar,
                }
            )

        logger.info(
            "Portal pagina %d (%s): %d faturas extraidas.",
            pagina_numero,
            info_pagina_atual,
            len(linhas),
        )

        botao_proxima = driver.find_element(By.CSS_SELECTOR, "button#proxima")
        if not botao_proxima.is_enabled():
            break

        tbody_atual = driver.find_element(By.XPATH, "//table[@id='tabela-faturas']/tbody")
        botao_proxima.click()
        wait.until(EC.staleness_of(tbody_atual))
        wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "#conteudo")))
        wait.until(
            lambda d, prev=info_pagina_atual: d.find_element(By.CSS_SELECTOR, "#info-pagina").text.strip() != prev
        )

    return pendencias


def _aprovar_fatura_individual(
    driver: webdriver.Remote,
    wait: WebDriverWait,
    fatura: dict[str, Any],
    centro_custo: str,
    settings: Settings,
    logger: logging.Logger,
) -> str:
    """Executa fluxo de aprovacao: Select -> iframe -> confirm -> nova aba do comprovante."""
    driver.get(fatura["url_aprovar"])

    # Aguarda o select de centro de custo habilitar e carregar a opcao alvo via JS
    wait.until(
        lambda d: d.find_element(By.CSS_SELECTOR, "select#centro-custo").is_enabled()
        and len(d.find_elements(By.XPATH, f"//select[@id='centro-custo']/option[@value='{centro_custo}']")) > 0
    )
    select_el = driver.find_element(By.CSS_SELECTOR, "select#centro-custo")
    Select(select_el).select_by_value(centro_custo)

    # Entra no iframe de observacao, preenche com RA e retorna ao contexto principal
    wait.until(EC.frame_to_be_available_and_switch_to_it((By.CSS_SELECTOR, "iframe#frame-observacao")))
    try:
        textarea = wait.until(EC.visibility_of_element_located((By.XPATH, "//textarea[@id='observacao']")))
        textarea.clear()
        textarea.send_keys(f"Aprovado pelo robo - RA {settings.seu_ra}")
    finally:
        driver.switch_to.default_content()

    # Clica em Aprovar fatura e aceita o confirm do navegador
    botao_aprovar = wait.until(EC.element_to_be_clickable((By.XPATH, "//button[@id='aprovar']")))
    botao_aprovar.click()

    alerta = wait.until(EC.alert_is_present())
    alerta.accept()

    # Aguarda o link do comprovante e abre em nova aba com recuperacao segura em caso de falha
    link_comprovante = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, "a#link-comprovante")))
    aba_principal = driver.current_window_handle
    qtd_abas_antes = len(driver.window_handles)

    try:
        link_comprovante.click()
        wait.until(EC.number_of_windows_to_be(qtd_abas_antes + 1))

        nova_aba = next(h for h in driver.window_handles if h != aba_principal)
        driver.switch_to.window(nova_aba)
        wait.until(
            lambda d: len(d.find_elements(By.XPATH, "//strong[@id='protocolo']")) > 0
            and d.find_element(By.XPATH, "//strong[@id='protocolo']").text.strip() != ""
        )
        protocolo = driver.find_element(By.XPATH, "//strong[@id='protocolo']").text.strip()
    finally:
        _recuperar_janela_principal(driver, aba_principal)

    logger.info(
        "Fatura %s aprovada no portal (centro_custo=%s, protocolo=%s).",
        fatura["numero"],
        centro_custo,
        protocolo,
    )
    return protocolo


def executar_portal(
    settings: Settings,
    logger: logging.Logger,
    estado: GerenciadorEstado,
) -> bool:
    """Autentica no Portal de Fornecedores, extrai pendencias e aprova faturas dentro da alcada."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    driver: webdriver.Remote | None = None
    sucesso = True

    try:
        driver = _criar_driver(settings.selenium_headless, logger)
        wait = WebDriverWait(driver, timeout=max(10.0, settings.timeout_segundos))

        _realizar_login(driver, wait, settings, logger)
        pendencias = _extrair_pendencias_paginadas(driver, wait, logger)

        saida_pendencias = settings.saida_dir / "portal_pendencias.csv"
        with saida_pendencias.open("w", encoding="utf-8", newline="") as fh:
            escritor = csv.DictWriter(fh, fieldnames=COLUNAS_PENDENCIAS, lineterminator="\n")
            escritor.writeheader()
            for item in pendencias:
                escritor.writerow({col: item[col] for col in COLUNAS_PENDENCIAS})
        logger.info("Arquivo %s salvo com %d faturas pendentes.", saida_pendencias, len(pendencias))

        aba_principal_sessao = driver.current_window_handle
        aprovacoes: list[dict[str, str]] = []
        numeros_processados: set[str] = set()

        for fatura in pendencias:
            numero = fatura["numero"]
            numeros_processados.add(numero)
            try:
                previo = estado.obter_portal(numero)
                if previo is not None and previo.get("status") == "APROVADA":
                    logger.info(
                        "Fatura %s ja aprovada anteriormente em estado.json (protocolo=%s); reutilizando.",
                        numero,
                        previo.get("protocolo", ""),
                    )
                    aprovacoes.append(
                        {
                            "numero": numero,
                            "centro_custo": previo.get("centro_custo", ""),
                            "status": "APROVADA",
                            "protocolo": previo.get("protocolo", ""),
                        }
                    )
                    continue

                if fatura["valor_float"] > settings.limite_alcada:
                    logger.warning(
                        "Fatura %s acima de LIMITE_ALCADA (%.2f > %.2f) -> AGUARDANDO_HUMANO.",
                        numero,
                        fatura["valor_float"],
                        settings.limite_alcada,
                    )
                    aprovacoes.append(
                        {
                            "numero": numero,
                            "centro_custo": "",
                            "status": "AGUARDANDO_HUMANO",
                            "protocolo": "",
                        }
                    )
                    continue

                centro_custo = obter_centro_custo(fatura["categoria"])
                if not centro_custo:
                    logger.error(
                        "Categoria sem centro de custo mapeado para %s: %r",
                        numero,
                        fatura["categoria"],
                    )
                    sucesso = False
                    aprovacoes.append(
                        {
                            "numero": numero,
                            "centro_custo": "",
                            "status": "AGUARDANDO_HUMANO",
                            "protocolo": "",
                        }
                    )
                    continue

                protocolo = _aprovar_fatura_individual(
                    driver=driver,
                    wait=wait,
                    fatura=fatura,
                    centro_custo=centro_custo,
                    settings=settings,
                    logger=logger,
                )
                estado.registrar_portal(
                    numero=numero,
                    centro_custo=centro_custo,
                    status="APROVADA",
                    protocolo=protocolo,
                )
                aprovacoes.append(
                    {
                        "numero": numero,
                        "centro_custo": centro_custo,
                        "status": "APROVADA",
                        "protocolo": protocolo,
                    }
                )
            except Exception as exc:
                sucesso = False
                logger.error("Erro ao processar aprovacao da fatura %s: %s", numero, exc)
                _recuperar_janela_principal(driver, aba_principal_sessao)

        # Preserva aprovacoes ja concluidas em estado.json caso o portal nao as liste mais
        for numero_salvo, dados_salvos in sorted(estado.listar_portal().items()):
            if numero_salvo not in numeros_processados and dados_salvos.get("status") == "APROVADA":
                aprovacoes.append(
                    {
                        "numero": numero_salvo,
                        "centro_custo": dados_salvos.get("centro_custo", ""),
                        "status": "APROVADA",
                        "protocolo": dados_salvos.get("protocolo", ""),
                    }
                )

        saida_aprovacoes = settings.saida_dir / "portal_aprovacoes.csv"
        with saida_aprovacoes.open("w", encoding="utf-8", newline="") as fh:
            escritor = csv.DictWriter(fh, fieldnames=COLUNAS_APROVACOES, lineterminator="\n")
            escritor.writeheader()
            escritor.writerows(aprovacoes)
        logger.info("Arquivo %s salvo com %d registros.", saida_aprovacoes, len(aprovacoes))
        return sucesso
    except Exception as exc:
        logger.error("Falha geral na automacao do Portal de Fornecedores: %s", exc)
        return False
    finally:
        if driver is not None:
            driver.quit()
            logger.info("WebDriver encerrado com sucesso (driver.quit).")
