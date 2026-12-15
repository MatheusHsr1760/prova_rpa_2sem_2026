# PDD — Process Definition Document: Contas a Pagar (ContaFacil BPO)

**Autor:** Matheus Henrique dos Santos Ribeiro (RA 6326090)  
**Processo:** Automação do Fluxo de Contas a Pagar (Lotes, Catálogo, Faturas PDF, ERP REST, Portal de Fornecedores, E-mail e ERP Desktop)  
**Versão:** 1.0  

---

## 1. Matriz de Viabilidade de Automação

Cada etapa do processo de Contas a Pagar foi avaliada segundo cinco critérios técnicos e operacionais (escala de 1 a 5, onde 5 indica máxima adequação à RPA):

| Etapa | Regras Claras | Dados Estruturados | Volume | Repetição | Estabilidade do Sistema | Decisão | Justificativa |
|---|:---:|:---:|:---:|:---:|:---:|---|---|
| **1. Validação de Lotes CSV** | 5 | 4 | 5 | 5 | 5 | **Automatizar** | Regras determinísticas (CNPJ, alçada, categoria Marketing, `break` em valor inválido) com alto volume e zero subjetividade. |
| **2. Lançamento no ERP Desktop** | 5 | 5 | 4 | 5 | 3 | **Automatizar (com evidências)** | Sistema legado sem API exige digitação repetitiva; UI fixa (Tkinter) permite automação via PyAutoGUI com checagem de janela e screenshots. |
| **3. Coleta do Catálogo de Preços** | 5 | 4 | 4 | 5 | 4 | **Automatizar** | HTML previsível e paginado, com `robots.txt` claro; baixo custo via `requests` + `BeautifulSoup`. |
| **4. Extração de Faturas PDF + Câmbio + Excel** | 4 | 3 | 5 | 5 | 4 | **Automatizar (parcial — pendências/anomalias vão a humano)** | Embora PDFs sejam semiestruturados (3 leiautes), Regex cobre >80% dos casos; arquivos corrompidos, incompletos ou com anomalias são isolados sem parar o fluxo. |
| **5. Lançamento na API REST do ERP** | 5 | 5 | 5 | 5 | 3 | **Automatizar (com fila, retry e estado)** | API apresenta instabilidade intermitente (`503`), mitigada com fila produtor-consumidor, backoff exponencial e persistência idempotente. |
| **6. Extração e Aprovação no Portal Web** | 5 | 4 | 4 | 5 | 4 | **Automatizar (com teto de alçada)** | Fluxo padronizado (tabela JS, Select, iframe, confirm, comprovante); valores acima de `LIMITE_ALCADA` são mantidos sob decisão humana. |
| **7. Envio de E-mail de Resumo** | 5 | 5 | 3 | 5 | 5 | **Automatizar** | Consolidação puramente quantitativa dos artefatos gerados, com anexo padronizado via SMTP. |
| **8. Análise de Exceções (`AUDITORIA`, `AGUARDANDO_HUMANO`, pendências/anomalias)** | 2 | 2 | 2 | 2 | 4 | **Não automatizar (Human-in-the-Loop)** | Requer julgamento financeiro, contato com fornecedor, revisão contratual e poder de alçada gerencial. |

---

## 2. Fluxos AS-IS (Manual) e TO-BE (Automatizado)

### 2.1 Processo AS-IS (Humano)
1. Analista abre planilhas/CSVs de lotes enviados pelos clientes, limpa manualmente espaços/símbolos `R$`, verifica CNPJ, cruza com `fornecedores.xlsx` e separa pagamentos aprovados.
2. Analista abre o ERP Legado desktop e digita cada pagamento aprovado campo a campo.
3. Analista consulta manualmente páginas do catálogo de referência para comparar preços regulares e promocionais.
4. Analista abre cada PDF de fatura, copia número, documento (CNPJ/NIF), datas, valor e e-mail para uma planilha Excel, consulta manualmente taxas `USD-BRL` e `EUR-BRL` para converter valores e agrupa totais por fornecedor.
5. Analista registra cada fatura no ERP corporativo e, quando ocorrem indisponibilidades temporárias, reenvia manualmente.
6. Analista faz login no Portal de Fornecedores, percorre páginas da tabela, abre cada fatura elegível, escolhe o centro de custo, digita observação no quadro interno, confirma o pop-up e copia o protocolo do comprovante.
7. Ao fim do dia, o analista redige manualmente um e-mail para o gestor anexando a planilha consolidada.

### 2.2 Processo TO-BE (Robô ContaFacil)
1. **`lote`**: lê todos os CSVs em `dados/lotes/`, higieniza campos, valida CNPJ (14 dígitos + 2 DVs), cruza categoria em `dados/fornecedores.xlsx`, aplica as 5 regras em ordem (incluindo `break` em `ERRO_CRITICO`) e gera `robo/saida/lote_resultado.csv`.
2. **`catalogo`**: lê `/robots.txt` (`RobotFileParser`), valida `can_fetch` e `Crawl-delay`, raspa as páginas com `requests` + `BeautifulSoup`, diferencia preço promocional vs. regular e gera `robo/saida/catalogo.csv`.
3. **`faturas`**: consulta `USD-BRL` e `EUR-BRL` em paralelo via `asyncio.gather`, extrai texto dos PDFs com `pypdf` + Regex, cruza fornecedores, isola pendências, detecta anomalias (`NUMERO_DUPLICADO`, `VENCIMENTO_ANTES_EMISSAO`, `VALOR_ACIMA_ALCADA`) e gera `robo/saida/relatorio_faturas.xlsx` (4 abas).
4. **`erp`**: enfileira faturas válidas não presentes em `estado.json` em `queue.Queue`, processa com múltiplos *workers* em paralelo com retry exponencial (somente `503` e erros de rede), salva progresso atômico a cada item e gera `robo/saida/lancamentos_erp.csv`.
5. **`portal`**: autentica com Selenium (exclusivamente `WebDriverWait` + `EC`, sem `time.sleep`), extrai todas as páginas em `portal_pendencias.csv`, aprova faturas dentro de `LIMITE_ALCADA` (`Select`, `iframe`, `confirm`, nova aba), registra `AGUARDANDO_HUMANO` acima do limite, persiste em `estado.json` e gera `portal_aprovacoes.csv`.
6. **`email`**: consolida contadores de todos os artefatos, anexa `relatorio_faturas.xlsx` e envia via `smtplib` respeitando TLS/credenciais da configuração.
7. **`desktop`** (execução dedicada com GUI aberta): verifica e ativa a janela do ERP Legado, captura evidência antes, lança cada registro `APROVADO` via PyAutoGUI na ordem exata de TAB e captura evidência final.

---

## 3. Regras de Negócio e Exceções (Robô vs. Humano)

### 3.1 O que o robô decide autonomamente
- **Lotes:** aprova pagamentos válidos com CNPJ conferido e valor dentro de `LIMITE_ALCADA` (e dentro de `LIMITE_MARKETING` para fornecedores de categoria `Marketing`); rejeita automaticamente CNPJs inválidos (`REJEITADO_CADASTRO`); interrompe o lote com `break` ao encontrar valor inválido ou `<= 0` (`ERRO_CRITICO` + `NAO_PROCESSADO` no restante do lote).
- **Faturas:** calcula conversão cambial (`valor_brl = round(valor_original * cotacao, 2)`), consolida resumo por fornecedor e lança faturas válidas na API do ERP.
- **Portal:** aprova automaticamente faturas com `valor <= LIMITE_ALCADA`, selecionando o centro de custo correspondente à categoria (`Tecnologia -> CC-100`, `Limpeza -> CC-200`, `Logistica -> CC-300`, `Escritorio -> CC-400`, `Marketing -> CC-500`).

### 3.2 O que é devolvido para análise humana
- **`AUDITORIA` (lotes):** pagamentos com valor `> LIMITE_ALCADA` ou fornecedores de `Marketing` com valor `> LIMITE_MARKETING`.
- **`ERRO_CRITICO` / `NAO_PROCESSADO` (lotes):** lotes interrompidos por valor inválido/negativo/vazio exigem revisão do arquivo de origem pelo cliente/analista antes de reprocessamento.
- **`AGUARDANDO_HUMANO` (portal):** faturas com valor `> LIMITE_ALCADA`, que não são aprovadas pelo robô.
- **Pendências de faturas (`relatorio_faturas.xlsx`, aba `pendencias`):** `ARQUIVO_ILEGIVEL` (PDF corrompido ou escaneado sem texto), `CAMPO_AUSENTE:<campo>` e `FORNECEDOR_NAO_CADASTRADO`.
- **Anomalias de faturas (`relatorio_faturas.xlsx`, aba `anomalias`):** `NUMERO_DUPLICADO` (todos os arquivos envolvidos), `VENCIMENTO_ANTES_EMISSAO` e `VALOR_ACIMA_ALCADA`.

---

## 4. Sistemas, Credenciais e Entradas/Saídas

| Etapa | Sistema / Recurso | Credenciais / Variáveis `.env` (sem segredos) | Entradas | Saídas |
|---|---|---|---|---|
| `config` | Ambiente local | `BOT_NAME`, `SEU_RA`, `LIMITE_ALCADA`, `LIMITE_MARKETING`, `MAX_RETRIES`, `TIMEOUT_SEGUNDOS`, `MODO_PRODUCAO`, demais variáveis | `.env` / variáveis de ambiente | Console (com `type()` e `****`) + `robo/saida/logs/robo.log` |
| `lote` | Sistema de arquivos | `LIMITE_ALCADA`, `LIMITE_MARKETING` | `dados/lotes/*.csv`, `dados/fornecedores.xlsx` | `robo/saida/lote_resultado.csv` |
| `desktop` | ERP Legado (Tkinter) | `ERP_DESKTOP_TITULO`, `PYAUTOGUI_PAUSE` | `robo/saida/lote_resultado.csv` (`APROVADO`) | Lançamentos na GUI + `robo/saida/evidencias/*.png` |
| `catalogo` | Web Catálogo (`/catalogo/`, `/robots.txt`) | `CATALOGO_URL`, `BOT_NAME`, `SEU_RA`, `TIMEOUT_SEGUNDOS` | HTML paginado + `robots.txt` | `robo/saida/catalogo.csv` |
| `faturas` | PDFs locais + API Cotação (`/api/cotacao/*`) | `COTACAO_API_URL`, `LIMITE_ALCADA`, `TIMEOUT_SEGUNDOS` | `dados/faturas/*.pdf`, `dados/fornecedores.xlsx`, JSON de câmbio | `robo/saida/relatorio_faturas.xlsx` (4 abas) |
| `erp` | API REST do ERP (`POST /api/erp/lancamentos`) | `ERP_API_URL`, `ERP_TOKEN`, `MAX_RETRIES`, `ERP_WORKERS`, `TIMEOUT_SEGUNDOS` | `relatorio_faturas.xlsx` (aba `faturas`), `robo/estado/estado.json` | `robo/saida/lancamentos_erp.csv`, atualização de `estado.json` |
| `portal` | Portal Web (`/portal/login.html`) | `PORTAL_URL`, `PORTAL_USUARIO`, `PORTAL_SENHA`, `SEU_RA`, `LIMITE_ALCADA`, `SELENIUM_HEADLESS` | Sessão autenticada + `robo/estado/estado.json` | `robo/saida/portal_pendencias.csv`, `robo/saida/portal_aprovacoes.csv`, atualização de `estado.json` |
| `email` | Servidor SMTP | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USUARIO`, `SMTP_SENHA`, `EMAIL_REMETENTE`, `EMAIL_DESTINATARIO` | Artefatos em `robo/saida/` + `relatorio_faturas.xlsx` | E-mail com resumo e anexo enviado via SMTP |

---

## 5. Controles, Governança e Riscos

### 5.1 Limite de alçada e governança
- Os limites `LIMITE_ALCADA` (padrão `10000.00`) e `LIMITE_MARKETING` (padrão `5000.00`) são parâmetros externos (`.env` / cofre de segredos em produção), **nunca** fixos no código.
- Quem define e altera esses tetos é a **Diretoria Financeira / Controladoria** mediante mudança formal documentada (change management), jamais o desenvolvedor do robô ou o operador de Contas a Pagar.

### 5.2 Segregação de funções (SoD — Segregation of Duties)
- **Risco identificado:** neste desenho, a mesma automação (e potencialmente uma única conta de serviço) tanto **lança** faturas no ERP quanto **aprova** faturas no Portal de Fornecedores. Caso haja comprometimento de credenciais, bug de validação ou manipulação de arquivos de entrada, o robô poderia registrar e aprovar um pagamento indevido sem revisão independente.
- **Recomendação à ContaFacil BPO:**
  1. Separar as identidades técnicas em **duas contas de serviço distintas** (uma com permissão exclusiva de lançamento no ERP e outra restrita à aprovação dentro de alçada no Portal, sem permissão cruzada).
  2. Aplicar **alçada em dupla camada** (validação automática no robô + conferência obrigatória no servidor do Portal, com revisão gerencial amostral periódica mesmo abaixo da alçada).
  3. Manter trilha de auditoria imutável (logs externos + protocolos + e-mail de resumo diário enviado ao gestor) e restringir alteração de `fornecedores.xlsx` a uma equipe independente de Cadastro.

### 5.3 Duplicidade entre execuções e interrupção no meio do processo
- **Persistência item a item:** o progresso do ERP e do Portal é salvo em `robo/estado/estado.json` imediatamente após cada item concluído, usando `threading.Lock` e escrita atômica (`arquivo temporário + os.replace`).
- **Interrupção (`Ctrl+C`, queda de energia ou rede):** caso o robô pare no meio da etapa `erp` ou `portal`, os itens já concluídos permanecem gravados em `estado.json`. Ao reiniciar, o robô retoma exatamente do próximo item pendente sem reenviar POSTs nem aprovar faturas novamente.
- **Segunda execução completa:** faturas já lançadas no ERP aparecem em `lancamentos_erp.csv` como `JA_LANCADO` com `tentativas = 0` (sem disparar requisição HTTP), e faturas já aprovadas no Portal mantêm `centro_custo` e `protocolo` sem novo envio.

### 5.4 Divergência entre `estado.json` e os sistemas reais
Podem ocorrer dois cenários de dessincronização entre o arquivo local `robo/estado/estado.json` e o banco dos sistemas-alvo (por exemplo, restauração de backup no ERP, `--reset` do servidor, falha de rede logo após o servidor gravar e antes da resposta chegar, ou exclusão manual de `estado.json`):

1. **`estado.json` diz "lançado/aprovado", mas o sistema real NÃO tem o registro** (ex.: servidor resetado ou rollback no ERP):
   - **Comportamento atual:** o robô confia no cache local e pula o envio (`JA_LANCADO` com `tentativas = 0` / reaproveita protocolo antigo), deixando o sistema real sem o registro.
   - **Mitigação operacional:** executar `python main.py <comando> --limpar-estado` após qualquer reset/restauração de ambiente; em evolução para produção, adicionar etapa de reconciliação (`GET` no ERP/Portal) antes de confiar no estado local.
2. **O sistema real JÁ tem o registro, mas `estado.json` NÃO tem** (ex.: arquivo `estado.json` apagado ou queda de conexão após o servidor persistir a resposta):
   - **No ERP:** o robô envia o `POST`, o ERP retorna `HTTP 409 Conflict` (chave natural `numero`), o robô trata `409` como sucesso (`JA_LANCADO`), não repete e ressincroniza `estado.json` automaticamente.
   - **No Portal:** se a fatura ainda aparecer na listagem e o `estado.json` tiver sido apagado, o Portal reprocessaria a aprovação marcando `duplicada: true` no servidor; por isso recomenda-se que o Portal passe a ocultar faturas já aprovadas ou retorne `409` idempotente, e que o `estado.json` em produção seja substituído por banco transacional (SQLite/PostgreSQL) com consulta prévia ao status na origem.

### 5.5 Privacidade e LGPD
- E-mails de fornecedores e remetente/destinatário são mascarados antes de serem escritos no console e em `robo/saida/logs/robo.log` (ex.: `fa***@a***.com.br`).
- Senhas e tokens nunca são gravados em logs, código-fonte ou `.env.example`, sendo mascarados com `****` no comando `config`.
