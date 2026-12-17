from __future__ import annotations

import pytest

from bot import GarBot
from config import Settings


@pytest.mark.asyncio
async def test_gar_bot_discovers_loads_and_reloads_all_cogs() -> None:
    settings = Settings(
        discord_token="dummy",
        database_url="sqlite+aiosqlite:///:memory:",
        dev_guild_id=None,
        log_level="WARNING",
    )
    bot = GarBot(settings)
    try:
        await bot.db.init_db()
        discovered = bot.discover_cogs()
        assert discovered == [
            "cogs.admin_cogs",
            "cogs.apreensoes",
            "cogs.boas_vindas",
            "cogs.configuracao",
            "cogs.membros",
        ]

        for ext in discovered:
            await bot.load_extension(ext)

        assert sorted(bot.extensions.keys()) == discovered

        command_names = sorted(cmd.name for cmd in bot.tree.get_commands())
        expected_commands = sorted(
            [
                "cog",
                "config",
                "config-qru",
                "config-apoio",
                "config-patente",
                "config-cargo",
                "config-veiculo",
                "painel-apreensao",
                "painel-dashboard",
                "apreensao-registrar",
                "apreensao-anular",
                "painel-registro",
                "membro",
                "configurar-entrada",
                "testar-entrada",
            ]
        )
        assert command_names == expected_commands

        # Todos os comandos/grupos ADM devem ficar ocultos no menu "/" para membros comuns
        for cmd in bot.tree.get_commands():
            if cmd.name == "apreensao-registrar":
                assert cmd.default_permissions is None
            else:
                assert cmd.default_permissions is not None, f"{cmd.name} sem default_permissions"
                assert cmd.default_permissions.administrator is True, f"{cmd.name} não exige administrator"

        # Valida hot-reload em todos os módulos operacionais
        for ext in (
            "cogs.apreensoes",
            "cogs.boas_vindas",
            "cogs.membros",
            "cogs.configuracao",
        ):
            await bot.reload_extension(ext)

        # Valida consulta real ao banco para o status dinâmico (sem erros de coluna)
        live_pilotos, live_apreensoes = await bot._fetch_live_presence_stats()
        assert (live_pilotos, live_apreensoes) == (0, 0)

        # Valida mensagens de status dinâmico (singular, plural e zero)
        assert GarBot.build_presence_messages(1, 1) == [
            "G.A.R · 1º BPM · Sistema Operacional",
            "Organizando 1 piloto ativo da G.A.R",
            "1 apreensão registrada na semana",
            "Painel operacional · 1º BPM",
        ]
        assert GarBot.build_presence_messages(28, 14) == [
            "G.A.R · 1º BPM · Sistema Operacional",
            "Organizando 28 pilotos ativos da G.A.R",
            "14 apreensões registradas na semana",
            "Painel operacional · 1º BPM",
        ]
        assert GarBot.build_presence_messages(0, 0) == [
            "G.A.R · 1º BPM · Sistema Operacional",
            "Organizando o efetivo da G.A.R",
            "Monitorando ocorrências · G.A.R 1º BPM",
            "Painel operacional · 1º BPM",
        ]
    finally:
        await bot.close()
