# Guia de Configuração — Bot G.A.R em Servidor Novo

> **Documento vivo (Fase de Testes):** mantenha este arquivo atualizado conforme novas funcionalidades ou comandos forem adicionados. Quando os testes terminarem, siga este roteiro na ordem exata para subir o bot no servidor oficial da G.A.R sem esquecer nenhuma permissão, canal ou vínculo de cargo.

---

## 1. Antes de Rodar o Primeiro Comando (Discord)

### 1.1 Convidar o Bot G.A.R
No [Discord Developer Portal](https://discord.com/developers/applications) (*OAuth2 → URL Generator*):
- **Scopes:** `bot` e `applications.commands`
- **Permissões do Bot:**
  - `Ver Canais`
  - `Enviar Mensagens`
  - `Anexar Arquivos`
  - `Inserir Links`
  - `Ler Histórico de Mensagens`
  - `Gerenciar Apelidos`
  - `Gerenciar Cargos`
  - `Ver Registro de Auditoria (View Audit Log)`
- **Privileged Gateway Intents** (*aba Bot*): garantir **`Server Members Intent`** ativado.
- **Identidade do perfil do bot** (arquivos prontos em `assets/`):
  - Avatar: `assets/icone_bot_gar.png` (`1024×1024`)
  - Faixa de perfil: `assets/faixa_perfil_bot_gar.png` (`1360×480` — aço titânio escovado)

### 1.2 Hierarquia de Cargos (Obrigatório)
Em **Configurações do Servidor → Cargos**, arraste o **cargo do Bot G.A.R para ACIMA** de todos os cargos que ele vai gerenciar:
- Cargo base da G.A.R (ex.: `@G.A.R` — entregue automaticamente a todo integrante registrado)
- Os 8 cargos internos (`@Piloto Probatório`, `@Piloto`, `@Piloto Oficial`, `@Piloto Sênior`, `@Piloto Veterano`, `@Coordenador`, `@Sub Comandante`, `@Comandante`)
- Quaisquer cargos de patente do batalhão que forem vinculados
- Eventual cargo automático de entrada (ex.: `@Visitante`)

> Se o cargo do bot ficar abaixo de qualquer um desses cargos, o Discord bloqueará automaticamente a entrega/remoção de cargos e alteração de apelidos.
>
> **Visibilidade dos comandos `/`:** todos os comandos administrativos (`/config*`, `/membro`, `/cog`, `/painel-*`, `/apreensao-anular`, `/configurar-entrada`, `/testar-entrada`) já nascem **ocultos** do menu `/` de membros comuns (`default_permissions=Administrador`). Se o cargo de Comando não tiver a permissão `Administrador` do servidor, libere os comandos para ele em **Configurações do Servidor → Integrações → Bot G.A.R**. Já o `/apreensao-registrar` e o botão **Registrar apreensão** exigem que o usuário seja integrante ativo da G.A.R (cargo base `@G.A.R`, cargo interno vinculado, cadastro ativo ou ADM).

### 1.3 Estrutura de Canais Recomendada
Crie os canais abaixo (garantindo que o **Bot G.A.R** tenha permissão de ver, enviar mensagens e anexar arquivos nos canais privados):

| Canal | Visibilidade | Função |
|---|---|---|
| `#entrada` | Aberto | Recebe a caixinha automática de boas-vindas com banner e link para o registro |
| `#registro` | Aberto | Recebe o painel fixo `/painel-registro` (**Novo registro** e **Atualizar**) |
| `#config` | Privado (Comando) | Canal para executar comandos administrativos (`/config`, `/membro`, `/cog`) |
| `#aprovacao-comando` | Privado (Comando) | Recebe os cartões de solicitação para o Comando aprovar ou recusar |
| `#painel-apreensao` | Privado (Efetivo G.A.R) | Recebe o painel fixo `/painel-apreensao` (**Registrar apreensão**) |
| `#registros-apreensao` | Privado (Efetivo G.A.R) | Recebe os cartões numerados de cada apreensão (`#0001`, `#0002`...) |
| `#logs-gar` | Privado (Comando) | Recebe alertas de alteração manual, remoções (`/membro remover`) e saídas do servidor |

> Os relatórios operacionais, gráficos, ranking e exportação em PDF/PNG ficam centralizados no **Dashboard Web da G.A.R.** (`iniciar_dashboard.bat`, porta `8000`), conectado ao mesmo banco de dados do bot.

---

## 2. Passo a Passo de Configuração (Ordem Exata)

### Passo 1 — Canais e Cargo Base da G.A.R *(rodar no `#config`)*
```text
/config canais
  canal_apreensoes:#registros-apreensao
  canal_aprovacoes:#aprovacao-comando
  canal_logs:#logs-gar
  cargo_adm:@Comandante
  cargo_membro_gar:@G.A.R
```
> O parâmetro **`cargo_membro_gar`** é o **cargo base** da G.A.R: todo integrante aprovado no registro recebe automaticamente esse cargo base **além** do cargo interno selecionado (e da patente, se vinculada).

Confira o resumo com:
```text
/config ver
```
*(Opcional)* A barra lateral já vem branca (`#FFFFFF`) e o brasão + banner cinza titânio locais (`assets/logo_gar.png` e `assets/banner_gar.png`) já vêm ativos por padrão. Só use `/config visual` se quiser trocar a cor ou usar URLs externas.

---

### Passo 2 — Vincular os 8 Cargos Internos da G.A.R *(rodar no `#config`)*
Os 8 cargos oficiais já nascem pré-cadastrados em ordem hierárquica (de `Piloto Probatório` até `Comandante`). Vincule cada um ao cargo real do servidor:

```text
/config-cargo editar cargo:Piloto Probatório cargo_discord:@Piloto Probatório
/config-cargo editar cargo:Piloto            cargo_discord:@Piloto
/config-cargo editar cargo:Piloto Oficial    cargo_discord:@Piloto Oficial
/config-cargo editar cargo:Piloto Sênior     cargo_discord:@Piloto Senior
/config-cargo editar cargo:Piloto Veterano   cargo_discord:@Piloto Veterano
/config-cargo editar cargo:Coordenador       cargo_discord:@Coordenador
/config-cargo editar cargo:Sub Comandante    cargo_discord:@Sub Comandante
/config-cargo editar cargo:Comandante        cargo_discord:@Comandante
```
Confirme os 8 vínculos com:
```text
/config-cargo listar
```

---

### Passo 3 — Revisar Patentes do Batalhão *(rodar no `#config`)*
As 9 patentes padrão já nascem configuradas na ordem correta:
`Rec.` (Recruta), `Sd.` (Soldado), `Cb.` (Cabo), `3ºSgt.`, `2ºSgt.`, `1ºSgt.`, `SubTen.`, `Ten.`, `Cap.`.

- Para conferir: `/config-patente listar`
- **Se o servidor tiver cargos individuais por patente**, vincule cada uma:
  ```text
  /config-patente editar patente:Soldado cargo_discord:@Soldado
  ```
  *(Se não tiver cargos por patente, deixe sem `cargo_discord` — a sigla continua sendo aplicada no apelido `<Sigla> <Nome> | <ID>`.)*
- Para adicionar, renomear ou desativar patentes: `/config-patente adicionar`, `/config-patente editar`, `/config-patente remover`.

---

### Passo 4 — Revisar Lista Oficial de Crimes (QRU), Veículos e Apoios *(rodar no `#config`)*
- **Tipos de QRU / Crimes** *(sem limite de 25; já nascem **88 crimes oficiais** da cidade sem aeronaves, com `Outro` sempre por último — no `/apreensao-registrar` o piloto busca por autocomplete, e no botão `/painel-apreensao` o campo de crime funciona como pesquisa que filtra os resultados na hora)*:
  - `/config-qru listar [busca]`
  - `/config-qru adicionar` *(sem preencher `nome`, abre uma janela multilinha no Discord para cadastrar 1 ou vários crimes de uma vez — ou informe `nome:<Crime 1, Crime 2>` direto)*
  - `/config-qru editar qru:<selecionar> novo_nome:<Novo nome>`
  - `/config-qru remover qru:<selecionar>` *(desativa do formulário sem perder histórico)*
- **Catálogo de Veículos** *(já nascem **599 modelos civis** pré-cadastrados: 106 da cidade + 493 nativos GTA V, sem aeronaves/militares)*:
  - `/config-veiculo listar [busca]`
  - `/config-veiculo adicionar` *(vazio abre janela multilinha em lote)*
  - `/config-veiculo editar` e `/config-veiculo remover`
- **Grupamentos de Apoio** *(já vêm os 5 oficiais em ordem alfabética: `COTE`, `GIC`, `GRAER`, `GTM`, `RPM`)*:
  - Conferir com `/config-apoio listar`
  - Ajustar se necessário com `/config-apoio adicionar | editar | remover`.

---

### Passo 5 — Publicar os Painéis Fixos
1. Vá ao canal **`#registro`** e rode:
   ```text
   /painel-registro
   ```
   > Publica o painel fixo com **Novo registro** e **Atualizar** e já vincula automaticamente o `#registro` nas boas-vindas.
2. Vá ao canal **`#painel-apreensao`** e rode:
   ```text
   /painel-apreensao
   ```
   > Publica o painel fixo com o botão **Registrar apreensão**.

---

### Passo 6 — Configurar e Testar Boas-Vindas *(rodar no `#config`)*
```text
/configurar-entrada
  canal_entrada:#entrada
  canal_registro:#registro
  mostrar_banner:True
```
*(Opcional: informe `cargo_auto:@Visitante` se quiser entregar um cargo automático de entrada, ou `mensagem:...` com `{membro}`, `{nome}`, `{servidor}`, `{registro}`, `{total}`.)*

Teste a caixinha ao vivo no `#entrada`:
```text
/testar-entrada
```
Depois de conferir o visual e o botão **Ir para registro**, apague a mensagem de prévia no `#entrada`.

---

### Passo 7 — Importar Efetivo Existente *(opcional — apenas se o servidor já tiver membros)*
Se o servidor já possui pilotos no padrão `SD. Nome | ID` com o cargo base `@G.A.R` e/ou cargos internos:
```text
/membro importar
  canal_registros:#registro-antigo
```
- O bot varre todos os integrantes com o **cargo base / cargos internos da G.A.R**, detecta **QRA + Passaporte + Patente** direto do apelido (sem precisar de cargos de patente!) e, se `canal_registros` for informado, cruza com as mensagens antigas (`Nome:`, `Patente:`, `ID:`) para recuperar nomes/IDs cortados em 32 caracteres.
- Abre uma prévia paginada onde você pode clicar em **`Importar todos (N)`** com 1 clique ou selecionar integrantes específicos no menu.
- Os poucos que estiverem com apelido fora do padrão são listados no final para cadastro rápido via `/membro editar`.

---

## 3. Validação Rápida Pós-Configuração (2 minutos)

- [ ] `/config ver` mostra todos os 3 canais, os 2 cargos base (`Cargo base da G.A.R`) e `Padrão oficial (G.A.R)`.
- [ ] `/config-cargo listar` mostra os 8 cargos internos vinculados com `<@&cargo>`.
- [ ] `/painel-registro` publicado em `#registro` e `/painel-apreensao` publicado em `#painel-apreensao`.
- [ ] `/testar-entrada` publicou a caixinha de boas-vindas em `#entrada` marcando `#registro` + botão **Ir para registro** + banner.
- [ ] Teste real de **Novo registro** em uma conta não-dona: aprovação entregou `@Membro` + cargo interno + apelido `<Sigla> <Nome> | <ID>`.
- [ ] Teste real de apreensão (com foto, sem foto e selecionando **`Outro`** → **Informar crime**) publicou em `#registros-apreensao`; depois anule o registro de teste com `/apreensao-anular`.
- [ ] Dashboard Web (`iniciar_dashboard.bat` → `http://127.0.0.1:8000`) exibe os pilotos com avatar do Discord, apreensões e gera/exporta relatórios em PDF/PNG.
- [ ] `/cog listar` mostra todos os 5 módulos ativos (`admin_cogs`, `apreensoes`, `boas_vindas`, `configuracao`, `membros`).

---

## 4. Referência Rápida de Comandos (Dia a Dia do Comando)

### Membros e Efetivo
| Comando | Uso |
|---|---|
| `/membro ficha usuario:@alguem` | Consulta a ficha oficial, apelido atual e status de sincronia |
| `/membro editar usuario:@alguem ...` | Cadastra ou atualiza diretamente (sem fila de aprovação) e sincroniza Discord |
| `/membro sincronizar [usuario]` | Reaplica apelido oficial e cargos em 1 integrante ou em todo o efetivo ativo |
| `/membro remover usuario:@alguem [motivo]` | Desativa cadastro (preservando histórico), remove cargos da G.A.R, limpa apelido e registra log em `#logs-gar` |

### Apreensões e Dashboard Web
| Comando / Ferramenta | Uso |
|---|---|
| `/apreensao-registrar` | Registra apreensão com **autocomplete em tempo real** nos ~600 veículos cadastrados (cidade + GTA V) e QRUs |
| `/config-veiculo listar \| adicionar \| editar \| remover` | Gerencia o catálogo de veículos (vazio em `adicionar` abre janela multilinha em lote) |
| `/apreensao-anular numero:<N> motivo:<texto>` | Anula um registro pelo número, retira das estatísticas e marca o cartão como `ANULADO` |
| `iniciar_dashboard.bat` (`http://127.0.0.1:8000`) | Abre o **Dashboard Web G.A.R.** (Visão Geral, Pilotos + Perfil, Apreensões e Relatórios PDF/PNG + Salvos) |

### Entrada e Manutenção
| Comando | Uso |
|---|---|
| `/configurar-entrada` | Sem parâmetros exibe a config atual; com parâmetros altera canal, registro, cargo automático, mensagem, banner ou liga/desliga (`ativo`) |
| `/testar-entrada [aqui:True]` | Envia uma prévia real da caixinha de boas-vindas |
| `/cog listar \| carregar \| recarregar \| descarregar \| sincronizar` | Gerencia módulos do bot e sincronização de comandos slash |

---

## 5. Deploy na Discloud (Plano A: PostgreSQL + Bot + Site `seu-painel.discloud.dev`)

### 5.1 Gerar os 2 pacotes `.zip` prontos
Execute `empacotar_discloud.bat` (ou `.venv\Scripts\python.exe empacotar_discloud.py`). Serão gerados dois arquivos em `deploy_discloud\`:
1. **`deploy_discloud/bot-gar-discloud.zip`** (`TYPE=bot`, `MAIN=bot.py`, `RAM=512`)
2. **`deploy_discloud/site-painel-discloud.zip`** (`TYPE=site`, `ID=seu-subdominio`, `MAIN=web_server.py`, `RAM=512`, já contendo `dashboard/dist/` compilado)

### 5.2 Ordem exata para subir na Discloud
1. **Criar / copiar a URL do PostgreSQL** (Discloud Postgres, Supabase, Neon ou Railway):
   - Copie a string de conexão (`postgres://...` ou `postgresql://...`). O bot e o site convertem automaticamente para `postgresql+asyncpg://` e tratam `?sslmode=require` sem erro.
2. **Subir o App 1 — Bot (`bot-gar-discloud.zip`):**
   - Faça upload de `deploy_discloud/bot-gar-discloud.zip` na Discloud.
   - Nas **Variáveis de Ambiente (Env)** do app do Bot, adicione:
     - `DISCORD_TOKEN` = token do bot oficial
     - `DATABASE_URL` = URL completa do PostgreSQL
     - `DEV_GUILD_ID` = ID do servidor oficial da G.A.R *(sincroniza os comandos `/` na hora; ou deixe vazio para sincronização global)*
     - `LOG_LEVEL` = `INFO`
   - Inicie o bot: ele cria automaticamente todas as tabelas no PostgreSQL e popula patentes, 8 cargos internos, 89 crimes, 5 apoios e 599 veículos.
3. **Subir o App 2 — Site Dashboard (`site-painel-discloud.zip`):**
   - Faça upload de `deploy_discloud/site-painel-discloud.zip` na Discloud (o `discloud.config` já vai com `ID=seu-subdominio` e `TYPE=site`, vinculando automaticamente ao subdomínio `https://seu-painel.discloud.dev`).
   - Nas **Variáveis de Ambiente (Env)** do app do Site, adicione as **mesmas** variáveis:
     - `DISCORD_TOKEN` = mesmo token do bot oficial *(para carregar avatares, apelidos e fotos das apreensões)*
     - `DATABASE_URL` = **mesma** URL do PostgreSQL
     - `DEV_GUILD_ID` = mesmo ID do servidor oficial da G.A.R
     - `LOG_LEVEL` = `INFO`
   - Inicie o site e teste `https://seu-painel.discloud.dev/health` (deve responder `{"ok":true,"service":"gar-dashboard"}`) e `https://seu-painel.discloud.dev`.

> **Segurança:** nunca inclua `.env` ou `gar_bot.db` dentro do `.zip` — o script `empacotar_discloud.py` já bloqueia ambos automaticamente. Sempre que atualizar o bot ou o visual do site no futuro, basta rodar `empacotar_discloud.bat` e fazer commit/re-upload do `.zip` correspondente.
