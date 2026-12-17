# Como Criar Novos Cogs (Módulos Plug-and-Play)

O **Bot GAR** usa autodescoberta de módulos dentro da pasta `cogs/` (implementada em `GarBot.discover_cogs()` no `bot.py`). Isso significa que você pode criar novas funcionalidades de forma totalmente isolada — sem alterar `bot.py` — e carregá-las **ao vivo** usando `/cog carregar`.

---

## 1. Como a Autodescoberta Funciona

O bot carrega automaticamente tudo o que estiver diretamente em `cogs/` seguindo duas convenções (ignorando qualquer nome iniciado com `_`):

1. **Arquivo único (módulos simples):** `cogs/ausencia.py` → carregado como extensão `cogs.ausencia`.
2. **Pasta/pacote (módulos maiores com views, modais e serviços):** `cogs/cursos/__init__.py` → carregado como extensão `cogs.cursos`.

Em ambos os casos, o requisito obrigatório é exportar a corrotina:

```python
async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MeuNovoCog(bot))
```

---

## 2. O Que a Base Já Entrega Pronta para o Seu Cog

Dentro de qualquer Cog, `self.bot` já disponibiliza os serviços compartilhados:

- `self.bot.config_repo` (`ConfigRepository`): canais, cargos, identidade visual (`cor_hex`, `logo_url`, `banner_url`) e listas configuráveis.
- `self.bot.membro_repo` (`MembroRepository`): membros cadastrados, solicitações e histórico de cargos.
- `self.bot.apreensao_repo` (`ApreensaoRepository`): registros de apreensões e estatísticas semanais.
- `self.bot.db` (`DatabaseManager`): gerenciador assíncrono SQLAlchemy para criar sessões (`async with self.bot.db.session() as session:`).
- `self.bot.mark_internal_member_update(member_id)`: marque o ID de um membro antes de alterar apelido/cargos pelo seu cog para evitar falsos alertas de edição manual.

E os utilitários em `core/`:
- `core.permissions.admin_only`: decorator para comandos restritos a Administradores ou ao Cargo de Comando (`cargo_adm_id`).
- `core.ui`: helpers **Components V2** (`create_container`, `add_header`, `add_divider`, `add_banner`, `add_footer`, `build_notice_view`, `build_labeled_select`) já padronizados com a barrinha lateral branca `#FFFFFF`.
- `core.time_utils`: `now_utc()`, `now_brt()`, `format_brt()`, `format_discord_ts()`, `current_week_bounds()`.
- `core.nickname`: `format_nickname()` e `parse_nickname()`.

> **Tratamento de erros global:** qualquer `app_commands.CheckFailure` (como alguém sem permissão tentando usar um comando `@admin_only()`) ou erro inesperado já é capturado automaticamente pelo `bot.py` e respondido em Components V2 com a cor do servidor.

---

## 3. Exemplo 1 — Cog em Arquivo Único (`cogs/ausencia.py`)

Abaixo está um exemplo completo e pronto para usar de um módulo de **Aviso de Ausência**, usando `@admin_only()`, `build_notice_view` e `create_container`:

```python
from __future__ import annotations

import discord
from discord import app_commands, ui
from discord.ext import commands

from core.permissions import admin_only
from core.time_utils import format_discord_ts, now_utc
from core.ui import (
    add_divider,
    add_footer,
    add_header,
    build_notice_view,
    create_container,
)


class AusenciaCog(commands.Cog):
    """Módulo de registro e consulta de ausências de operadores da GAR."""

    ausencia_group = app_commands.Group(
        name="ausencia",
        description="Gerenciar avisos de ausência na GAR",
        guild_only=True,
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @ausencia_group.command(
        name="registrar",
        description="Registra um aviso de ausência no canal configurado",
    )
    @app_commands.describe(
        periodo="Período previsto (ex: 15/05 a 20/05)",
        motivo="Motivo resumido da ausência",
    )
    async def registrar(
        self,
        interaction: discord.Interaction,
        periodo: str,
        motivo: str,
    ) -> None:
        assert interaction.guild_id is not None
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]

        # Montando um cartão personalizado em Components V2 com barrinha branca (#FFFFFF ou cor do servidor)
        view = ui.LayoutView(timeout=None)
        container = create_container(cfg.cor_hex)
        add_header(
            container,
            title="Aviso de Ausência",
            subtitle=f"Registrado em {format_discord_ts(now_utc(), 'f')}",
            logo_url=cfg.logo_url,
        )
        add_divider(container)
        container.add_item(
            ui.TextDisplay(
                f"• **Operador:** {interaction.user.mention}\n"
                f"• **Período:** `{periodo.strip()}`\n"
                f"• **Motivo:** {motivo.strip()}"
            )
        )
        add_divider(container)
        add_footer(container, "Sistema GAR • Módulo de Ausências")
        view.add_item(container)

        await interaction.response.send_message(view=view)

    @ausencia_group.command(
        name="status",
        description="Verifica o status do módulo de ausências (ADM)",
    )
    @admin_only()
    async def status(self, interaction: discord.Interaction) -> None:
        assert interaction.guild_id is not None
        cfg = await self.bot.config_repo.get_config(interaction.guild_id)  # type: ignore[attr-defined]

        # Resposta rápida padronizada com build_notice_view
        view = build_notice_view(
            title="Módulo de Ausências Ativo",
            description=(
                "O cog `ausencia` está operacional e usando a identidade visual do servidor.\n"
                f"Cor ativa: `{cfg.cor_hex}`"
            ),
            footer="Restrito ao Comando/ADM da GAR",
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )
        await interaction.response.send_message(view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AusenciaCog(bot))
```

---

## 4. Exemplo 2 — Cog em Pasta/Pacote (`cogs/cursos/`)

Quando uma funcionalidade tiver painéis persistentes, modais e várias telas, organize-a como um pacote dentro de `cogs/`:

```text
cogs/
└── cursos/
    ├── __init__.py   # Exporta setup(bot) e registra Views persistentes (se houver)
    ├── cog.py        # Comandos slash (@app_commands) e lógica principal
    └── views.py      # LayoutViews, Botões e Modais em Components V2
```

Exemplo mínimo do `cogs/cursos/__init__.py`:

```python
from __future__ import annotations

from discord.ext import commands

from .cog import CursosCog
from .views import PainelCursosView


async def setup(bot: commands.Bot) -> None:
    # Se houver botões permanentes em canais fixos, registre a view persistente (timeout=None + custom_id fixo):
    bot.add_view(PainelCursosView(bot))
    await bot.add_cog(CursosCog(bot))
```

> **Dica sobre Views persistentes:** para que um botão continue funcionando após reiniciar o bot, a `ui.LayoutView` deve usar `timeout=None` e todo botão/select interativo precisa ter um `custom_id` fixo e único (ex.: `custom_id="gar:cursos:inscrever"`).

---

## 5. Carregando e Recarregando ao Vivo no Discord

Depois de salvar `cogs/ausencia.py` (ou a pasta `cogs/cursos/`), você **não precisa reiniciar o bot**:

1. Liste os módulos descobertos para confirmar que o bot enxergou o novo arquivo/pasta:
   ```text
   /cog listar
   ```
   O módulo aparecerá como `⚪ Descarregado`.
2. Carregue o módulo ao vivo (isso carrega o código e sincroniza os comandos `/` automaticamente):
   ```text
   /cog carregar nome:ausencia
   ```
3. Sempre que editar o código do seu cog, aplique a mudança sem derrubar o bot:
   ```text
   /cog recarregar nome:ausencia
   ```
4. Para desativar temporariamente um módulo:
   ```text
   /cog descarregar nome:ausencia
   ```
5. Se quiser forçar a ressincronização da árvore de comandos `/` no servidor:
   ```text
   /cog sincronizar
   ```

> Ao reiniciar o bot posteriormente, qualquer arquivo `.py` ou pasta com `__init__.py` em `cogs/` será carregado automaticamente na inicialização (`setup_hook`).

---

## 6. Se o Novo Cog Precisar de Tabelas no Banco

Se o novo módulo precisar persistir dados próprios:

1. Defina a tabela herdando de `Base` em `database/models.py`, usando:
   - `BigInteger` para IDs do Discord (`guild_id`, `discord_id`, `canal_id`, `mensagem_id`) — garante compatibilidade total entre **SQLite** e **PostgreSQL**.
   - `UTCDateTime` para colunas de data/hora — garante armazenamento sempre em UTC e retorno *timezone-aware*.
2. Crie um repositório dedicado em `database/repositories/` recebendo `DatabaseManager` no `__init__`, seguindo o mesmo padrão de `ConfigRepository`, `MembroRepository` e `ApreensaoRepository`.
3. Na inicialização, `DatabaseManager.init_db()` executa `Base.metadata.create_all`, criando automaticamente as novas tabelas sem afetar as existentes.

---

## 7. Checklist Rápido de Boas Práticas

- Use `guild_only=True` em grupos e comandos slash operacionais.
- Proteja comandos administrativos com `@admin_only()`.
- Responda confirmações/erros administrativos com `ephemeral=True` para manter os canais limpos.
- Busque sempre `cfg = await self.bot.config_repo.get_config(interaction.guild_id)` para respeitar `cfg.cor_hex` e `cfg.logo_url` nos cartões.
- Nunca ultrapasse **25 opções** em um `ui.Select` (limite da API do Discord).
- Use `core.time_utils` para todas as datas exibidas ao usuário (fuso `America/Sao_Paulo` / BRT).
