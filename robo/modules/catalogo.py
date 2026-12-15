from __future__ import annotations

import csv
import logging
import time
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from config.settings import Settings
from modules.lote import normalizar_valor

COLUNAS_CATALOGO = ("sku", "nome", "fornecedor", "preco", "em_promocao")


def _carregar_robots(
    session: requests.Session,
    base_url: str,
    timeout: float,
    logger: logging.Logger,
) -> RobotFileParser:
    robots_url = f"{base_url.rstrip('/')}/robots.txt"
    rp = RobotFileParser()
    rp.set_url(robots_url)
    resp = session.get(robots_url, timeout=timeout)
    if resp.status_code == 200:
        rp.parse(resp.text.splitlines())
        logger.info("robots.txt carregado de %s", robots_url)
    else:
        logger.warning("robots.txt retornou status %d; aplicando leitura padrao.", resp.status_code)
        rp.parse([])
    return rp


def _extrair_produtos_pagina(html: str) -> tuple[list[dict[str, str]], str | None]:
    """Extrai cards de produto e o href do link 'Proxima' (se existir)."""
    soup = BeautifulSoup(html, "html.parser")
    produtos: list[dict[str, str]] = []

    for card in soup.select("article.produto-card"):
        el_sku = card.select_one(".sku")
        sku = " ".join(el_sku.get_text().split()) if el_sku else (card.get("data-sku") or "").strip()

        el_nome = card.select_one(".produto-nome")
        nome = " ".join(el_nome.get_text().split()) if el_nome else ""

        el_fornecedor = card.select_one(".fornecedor")
        fornecedor = " ".join(el_fornecedor.get_text().split()) if el_fornecedor else ""

        el_promo = card.select_one(".preco--promocional")
        el_regular = card.select_one(".preco--regular")
        if el_promo is not None:
            preco_bruto = el_promo.get_text()
            em_promocao = "sim"
        else:
            preco_bruto = el_regular.get_text() if el_regular else ""
            em_promocao = "nao"

        preco_val = normalizar_valor(preco_bruto)
        preco_fmt = f"{preco_val:.2f}" if preco_val is not None else ""

        produtos.append(
            {
                "sku": sku,
                "nome": nome,
                "fornecedor": fornecedor,
                "preco": preco_fmt,
                "em_promocao": em_promocao,
            }
        )

    proximo_href: str | None = None
    link_proxima = soup.select_one("nav.paginacao a.proxima")
    if link_proxima is None:
        for link in soup.select("nav.paginacao a[href]"):
            if "proxim" in link.get_text().strip().lower():
                link_proxima = link
                break
    if link_proxima is not None and link_proxima.get("href"):
        proximo_href = str(link_proxima["href"]).strip()

    return produtos, proximo_href


def executar_catalogo(settings: Settings, logger: logging.Logger) -> bool:
    """Raspa o catalogo de precos respeitando robots.txt, Crawl-delay e User-Agent."""
    settings.saida_dir.mkdir(parents=True, exist_ok=True)
    user_agent = settings.user_agent

    with requests.Session() as session:
        session.headers.update({"User-Agent": user_agent})

        try:
            rp = _carregar_robots(session, settings.base_url, settings.timeout_segundos, logger)
        except requests.RequestException as exc:
            logger.error("Erro ao consultar robots.txt: %s", exc)
            return False

        crawl_delay_raw = rp.crawl_delay(user_agent)
        crawl_delay = float(crawl_delay_raw) if crawl_delay_raw is not None else 0.0
        logger.info("User-Agent=%r | Crawl-delay=%.2fs", user_agent, crawl_delay)

        produtos: list[dict[str, str]] = []
        visitadas: set[str] = set()
        url_atual: str | None = settings.catalogo_url
        primeira_requisicao = True

        while url_atual:
            if url_atual in visitadas:
                logger.warning("URL ja visitada (%s); interrompendo paginacao.", url_atual)
                break

            if not rp.can_fetch(user_agent, url_atual):
                logger.warning("Acesso bloqueado pelo robots.txt para %s; pulando URL.", url_atual)
                break

            if not primeira_requisicao and crawl_delay > 0:
                logger.info("Respeitando Crawl-delay de %.2fs antes de %s", crawl_delay, url_atual)
                time.sleep(crawl_delay)
            primeira_requisicao = False

            try:
                resp = session.get(url_atual, timeout=settings.timeout_segundos)
            except requests.RequestException as exc:
                logger.error("Erro de rede ao acessar %s: %s", url_atual, exc)
                return False

            if resp.status_code != 200:
                logger.error("Status inesperado %d ao acessar %s", resp.status_code, url_atual)
                return False

            visitadas.add(url_atual)
            itens_pagina, proximo_href = _extrair_produtos_pagina(resp.text)
            produtos.extend(itens_pagina)
            logger.info("Pagina %s raspada (%d produtos).", url_atual, len(itens_pagina))

            if proximo_href:
                proxima_url = urljoin(url_atual, proximo_href)
                if not rp.can_fetch(user_agent, proxima_url):
                    logger.warning("Link 'Proxima' bloqueado pelo robots.txt: %s", proxima_url)
                    url_atual = None
                else:
                    url_atual = proxima_url
            else:
                url_atual = None

    produtos.sort(key=lambda item: item["sku"])
    saida_csv = settings.saida_dir / "catalogo.csv"
    with saida_csv.open("w", encoding="utf-8", newline="") as fh:
        escritor = csv.DictWriter(fh, fieldnames=COLUNAS_CATALOGO, lineterminator="\n")
        escritor.writeheader()
        escritor.writerows(produtos)

    logger.info("Catalogo salvo em %s com %d produtos.", saida_csv, len(produtos))
    return True
