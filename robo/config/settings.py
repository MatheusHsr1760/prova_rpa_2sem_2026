from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path

from dotenv import load_dotenv

VALORES_VERDADEIROS = {"true", "1", "sim", "yes", "s", "on"}
VALORES_FALSOS = {"false", "0", "nao", "não", "no", "n", "off"}
CAMPOS_SECRETOS = {"portal_senha", "erp_token", "smtp_senha"}


def parse_bool(valor: str | None, padrao: bool) -> bool:
    """Converte string de ambiente para bool, evitando o erro de bool('false')."""
    if valor is None or valor.strip() == "":
        return padrao
    normalizado = valor.strip().lower()
    if normalizado in VALORES_VERDADEIROS:
        return True
    if normalizado in VALORES_FALSOS:
        return False
    raise ValueError(f"Valor booleano invalido: {valor!r}")


def parse_int(valor: str | None, padrao: int) -> int:
    """Converte string de ambiente para int."""
    if valor is None or valor.strip() == "":
        return padrao
    try:
        return int(valor.strip())
    except ValueError as exc:
        raise ValueError(f"Valor inteiro invalido: {valor!r}") from exc


def parse_float(valor: str | None, padrao: float) -> float:
    """Converte string de ambiente para float (suporta 10000.00, 10000,50, 10.000,50 e 10,000.50)."""
    if valor is None or valor.strip() == "":
        return padrao
    texto = valor.strip().replace(" ", "")
    if "," in texto and "." in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except ValueError as exc:
        raise ValueError(f"Valor numerico invalido: {valor!r}") from exc


@dataclass(frozen=True)
class Settings:
    """Configuracoes tipadas do robo ContaFacil BPO."""

    bot_name: str
    seu_ra: str
    max_retries: int
    timeout_segundos: float
    modo_producao: bool
    erp_workers: int
    limite_alcada: float
    limite_marketing: float
    base_url: str
    portal_url: str
    catalogo_url: str
    cotacao_api_url: str
    erp_api_url: str
    portal_usuario: str
    portal_senha: str
    erp_token: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    smtp_usuario: str
    smtp_senha: str
    email_remetente: str
    email_destinatario: str
    selenium_headless: bool
    erp_desktop_titulo: str
    pyautogui_pause: float
    raiz_dir: Path
    robo_dir: Path
    dados_dir: Path
    lotes_dir: Path
    faturas_dir: Path
    fornecedores_path: Path
    saida_dir: Path
    logs_dir: Path
    evidencias_dir: Path
    estado_dir: Path
    estado_path: Path

    @property
    def user_agent(self) -> str:
        ra = self.seu_ra or "0000000"
        return f"{self.bot_name}/1.0 (RA {ra})"


def carregar_configuracoes(env_path: Path | None = None) -> Settings:
    """Carrega configuracoes do arquivo .env e variaveis de ambiente com conversao de tipos."""
    robo_dir = Path(__file__).resolve().parents[1]
    raiz_dir = robo_dir.parent

    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        for candidato in (robo_dir / ".env", raiz_dir / ".env"):
            if candidato.exists():
                load_dotenv(dotenv_path=candidato, override=False)
                break

    base_url = os.getenv("BASE_URL", "http://localhost:8000").strip().rstrip("/")
    dados_dir = raiz_dir / "dados"
    saida_dir = robo_dir / "saida"
    estado_dir = robo_dir / "estado"

    return Settings(
        bot_name=os.getenv("BOT_NAME", "ContaFacilBot").strip() or "ContaFacilBot",
        seu_ra=(os.getenv("SEU_RA") or os.getenv("RA") or "0000000").strip(),
        max_retries=parse_int(os.getenv("MAX_RETRIES"), 4),
        timeout_segundos=parse_float(os.getenv("TIMEOUT_SEGUNDOS"), 10.0),
        modo_producao=parse_bool(os.getenv("MODO_PRODUCAO"), False),
        erp_workers=max(2, parse_int(os.getenv("ERP_WORKERS"), 3)),
        limite_alcada=parse_float(os.getenv("LIMITE_ALCADA"), 10000.00),
        limite_marketing=parse_float(os.getenv("LIMITE_MARKETING"), 5000.00),
        base_url=base_url,
        portal_url=os.getenv("PORTAL_URL", f"{base_url}/portal/login.html").strip(),
        catalogo_url=os.getenv("CATALOGO_URL", f"{base_url}/catalogo/").strip(),
        cotacao_api_url=os.getenv("COTACAO_API_URL", f"{base_url}/api/cotacao").strip().rstrip("/"),
        erp_api_url=os.getenv("ERP_API_URL", f"{base_url}/api/erp/lancamentos").strip(),
        portal_usuario=os.getenv("PORTAL_USUARIO", "").strip(),
        portal_senha=os.getenv("PORTAL_SENHA", "").strip(),
        erp_token=os.getenv("ERP_TOKEN", "").strip(),
        smtp_host=os.getenv("SMTP_HOST", "localhost").strip(),
        smtp_port=parse_int(os.getenv("SMTP_PORT"), 1025),
        smtp_use_tls=parse_bool(os.getenv("SMTP_USE_TLS"), False),
        smtp_usuario=os.getenv("SMTP_USUARIO", "").strip(),
        smtp_senha=os.getenv("SMTP_SENHA", "").strip(),
        email_remetente=os.getenv("EMAIL_REMETENTE", "robo@contafacil.local").strip(),
        email_destinatario=os.getenv("EMAIL_DESTINATARIO", "gestor@contafacil.local").strip(),
        selenium_headless=parse_bool(os.getenv("SELENIUM_HEADLESS"), True),
        erp_desktop_titulo=os.getenv("ERP_DESKTOP_TITULO", "ERP Legado - Contas a Pagar").strip(),
        pyautogui_pause=parse_float(os.getenv("PYAUTOGUI_PAUSE"), 0.25),
        raiz_dir=raiz_dir,
        robo_dir=robo_dir,
        dados_dir=dados_dir,
        lotes_dir=dados_dir / "lotes",
        faturas_dir=dados_dir / "faturas",
        fornecedores_path=dados_dir / "fornecedores.xlsx",
        saida_dir=saida_dir,
        logs_dir=saida_dir / "logs",
        evidencias_dir=saida_dir / "evidencias",
        estado_dir=estado_dir,
        estado_path=estado_dir / "estado.json",
    )


def exibir_configuracoes(settings: Settings) -> None:
    """Exibe todas as configuracoes carregadas com seus tipos e segredos mascarados."""
    print("=== Configuracoes Carregadas (ContaFacil BPO) ===")
    for campo in fields(settings):
        nome = campo.name
        valor = getattr(settings, nome)
        if nome in CAMPOS_SECRETOS:
            valor_exibido = "****"
        else:
            valor_exibido = repr(valor) if isinstance(valor, str) else str(valor)
        print(f"  {nome.upper():<22} = {valor_exibido} | type={type(valor)}")
