from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from config import DEFAULT_ACCENT_HEX, Settings, load_settings
from core.logging_utils import (
    configure_tactical_logging,
    print_ready_summary,
    print_startup_banner,
)
from core.time_utils import current_week_bounds
from core.ui import build_notice_view
from database.engine import DatabaseManager
from database.models import Apreensao, Membro
from database.repositories.apreensao_repo import ApreensaoRepository
from database.repositories.config_repo import ConfigRepository
from database.repositories.membro_repo import MembroRepository
from database.repositories.veiculo_repo import VeiculoRepository

logger = logging.getLogger("gar_bot")
logger_boot = logging.getLogger("gar_bot.boot")
logger_db = logging.getLogger("gar_bot.db")
logger_cogs = logging.getLogger("gar_bot.cogs")
logger_slash = logging.getLogger("gar_bot.slash")
logger_status = logging.getLogger("gar_bot.status")


def _mask_database_url(url: str) -> str:
    """Oculta credenciais da URL do banco ao exibir no log."""
    try:
        parsed = urlsplit(url)
        if parsed.password is not None:
            host = parsed.hostname or ""
            if parsed.port:
                host = f"{host}:{parsed.port}"
            user = parsed.username or ""
            netloc = f"{user}:***@{host}" if user else f"***@{host}"
            return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return url


def _configure_logging(level_name: str) -> bool:
    return configure_tactical_logging(level_name)


class GarBot(commands.Bot):
    """Bot oficial do Grupamento GAR (Discord.py 2.x + Components V2)."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            status=discord.Status.online,
            activity=discord.CustomActivity(name="G.A.R · 1º BPM · Sistema Operacional"),
        )

        self.settings = settings
        self.db = DatabaseManager(settings.database_url)
        self.config_repo = ConfigRepository(self.db)
        self.apreensao_repo = ApreensaoRepository(self.db)
        self.membro_repo = MembroRepository(self.db)
        self.veiculo_repo = VeiculoRepository(self.db)

        self._internal_member_updates: dict[int, float] = {}
        self._presence_index: int = 0
        self._presence_loop = tasks.loop(minutes=2)(self._rotate_presence)
        self._synced_commands_count: int = 0
        self._sync_scope_label: str = "global"
        self._use_color: bool = True
        self._ready_printed: bool = False

    # ---------- Status dinâmico (rotação ao vivo com o banco) ----------

    @staticmethod
    def build_presence_messages(pilotos_ativos: int, apreensoes_semana: int) -> list[str]:
        pilotos_txt = (
            f"Organizando {pilotos_ativos} {'piloto ativo' if pilotos_ativos == 1 else 'pilotos ativos'} da G.A.R"
            if pilotos_ativos > 0
            else "Organizando o efetivo da G.A.R"
        )
        apreensoes_txt = (
            f"{apreensoes_semana} {'apreensão registrada' if apreensoes_semana == 1 else 'apreensões registradas'} na semana"
            if apreensoes_semana > 0
            else "Monitorando ocorrências · G.A.R 1º BPM"
        )
        return [
            "G.A.R · 1º BPM · Sistema Operacional",
            pilotos_txt,
            apreensoes_txt,
            "Painel operacional · 1º BPM",
        ]

    async def _fetch_live_presence_stats(self) -> tuple[int, int]:
        guild_ids = [g.id for g in self.guilds]
        if not guild_ids and self.settings.dev_guild_id is not None:
            guild_ids = [self.settings.dev_guild_id]
        if not guild_ids:
            return 0, 0

        week_start, week_end = current_week_bounds()
        async with self.db.session() as session:
            pilotos = await session.scalar(
                select(func.count(Membro.id)).where(
                    Membro.guild_id.in_(guild_ids),
                    Membro.ativo.is_(True),
                )
            )
            apreensoes = await session.scalar(
                select(func.count(Apreensao.id)).where(
                    Apreensao.guild_id.in_(guild_ids),
                    Apreensao.status == "ativa",
                    Apreensao.criado_em >= week_start,
                    Apreensao.criado_em < week_end,
                )
            )
        return int(pilotos or 0), int(apreensoes or 0)

    async def _rotate_presence(self) -> None:
        try:
            pilotos_ativos, apreensoes_semana = await self._fetch_live_presence_stats()
            messages = self.build_presence_messages(pilotos_ativos, apreensoes_semana)
            text = messages[self._presence_index % len(messages)]
            self._presence_index = (self._presence_index + 1) % len(messages)
            await self.change_presence(
                status=discord.Status.online,
                activity=discord.CustomActivity(name=text),
            )
            logger_status.info("Atividade ativa -> %s", text)
        except Exception:
            logger_status.warning("Falha ao atualizar status dinâmico do bot.", exc_info=True)

    # ---------- Controle de alterações internas de membros ----------

    def _prune_internal_member_updates(self, now: float) -> None:
        expired = [
            uid for uid, expires_at in self._internal_member_updates.items() if expires_at <= now
        ]
        for uid in expired:
            self._internal_member_updates.pop(uid, None)

    def mark_internal_member_update(self, member_id: int, ttl: float = 12.0) -> None:
        now = time.monotonic()
        self._prune_internal_member_updates(now)
        self._internal_member_updates[member_id] = now + ttl

    def is_internal_member_update(self, member_id: int) -> bool:
        now = time.monotonic()
        self._prune_internal_member_updates(now)
        return member_id in self._internal_member_updates

    # ---------- Descoberta dinâmica de cogs e sincronização ----------

    def discover_cogs(self) -> list[str]:
        cogs_dir = Path(__file__).parent / "cogs"
        if not cogs_dir.exists() or not cogs_dir.is_dir():
            return []

        discovered: set[str] = set()
        for entry in cogs_dir.iterdir():
            if entry.name.startswith("_"):
                continue
            if entry.is_file() and entry.suffix == ".py":
                discovered.add(f"cogs.{entry.stem}")
            elif entry.is_dir() and (entry / "__init__.py").is_file():
                discovered.add(f"cogs.{entry.name}")

        return sorted(discovered)

    async def sync_commands(self, guild: Optional[discord.Guild] = None) -> int:
        if guild is not None:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            return len(synced)

        if self.settings.dev_guild_id is not None:
            dev_guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=dev_guild)
            synced = await self.tree.sync(guild=dev_guild)
            return len(synced)

        synced = await self.tree.sync()
        return len(synced)

    # ---------- Handler global de erros de comandos slash ----------

    async def _on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        original = error.original if isinstance(error, app_commands.CommandInvokeError) else error

        accent_hex = DEFAULT_ACCENT_HEX
        if interaction.guild_id is not None:
            try:
                cfg = await self.config_repo.get_config(interaction.guild_id)
                accent_hex = cfg.cor_hex
            except Exception:
                pass

        if isinstance(error, app_commands.CheckFailure):
            title = "Acesso negado"
            description = (
                str(error)
                or "Você não tem permissão para executar este comando."
            )
        elif isinstance(error, app_commands.CommandOnCooldown):
            title = "Aguarde um instante"
            description = f"Este comando está em recarga. Tente novamente em **{error.retry_after:.1f}s**."
        else:
            cmd_name = interaction.command.qualified_name if interaction.command else "desconhecido"
            logger_slash.exception(
                "Erro ao executar /%s (por %s)",
                cmd_name,
                interaction.user,
                exc_info=original,
            )
            title = "Erro interno"
            description = (
                "Ocorreu um erro inesperado ao processar sua solicitação. "
                "Tente novamente ou informe o Comando da G.A.R."
            )

        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM",
            title=title,
            description=description,
            accent_hex=accent_hex,
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(view=view, ephemeral=True)
            else:
                await interaction.response.send_message(view=view, ephemeral=True)
        except discord.HTTPException:
            logger.warning("Não foi possível enviar mensagem de erro para a interação %s.", interaction.id)

    # ---------- Ciclo de vida ----------

    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ) -> None:
        channel_name = getattr(interaction.channel, "name", None)
        onde = f"#{channel_name}" if channel_name else "DM"
        logger_slash.info(
            "/%s executado por %s (%s)",
            command.qualified_name,
            interaction.user.display_name,
            onde,
        )

    async def setup_hook(self) -> None:
        await self.db.init_db()
        logger_db.info("Banco inicializado (%s)", _mask_database_url(self.settings.database_url))

        for ext in self.discover_cogs():
            try:
                await self.load_extension(ext)
                logger_cogs.info("Módulo carregado: %s", ext.removeprefix("cogs."))
            except Exception:
                logger_cogs.exception("Falha ao carregar o módulo: %s", ext)

        self.tree.on_error = self._on_app_command_error

        try:
            synced_count = await self.sync_commands()
            scope = (
                f"guild dev {self.settings.dev_guild_id}"
                if self.settings.dev_guild_id
                else "escopo global"
            )
            self._synced_commands_count = synced_count
            self._sync_scope_label = scope
            logger_slash.info("%d comando(s) sincronizado(s) (%s)", synced_count, scope)
        except Exception:
            logger_slash.exception("Erro ao sincronizar comandos slash na inicialização.")

    async def on_ready(self) -> None:
        for guild in self.guilds:
            try:
                await self.db.ensure_guild_seeded(guild.id)
            except Exception:
                logger_db.exception(
                    "Falha ao garantir seed inicial para %s (%s).",
                    guild.name,
                    guild.id,
                )

        if not self._presence_loop.is_running():
            self._presence_loop.start()

        pilotos_ativos, apreensoes_semana = await self._fetch_live_presence_stats()
        if not self._ready_printed:
            self._ready_printed = True
            print_ready_summary(
                bot_tag=str(self.user),
                bot_id=self.user.id if self.user else None,
                guild_count=len(self.guilds),
                cogs=sorted(self.extensions.keys()),
                synced_commands=self._synced_commands_count,
                sync_scope=self._sync_scope_label,
                database_url=_mask_database_url(self.settings.database_url),
                pilotos_ativos=pilotos_ativos,
                apreensoes_semana=apreensoes_semana,
                use_color=self._use_color,
            )
        else:
            logger_boot.info("Reconexão concluída como %s (%d servidor(es)).", self.user, len(self.guilds))

    async def on_guild_join(self, guild: discord.Guild) -> None:
        try:
            await self.db.ensure_guild_seeded(guild.id)
            logger_boot.info("Novo servidor conectado e inicializado: %s (%s)", guild.name, guild.id)
        except Exception:
            logger_db.exception("Erro ao inicializar banco para novo servidor %s (%s).", guild.name, guild.id)

    async def close(self) -> None:
        if self._presence_loop.is_running():
            self._presence_loop.cancel()
        try:
            await super().close()
        finally:
            await self.db.close()


def main() -> None:
    settings = load_settings()
    use_color = _configure_logging(settings.log_level)
    print_startup_banner(use_color=use_color)

    if not settings.discord_token or settings.discord_token == "SEU_TOKEN_AQUI":
        print(
            "\n[ERRO] DISCORD_TOKEN não configurado!\n"
            "Para iniciar o Bot GAR:\n"
            "  1. Copie o arquivo '.env.example' para '.env' na raiz do projeto.\n"
            "  2. Preencha a variável DISCORD_TOKEN com o token do seu bot no Discord Developer Portal.\n"
            "  3. Execute novamente: python bot.py\n",
            file=sys.stderr,
        )
        sys.exit(1)

    bot = GarBot(settings)
    bot._use_color = use_color
    bot.run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
