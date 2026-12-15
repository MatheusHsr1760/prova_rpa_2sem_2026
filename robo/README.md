# Robô de Contas a Pagar — ContaFacil BPO

Solução modular de RPA em Python desenvolvida para automatizar o processo de Contas a Pagar da **ContaFacil BPO**, integrando validação de lotes CSV, raspagem de catálogo com `robots.txt`, leitura de faturas PDF com cotações assíncronas e relatório Excel, lançamentos concorrentes via API REST, automação web com Selenium, envio de e-mail SMTP e digitação no ERP Legado desktop via PyAutoGUI.

**Autor:** Matheus Henrique dos Santos Ribeiro — RA `6326090`

---

## Arquitetura da Solução

```text
robo/
├── main.py                      # Orquestrador: CLI (<comando>, --limpar-estado) e menu interativo
├── config/
│   ├── __init__.py
│   ├── settings.py              # Carregamento tipado do .env (str, int, float, bool) e mascaramento
│   └── logger.py                # RotatingFileHandler (1 MB, 3 backups) + console + máscara LGPD
├── modules/
│   ├── __init__.py
│   ├── estado.py                # Persistência atômica (os.replace) + threading.Lock em estado.json
│   ├── lote.py                  # Limpeza, CNPJ (2 DVs), datas, regra Marketing e lote_resultado.csv
│   ├── catalogo.py              # urllib.robotparser + Crawl-delay + requests + BeautifulSoup
│   ├── faturas.py               # pypdf + Regex (3 leiautes) + httpx/asyncio.gather + Excel 4 abas
│   ├── erp_api.py               # queue.Queue + >=2 threads + tenacity backoff (503) + idempotência
│   ├── portal.py                # Selenium (WebDriverWait/EC, XPath + CSS, Select, iframe, confirm, abas)
│   ├── email_resumo.py          # Consolidação de contadores + EmailMessage + smtplib + anexo .xlsx
│   └── desktop.py               # PyAutoGUI (FAILSAFE, foco na janela, TAB, evidências PNG)
├── tests/
│   ├── test_config.py           # Testes de parse_bool/int/float e mascaramento LGPD
│   ├── test_lote.py             # Testes de CNPJ, valor, data, break, alçada e Marketing
│   └── test_faturas.py          # Testes de Regex nos 3 leiautes, valores BR/EN e anomalias
├── docs/
│   ├── PDD.md                   # Process Definition Document (viabilidade, AS-IS/TO-BE, riscos)
│   └── USO_DE_IA.md             # Registro de uso de ferramentas de IA
├── saida/                       # Artefatos gerados (.csv, .xlsx, evidencias/, logs/ ignorado no Git)
├── .env.example                 # Modelo de variáveis de ambiente (sem segredos)
├── .gitignore                   # Ignora .venv/, .env, estado/, __pycache__/, logs
├── requirements.txt             # Dependências com versões fixadas (==)
└── README.md                    # Esta documentação
```

### Fluxo do Pipeline (`python main.py tudo`)

```mermaid
flowchart LR
    A[lote<br/>CSVs + fornecedores.xlsx] --> B[catalogo<br/>robots.txt + BS4]
    B --> C[faturas<br/>PDFs + asyncio USD/EUR + Excel]
    C --> D[erp<br/>Queue + Threads + Retry 503]
    D --> E[portal<br/>Selenium + Select/iframe/confirm/aba]
    E --> F[email<br/>SMTP + anexo .xlsx]
    A -. APROVADO .-> G[desktop<br/>PyAutoGUI + ERP Legado]
    D <--> H[(estado.json)]
    E <--> H
```

---

## Instalação

Pré-requisito: **Python 3.10+** e navegador Chrome (ou Edge) instalado para a etapa `portal`.

```powershell
# Na raiz do repositório
python -m venv .venv
.\.venv\Scripts\pip.exe install -r robo/requirements.txt
```

---

## Configuração (`.env`)

Copie `robo/.env.example` para `robo/.env` e preencha os valores locais (nunca versione `robo/.env`):

```powershell
Copy-Item robo\.env.example robo\.env
```

Principais variáveis:
- `BOT_NAME`, `SEU_RA`, `MAX_RETRIES`, `TIMEOUT_SEGUNDOS`, `MODO_PRODUCAO`, `ERP_WORKERS`
- `LIMITE_ALCADA` (padrão `10000.00`) e `LIMITE_MARKETING` (padrão `5000.00`)
- `BASE_URL`, `PORTAL_URL`, `CATALOGO_URL`, `COTACAO_API_URL`, `ERP_API_URL`
- `PORTAL_USUARIO`, `PORTAL_SENHA`, `ERP_TOKEN`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USUARIO`, `SMTP_SENHA`, `EMAIL_REMETENTE`, `EMAIL_DESTINATARIO`
- `SELENIUM_HEADLESS`, `ERP_DESKTOP_TITULO`, `PYAUTOGUI_PAUSE`

Para conferir os tipos carregados (com segredos mascarados como `****`):

```powershell
cd robo
..\.venv\Scripts\python.exe main.py config
```

---

## Execução

1. Em um terminal na raiz do projeto, suba os sistemas-alvo:
   ```powershell
   .\.venv\Scripts\python.exe sistema/servidor.py --reset
   ```
2. Em outro terminal, dentro de `robo/`, execute o menu interativo ou qualquer comando direto:
   ```powershell
   cd robo
   ..\.venv\Scripts\python.exe main.py                 # menu interativo (while True)
   ..\.venv\Scripts\python.exe main.py tudo            # pipeline completo
   ..\.venv\Scripts\python.exe main.py tudo --limpar-estado
   ..\.venv\Scripts\python.exe main.py lote
   ..\.venv\Scripts\python.exe main.py catalogo
   ..\.venv\Scripts\python.exe main.py faturas
   ..\.venv\Scripts\python.exe main.py erp
   ..\.venv\Scripts\python.exe main.py portal
   ..\.venv\Scripts\python.exe main.py email
   ```
3. Para a etapa desktop, abra o ERP Legado em outro terminal (`python sistema/erp_desktop.py`) e execute:
   ```powershell
   ..\.venv\Scripts\python.exe main.py desktop
   ```
4. Para rodar os testes unitários (sem precisar do servidor ligado):
   ```powershell
   ..\.venv\Scripts\pytest.exe -v
   ```

---

## Decisões e limitações

### Decisões técnicas

1. **Escrita atômica com `os.replace` + `threading.Lock` no `estado.json` (`modules/estado.py`)**
   - *Alternativa descartada:* gravar diretamente com `open("estado.json", "w")` sem trava ou apenas ao final do comando `erp`.
   - *Motivo:* como há múltiplos *workers* (threads) atualizando o estado simultaneamente na etapa `erp`, gravar direto no mesmo arquivo causaria condição de corrida e risco de JSON truncado em um `Ctrl+C`. A escrita em arquivo temporário por thread seguida de `os.replace` sob `threading.Lock` garante integridade e retomada segura a cada item concluído.

2. **`openpyxl` puro em vez de `pandas` para leitura/escrita de planilhas (`modules/lote.py` e `modules/faturas.py`)**
   - *Alternativa descartada:* utilizar `pandas.read_excel` / `DataFrame.to_excel`.
   - *Motivo:* os volumes de `fornecedores.xlsx` e `relatorio_faturas.xlsx` são compactos e o projeto roda em Python 3.14; evitar a dependência pesada de `pandas`/`numpy` reduz tempo de instalação, elimina risco de compilação nativa em ambientes Windows/Linux e dá controle explícito sobre tipos numéricos, ordem das 4 abas e cabeçalhos.

3. **`httpx.AsyncClient` com `asyncio.gather` para cotações (`modules/faturas.py`) e `tenacity.Retrying` na fila do ERP (`modules/erp_api.py`)**
   - *Alternativa descartada:* chamadas sequenciais com `requests.get` (dobrando o tempo das cotações para ~2 s) e um `while` manual com `time.sleep` fixo para retry no ERP.
   - *Motivo:* `httpx.AsyncClient` + `asyncio.gather` mantém as chamadas `USD-BRL` e `EUR-BRL` verdadeiramente concorrentes (~1 s no total), enquanto `tenacity` isola a política de backoff exponencial apenas para `ErroTemporarioERP` (HTTP `503`) e `requests.RequestException`, impedindo retentativas indevidas em `400`, `401` ou `409`.

4. **Preenchimento de campos do ERP Desktop via área de transferência (`pyperclip` + `Ctrl+V`) em vez de `pyautogui.write()` (`modules/desktop.py`)**
   - *Alternativa descartada:* digitar caracteres diretamente com `pyautogui.write(texto)`.
   - *Motivo:* no Windows com layout de teclado ABNT2, `pyautogui.write()` frequentemente troca ou omite caracteres como `/` (presentes em CNPJ e datas `dd/mm/aaaa`) devido ao mapeamento de *scancodes* US-QWERTY. Colar via `Ctrl+A` + `Ctrl+V` combinado com navegação por `pyautogui.press("tab")` e `enter` continua operando 100% pela interface gráfica (PyAutoGUI) com independência de layout de teclado.

5. **Importação sob demanda dos módulos no orquestrador (`main.py`)**
   - *Alternativa descartada:* importar `selenium`, `pyautogui` e todos os módulos no topo de `main.py`.
   - *Motivo:* o carregamento preguiçoso permite executar comandos leves como `config` ou `lote` (e rodar `pytest` em ambientes *headless* sem display gráfico) sem acionar dependências gráficas de `pyautogui`/`tkinter` ou inicializar pacotes de automação web desnecessariamente.

### Limitações conhecidas e como corrigi-las

1. **Clique por coordenada relativa na ativação do primeiro campo em `modules/desktop.py`**
   - *Limitação:* embora a janela do ERP Legado tenha tamanho fixo (`480x300`) e seja localizada dinamicamente pelo título (`pygetwindow`), o clique inicial no campo `ID do pagamento` usa um deslocamento vertical proporcional (`top + 92`), que pode sofrer leve desvio em escalas de DPI muito elevadas (ex.: 175% ou 200% no Windows) ou temas de barra de título não padrão.
   - *Como corrigir:* substituir o clique por coordenada relativa por detecção visual de âncora (`pyautogui.locateCenterOnScreen` buscando o rótulo do campo `ID do pagamento`) com *fallback* para acessibilidade de janela (`pywinauto` / UI Automation).

2. **Confiança unilateral em `robo/estado/estado.json` sem reconciliação prévia com os sistemas (`modules/erp_api.py` e `modules/portal.py`)**
   - *Limitação:* se o servidor for reiniciado com `--reset` (ou sofrer rollback) sem que o operador execute `--limpar-estado`, o robô assume que itens presentes em `estado.json` já existem no ERP/Portal e os ignora.
   - *Como corrigir:* implementar uma verificação de reconciliação (consulta `GET` ao status da fatura no ERP/Portal antes de pular o item) e migrar o controle de estado local em arquivo JSON para um banco transacional (SQLite ou PostgreSQL) compartilhado entre execuções.

3. **Dependência de texto selecionável nos PDFs (`modules/faturas.py`)**
   - *Limitação:* faturas digitalizadas como imagem (sem camada de texto OCR) são classificadas em `pendencias` como `ARQUIVO_ILEGIVEL`, pois o `pypdf` extrai apenas texto nativo.
   - *Como corrigir:* adicionar um *fallback* de OCR (por exemplo, `pytesseract` + `pdf2image` ou serviço de Document AI) quando `extract_text()` retornar vazio, mantendo `ARQUIVO_ILEGIVEL` apenas para arquivos fisicamente corrompidos.
