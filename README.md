<p align="center">
  <img src="assets/banner_gar.png" alt="Banner Oficial G.A.R · 1º BPM" width="100%" />
</p>

# Bot G.A.R · 1º BPM — Gestão Operacional no Discord (GTA V RP)

Bot Discord tático em **Python (`discord.py 2.7` + Components V2)** criado para o desenvolvimento e organização de **Roleplay (GTA RP) no GTA V**, voltado à gestão de efetivo, padronização de registros e hierarquia, contabilização de apreensões com inferência inteligente de veículos e auditoria automática de uma corporação policial fictícia (**Grupamento de Apoio Rápido — 1º BPM**).

> [!NOTE]
> Projeto desenvolvido exclusivamente para fins de **Roleplay (GTA RP / GTA V)** e organização de comunidades no Discord, sem qualquer vínculo com instituições policiais reais.

> [!TIP]
> Este repositório contém o **Bot Discord**. Para visualizar estatísticas, lista de pilotos, boletins de apreensão e gerar relatórios oficiais em PDF A4 pelo navegador, utilize em conjunto o repositório complementar: **[`gar-painel`](https://github.com/ronizada/gar-painel)** (conectado ao mesmo banco de dados).

---

## Principais Funcionalidades

- **Interface Editorial em Components V2:** cartões padronizados (`ui.LayoutView`, `ui.Container`, `ui.Section`, `ui.MediaGallery`) com brasão oficial, banner em aço titânio escovado, botões grafite consistentes e zero poluição visual.
- **Central de Registro & Hierarquia (`/painel-registro`):**
  - Fluxo completo de **Novo registro** e **Atualizar cadastro** via modais com aprovação/recusa pelo Comando.
  - Padronização automática de apelido no formato `<Sigla> <QRA> | <Passaporte>` (respeitando o limite de 32 caracteres do Discord).
  - Aplicação automática do **cargo base da G.A.R**, **patente** e **cargo interno** (8 níveis hierárquicos pré-configurados).
  - **Importação em lote (`/membro importar`)** para servidores que já possuem integrantes, com prévia paginada e leitura opcional de histórico de registros.
  - **Proteção híbrida de sincronização:** monitora alterações manuais de apelido/cargo e alerta o Comando em `#logs` com botões **Reverter** ou **Confirmar**.
  - Preservação do histórico de apreensões ao desligar ou sair do servidor (`on_member_remove` / `/membro remover`).
- **Central de Apreensões & Motor Local de Veículos (`/painel-apreensao` e `/apreensao-registrar`):**
  - Boletins numerados sequencialmente (`#0001`, `#0002`, ...) com comprovante fotográfico, equipe envolvida, grupamento de apoio e múltiplos crimes (QRUs).
  - **Catálogo pré-carregado:** 88 crimes oficiais (com suporte à opção `Outro` + busca adaptativa no modal) e **599 veículos civis** (loja + nativos do GTA V).
  - **Motor local de inferência de veículos (~2,5 ms):** normaliza apelidos, erros de digitação (Damerau-Levenshtein ponderado por teclado QWERTY), fonética PT-BR, cores/ruídos de RP (`"Kuruma preto blindado"`), desambiguação por marca/família (ex.: digitar `BMW` abre seleção dos modelos cadastrados) e **auto-aprendizado** de gírias da equipe.
- **Boas-Vindas Automáticas (`/configurar-entrada`):** cartão oficial de entrada com menção ao canal de registro, botão direto e cargo automático opcional.
- **Painel de Acesso ao Site (`/painel-dashboard`):** publica um cartão fixo com atalhos diretos para o Painel Web (`Abrir painel`, `Pilotos`, `Apreensões`, `Relatórios`).
- **Arquitetura Modular com Hot-Reload (`/cog`):** cogs carregados dinamicamente, permissões administrativas endurecidas (`default_permissions=administrator`) e suporte transparente a **SQLite** (local) e **PostgreSQL Async (`asyncpg`)** (produção).

---

## Stack & Arquitetura

- **Linguagem:** Python `3.11+`
- **Discord:** `discord.py >= 2.7.0` (Slash Commands + Components V2 + DynamicItems persistentes)
- **Banco de Dados:** SQLAlchemy `2.0` Async (`aiosqlite` para desenvolvimento local / `asyncpg` para PostgreSQL em produção)
- **Testes:** `pytest` + `pytest-asyncio`

```text
gar-bot/
├── bot.py                        # Entrypoint do bot, sync de comandos e status dinâmico
├── config.py                     # Leitura do .env e normalização de DATABASE_URL
├── core/                         # UI Components V2, permissões, apelidos, timezone e logging
├── cogs/
│   ├── admin_cogs.py             # Hot-reload e ressincronização de módulos (/cog)
│   ├── configuracao.py           # /config, /config-qru, /config-veiculo, /painel-dashboard...
│   ├── boas_vindas/              # Mensagem de entrada automática (on_member_join)
│   ├── membros/                  # Registro, aprovação, auditoria, sincronização e importação
│   └── apreensoes/               # Boletins, modal, autocomplete e anulação
├── database/
│   ├── engine.py                 # Engine async, migrações idempotentes e seed inicial
│   ├── models.py                 # Modelos ORM (Membros, Apreensões, Veículos, QRUs, Config)
│   ├── data/                     # Catálogos padrão (crimes e veículos)
│   └── repositories/             # Camada de acesso a dados + motor local de veículos
├── assets/                       # Brasão, banners e faixa oficial
├── docs/                         # Guia de configuração do servidor e guia de cogs
└── tests/                        # Suíte de testes automatizados
```

---

## Principais Comandos Slash

| Comando | Acesso | Função |
| --- | --- | --- |
| `/apreensao-registrar` | Efetivo G.A.R | Registra ocorrência com autocomplete em tempo real de veículos, crimes e apoio |
| `/painel-registro` | ADM | Publica o painel fixo de registro e atualização cadastral |
| `/painel-apreensao` | ADM | Publica o painel fixo para registro de apreensões |
| `/painel-dashboard` | ADM | Publica o cartão fixo com atalhos para o Painel Web |
| `/config canais` / `ver` / `visual` | ADM | Configura canais oficiais, cargo base, cargo ADM e identidade visual |
| `/config-patente` / `config-cargo` | ADM | Gerencia patentes, cargos internos e vínculos com cargos do Discord |
| `/config-qru` / `config-apoio` / `config-veiculo` | ADM | Gerencia crimes, grupamentos de apoio e catálogo de veículos (suporta lote) |
| `/membro editar` / `ficha` / `sincronizar` / `importar` / `remover` | ADM | Gestão completa do efetivo, auditoria e importação em lote |
| `/configurar-entrada` / `/testar-entrada` | ADM | Configura e testa o cartão de boas-vindas |
| `/apreensao-anular` | ADM | Anula um boletim mantendo rastreabilidade no histórico |
| `/cog listar` / `recarregar` / `sincronizar` | ADM | Gerencia módulos do bot sem reiniciar |

---

## Como Executar Localmente

### 1. Pré-requisitos
- Python `3.11+`
- Aplicação criada no [Discord Developer Portal](https://discord.com/developers/applications) com **Server Members Intent** ativado em *Bot → Privileged Gateway Intents*.

### 2. Instalação e configuração
```bash
git clone https://github.com/ronizada/gar-bot.git
cd gar-bot

python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
```

Edite o arquivo `.env` e preencha no mínimo `DISCORD_TOKEN`:

```env
DISCORD_TOKEN=SEU_TOKEN_AQUI
DATABASE_URL=sqlite+aiosqlite:///./gar_bot.db
DASHBOARD_URL=https://seu-painel.discloud.dev
DEV_GUILD_ID=
LOG_LEVEL=INFO
```

### 3. Iniciar o bot
```bash
python bot.py
```
*(No Windows, também é possível iniciar direto com `iniciar_bot.bat`.)*

### 4. Rodar os testes
```bash
pytest -v
```

---

## Deploy em Produção (PostgreSQL + Discloud)

O bot já converte automaticamente strings `postgres://` e `postgresql://` para `postgresql+asyncpg://`.

1. Provisione um banco **PostgreSQL** (na Discloud, Supabase, Neon ou VPS).
2. Renomeie `discloud.config.example` para `discloud.config`.
3. Configure as variáveis de ambiente no painel da host (`DISCORD_TOKEN`, `DATABASE_URL`, `DASHBOARD_URL`).
4. Para utilizar o painel web em conjunto, aponte o **[`gar-painel`](https://github.com/ronizada/gar-painel)** para a **mesma `DATABASE_URL`**.

Consulte também o passo a passo completo em [`docs/GUIA_CONFIGURACAO_SERVIDOR.md`](docs/GUIA_CONFIGURACAO_SERVIDOR.md).

---

## Privacidade & Dados

Este repositório público **não contém** tokens, credenciais, bancos de dados reais, IDs de servidores ou dados de integrantes. Todos os exemplos e testes utilizam exclusivamente registros fictícios.

## Licença

Distribuído sob a licença **MIT**. Consulte [`LICENSE`](LICENSE) para mais detalhes.
