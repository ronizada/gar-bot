from __future__ import annotations

import discord
from discord import app_commands


async def is_guild_admin(interaction: discord.Interaction) -> bool:
    """
    Verifica se o usuário é Administrador do servidor ou possui o Cargo de Comando/ADM
    configurado no banco de dados.
    """
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False

    member = interaction.user
    if member.guild_permissions.administrator or member.id == interaction.guild.owner_id:
        return True

    bot = interaction.client
    config_repo = getattr(bot, "config_repo", None)
    if config_repo is None:
        return False

    cfg = await config_repo.get_config(interaction.guild.id)
    if cfg.cargo_adm_id and any(role.id == cfg.cargo_adm_id for role in member.roles):
        return True
    return False


def admin_only():
    """Decorator para comandos slash restritos a Administradores ou Cargo de Comando."""

    async def predicate(interaction: discord.Interaction) -> bool:
        allowed = await is_guild_admin(interaction)
        if not allowed:
            raise app_commands.CheckFailure(
                "Apenas administradores ou o Comando da G.A.R podem usar este comando."
            )
        return True

    return app_commands.check(predicate)


async def is_member_admin(member: discord.Member, cargo_adm_id: int | None) -> bool:
    if member.guild_permissions.administrator or member.id == member.guild.owner_id:
        return True
    if cargo_adm_id and any(role.id == cargo_adm_id for role in member.roles):
        return True
    return False


async def is_gar_member(interaction: discord.Interaction) -> bool:
    """
    Verifica se o usuário faz parte do efetivo da G.A.R:
    - É Administrador / Dono / possui o cargo de Comando (cargo_adm), OU
    - Possui o cargo base da G.A.R (cargo_membro_gar), OU
    - Possui algum cargo interno ativo da G.A.R vinculado no servidor, OU
    - Possui cadastro ativo na tabela de membros do bot.
    """
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False

    if await is_guild_admin(interaction):
        return True

    member = interaction.user
    guild_id = interaction.guild.id
    role_ids = {role.id for role in member.roles}
    bot = interaction.client

    config_repo = getattr(bot, "config_repo", None)
    if config_repo is not None:
        cfg = await config_repo.get_config(guild_id)
        if cfg.cargo_membro_gar_id and cfg.cargo_membro_gar_id in role_ids:
            return True
        cargos = await config_repo.list_cargos_internos(guild_id, apenas_ativos=True)
        if any(c.role_id is not None and c.role_id in role_ids for c in cargos):
            return True

    membro_repo = getattr(bot, "membro_repo", None)
    if membro_repo is not None:
        membro_db = await membro_repo.get_membro(guild_id, member.id)
        if membro_db is not None and membro_db.ativo:
            return True

    return False


def gar_member_only():
    """Decorator para comandos operacionais restritos ao efetivo ativo da G.A.R."""

    async def predicate(interaction: discord.Interaction) -> bool:
        allowed = await is_gar_member(interaction)
        if not allowed:
            raise app_commands.CheckFailure(
                "Apenas integrantes ativos da G.A.R (com o cargo base ou cadastro oficial) podem usar este comando."
            )
        return True

    return app_commands.check(predicate)
