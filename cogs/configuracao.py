from __future__ import annotations

import re
from typing import Optional

import discord
from discord import app_commands, ui
from discord.ext import commands

from config import DEFAULT_DASHBOARD_URL, parse_hex_color
from core.permissions import admin_only
from core.ui import (
    DEFAULT_BANNER_PATH,
    DEFAULT_DASHBOARD_BANNER_FILENAME,
    DEFAULT_DASHBOARD_BANNER_PATH,
    DEFAULT_LOGO_PATH,
    build_dashboard_panel_view,
    build_notice_view,
    resolve_visual_assets,
)
from database.repositories.config_repo import MAX_SELECT_OPTIONS


def _format_asset_status(url: Optional[str], default_path) -> str:
    if url:
        return "`Personalizado (URL)`"
    if default_path.is_file():
        return "`Padrão oficial (G.A.R)`"
    return "*Não definido*"


def _format_qru_batch_summary(res: dict) -> str:
    lines: list[str] = []
    if res["adicionados"]:
        itens = ", ".join(f"`{n}`" for n in res["adicionados"])
        lines.append(f"**Adicionados ({len(res['adicionados'])})**\n{itens}")
    if res["reativados"]:
        itens = ", ".join(f"`{n}`" for n in res["reativados"])
        lines.append(f"**Reativados ({len(res['reativados'])})**\n{itens}")
    if res["ja_ativos"]:
        itens = ", ".join(f"`{n}`" for n in res["ja_ativos"])
        lines.append(f"**Já ativos ({len(res['ja_ativos'])})**\n{itens}")
    if res.get("limite"):
        lines.append(
            f"-# Total ativo no formulário: `{res['total_ativos']}/{res['limite']}`."
        )
    else:
        lines.append(f"-# Total ativo no catálogo de crimes (QRU): `{res['total_ativos']}`.")
    return "\n\n".join(lines)


class AdicionarQrusModal(ui.Modal):
    """Modal no Discord para cadastrar 1 ou vários crimes (QRUs) de uma vez."""

    def __init__(self, bot: commands.Bot, *, guild_id: int, accent_hex: str) -> None:
        super().__init__(title="Cadastrar crimes (QRU)")
        self.bot = bot
        self.guild_id = guild_id
        self.accent_hex = accent_hex

        self.crimes_input = ui.TextInput(
            placeholder="Um por linha ou separados por vírgula:\nFuga de Abordagem\nCorrida Ilegal, Sequestro",
            style=discord.TextStyle.paragraph,
            max_length=1500,
            required=True,
        )
        self.add_item(
            ui.Label(
                text="Crimes / Tipos de QRU",
                description="Digite 1 ou mais crimes (um por linha, ou separados por vírgula ou ponto e vírgula).",
                component=self.crimes_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.crimes_input.value or ""
        parts = [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]
        try:
            res = await self.bot.config_repo.add_qrus_batch(self.guild_id, parts)  # type: ignore[attr-defined]
            desc = _format_qru_batch_summary(res)
        except ValueError as exc:
            desc = str(exc)

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cadastro de crimes (QRU)",
                description=desc,
                accent_hex=self.accent_hex,
            ),
            ephemeral=True,
        )


def _format_veiculo_batch_summary(res: dict) -> str:
    lines: list[str] = []
    if res["adicionados"]:
        preview = ", ".join(f"`{n}`" for n in res["adicionados"][:20])
        more = f" (+{len(res['adicionados']) - 20})" if len(res["adicionados"]) > 20 else ""
        lines.append(f"**Adicionados ({len(res['adicionados'])})**\n{preview}{more}")
    if res["reativados"]:
        preview = ", ".join(f"`{n}`" for n in res["reativados"][:20])
        lines.append(f"**Reativados ({len(res['reativados'])})**\n{preview}")
    if res["ja_ativos"]:
        preview = ", ".join(f"`{n}`" for n in res["ja_ativos"][:20])
        lines.append(f"**Já ativos ({len(res['ja_ativos'])})**\n{preview}")
    lines.append(f"-# Total ativo no catálogo de veículos: `{res['total_ativos']}`.")
    return "\n\n".join(lines)


class AdicionarVeiculosModal(ui.Modal):
    """Modal no Discord para cadastrar 1 ou vários veículos em lote."""

    def __init__(
        self, bot: commands.Bot, *, guild_id: int, categoria: str, accent_hex: str
    ) -> None:
        super().__init__(title="Cadastrar veículos")
        self.bot = bot
        self.guild_id = guild_id
        self.categoria = categoria
        self.accent_hex = accent_hex

        self.veiculos_input = ui.TextInput(
            placeholder="Um por linha ou separados por vírgula:\nFerrari Purosangue\nBMW X7, Toyota Supra MK4",
            style=discord.TextStyle.paragraph,
            max_length=2000,
            required=True,
        )
        self.add_item(
            ui.Label(
                text="Modelos de veículos",
                description="Digite 1 ou mais modelos (um por linha, ou separados por vírgula ou ponto e vírgula).",
                component=self.veiculos_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.veiculos_input.value or ""
        parts = [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]
        try:
            res = await self.bot.veiculo_repo.add_veiculos_batch(  # type: ignore[attr-defined]
                self.guild_id, parts, categoria=self.categoria, origem="cidade"
            )
            desc = _format_veiculo_batch_summary(res)
        except ValueError as exc:
            desc = str(exc)

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cadastro de veículos",
                description=desc,
                accent_hex=self.accent_hex,
            ),
            ephemeral=True,
        )


class ConfiguracaoCog(commands.Cog):
    """Comandos administrativos para configurar canais, visual e opções dos formulários."""

    config_group = app_commands.Group(
        name="config",
        description="Configurações gerais do Bot G.A.R (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
    qru_group = app_commands.Group(
        name="config-qru",
        description="Gerenciar tipos de QRU dos formulários (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
    apoio_group = app_commands.Group(
        name="config-apoio",
        description="Gerenciar grupamentos de apoio dos formulários (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
    patente_group = app_commands.Group(
        name="config-patente",
        description="Gerenciar patentes e vínculo de cargos (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
    cargo_group = app_commands.Group(
        name="config-cargo",
        description="Gerenciar cargos internos da G.A.R (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )
    veiculo_group = app_commands.Group(
        name="config-veiculo",
        description="Gerenciar catálogo de veículos (cidade e GTA V) (ADM)",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    # ---------- Autocompletes ----------

    async def _qru_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.search_qrus(  # type: ignore[attr-defined]
            interaction.guild_id, current, limit=25
        )
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
        ]

    async def _apoio_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_apoios(interaction.guild_id, apenas_ativos=True)  # type: ignore[attr-defined]
        q = current.lower()
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
            if q in item.nome.lower()
        ][:25]

    async def _patente_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_patentes(interaction.guild_id, apenas_ativos=True)  # type: ignore[attr-defined]
        q = current.lower()
        return [
            app_commands.Choice(name=f"{item.sigla} — {item.nome}"[:100], value=item.id)
            for item in items
            if q in item.nome.lower() or q in item.sigla.lower()
        ][:25]

    async def _cargo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id:
            return []
        items = await self.bot.config_repo.list_cargos_internos(interaction.guild_id, apenas_ativos=True)  # type: ignore[attr-defined]
        q = current.lower()
        return [
            app_commands.Choice(name=item.nome[:100], value=item.id)
            for item in items
            if q in item.nome.lower()
        ][:25]

    async def _veiculo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[int]]:
        if not interaction.guild_id or not hasattr(self.bot, "veiculo_repo"):
            return []
        items = await self.bot.veiculo_repo.search_veiculos(  # type: ignore[attr-defined]
            interaction.guild_id, current, limit=25
        )
        return [
            app_commands.Choice(name=f"{item.nome} · {item.categoria}"[:100], value=item.id)
            for item in items
        ]

    # ---------- /config ----------

    @config_group.command(name="ver", description="Mostra todas as configurações atuais da G.A.R")
    @admin_only()
    async def config_ver(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        assert gid is not None
        repo = self.bot.config_repo  # type: ignore[attr-defined]
        cfg = await repo.get_config(gid)
        qrus = await repo.list_qrus(gid)
        apoios = await repo.list_apoios(gid)
        patentes = await repo.list_patentes(gid)
        cargos = await repo.list_cargos_internos(gid)

        def fmt_ch(cid: Optional[int]) -> str:
            return f"<#{cid}>" if cid else "*Não configurado*"

        def fmt_role(rid: Optional[int]) -> str:
            return f"<@&{rid}>" if rid else "*Não definido*"

        canais_block = (
            "**Canais**\n"
            f"Apreensões: {fmt_ch(cfg.canal_apreensoes_id)}\n"
            f"Aprovações: {fmt_ch(cfg.canal_aprovacoes_id)}\n"
            f"Auditoria e logs: {fmt_ch(cfg.canal_logs_id or cfg.canal_aprovacoes_id)}"
        )
        cargos_visual_block = (
            "**Cargos base**\n"
            f"Comando / ADM: {fmt_role(cfg.cargo_adm_id)}\n"
            f"Cargo base da G.A.R: {fmt_role(cfg.cargo_membro_gar_id)}\n\n"
            "**Identidade visual**\n"
            f"Cor da barra: `{cfg.cor_hex}`\n"
            f"Brasão: {_format_asset_status(cfg.logo_url, DEFAULT_LOGO_PATH)}\n"
            f"Banner: {_format_asset_status(cfg.banner_url, DEFAULT_BANNER_PATH)}"
        )
        listas_block = (
            "**Listas dos formulários**\n"
            f"Crimes / QRUs: `{len(qrus)}` · "
            f"Apoios: `{len(apoios)}/{MAX_SELECT_OPTIONS}` · "
            f"Patentes: `{len(patentes)}/{MAX_SELECT_OPTIONS}` · "
            f"Cargos internos: `{len(cargos)}/{MAX_SELECT_OPTIONS}`"
        )
        logo_ref, _, files = resolve_visual_assets(
            cfg.logo_url,
            include_logo=True,
            include_banner=False,
        )
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title="Configurações do servidor",
            description=canais_block,
            extra_sections=[cargos_visual_block, listas_block],
            large_divider=True,
            footer="G.A.R · 1º BPM",
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
        )
        await interaction.response.send_message(
            view=view,
            files=files,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @config_group.command(
        name="canais",
        description="Define canais de envio e cargos base da G.A.R",
    )
    @app_commands.describe(
        canal_apreensoes="Canal onde os cartões de apreensão serão publicados",
        canal_aprovacoes="Canal onde chegam os pedidos de cadastro/atualização para o Comando aprovar",
        canal_logs="Canal opcional para alertas de mudança manual (padrão: mesmo de aprovações)",
        cargo_adm="Cargo do Comando com permissão nos comandos administrativos",
        cargo_membro_gar="Cargo base (ex.: @G.A.R) entregue automaticamente a todo registrado, além do cargo interno",
    )
    @admin_only()
    async def config_canais(
        self,
        interaction: discord.Interaction,
        canal_apreensoes: Optional[discord.TextChannel] = None,
        canal_aprovacoes: Optional[discord.TextChannel] = None,
        canal_logs: Optional[discord.TextChannel] = None,
        cargo_adm: Optional[discord.Role] = None,
        cargo_membro_gar: Optional[discord.Role] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.update_channels_and_roles(  # type: ignore[attr-defined]
            gid,
            canal_apreensoes_id=canal_apreensoes.id if canal_apreensoes else None,
            canal_aprovacoes_id=canal_aprovacoes.id if canal_aprovacoes else None,
            canal_logs_id=canal_logs.id if canal_logs else None,
            cargo_adm_id=cargo_adm.id if cargo_adm else None,
            cargo_membro_gar_id=cargo_membro_gar.id if cargo_membro_gar else None,
        )
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title="Canais e cargos atualizados",
            description=(
                "As configurações foram salvas.\n"
                "Use `/config ver` para revisar o resumo geral."
            ),
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    @config_group.command(
        name="visual",
        description="Configura cor da barra lateral, brasão e banner dos painéis",
    )
    @app_commands.describe(
        cor_hex="Cor em hexadecimal (ex.: #FFFFFF para branco, #D91E36 para vermelho)",
        logo_url="URL direta da imagem do brasão da G.A.R",
        banner_url="URL direta do banner exibido nos painéis",
        limpar_logo="Remove a URL personalizada do brasão",
        limpar_banner="Remove a URL personalizada do banner",
    )
    @admin_only()
    async def config_visual(
        self,
        interaction: discord.Interaction,
        cor_hex: Optional[str] = None,
        logo_url: Optional[str] = None,
        banner_url: Optional[str] = None,
        limpar_logo: bool = False,
        limpar_banner: bool = False,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None

        normalized_hex: Optional[str] = None
        if cor_hex is not None:
            raw = cor_hex.strip().lstrip("#")
            if len(raw) != 6 or parse_hex_color(raw, -1) == -1:
                await interaction.response.send_message(
                    view=build_notice_view(
                        eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                        title="Cor inválida",
                        description="Informe uma cor hexadecimal válida de 6 dígitos (ex.: `#FFFFFF`).",
                    ),
                    ephemeral=True,
                )
                return
            normalized_hex = f"#{raw.upper()}"

        for label, url in (("logo_url", logo_url), ("banner_url", banner_url)):
            if url is not None and not url.strip().startswith(("http://", "https://")):
                await interaction.response.send_message(
                    view=build_notice_view(
                        eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                        title="URL inválida",
                        description=f"O campo `{label}` precisa começar com `https://`.",
                    ),
                    ephemeral=True,
                )
                return

        cfg = await self.bot.config_repo.update_visual(  # type: ignore[attr-defined]
            gid,
            cor_hex=normalized_hex,
            logo_url=logo_url.strip() if logo_url else None,
            banner_url=banner_url.strip() if banner_url else None,
            limpar_logo=limpar_logo,
            limpar_banner=limpar_banner,
        )
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title="Identidade visual atualizada",
            description=(
                f"Cor da barra: `{cfg.cor_hex}`\n"
                f"Brasão: {_format_asset_status(cfg.logo_url, DEFAULT_LOGO_PATH)}\n"
                f"Banner: {_format_asset_status(cfg.banner_url, DEFAULT_BANNER_PATH)}\n\n"
                "-# Novos cartões já aplicam este visual. Para atualizar painéis antigos, republique com `/painel-apreensao` ou `/painel-registro`."
            ),
            accent_hex=cfg.cor_hex,
            logo_url=cfg.logo_url,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    # ---------- /config-qru ----------

    @qru_group.command(name="listar", description="Lista ou pesquisa tipos de QRU/crimes ativos")
    @app_commands.describe(busca="Opcional: filtrar crimes por nome (ex.: roubo, arma, fuga)")
    @admin_only()
    async def qru_listar(
        self, interaction: discord.Interaction, busca: Optional[str] = None
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        all_items = await self.bot.config_repo.list_qrus(gid, apenas_ativos=True)  # type: ignore[attr-defined]
        shown = await self.bot.config_repo.search_qrus(gid, busca or "", limit=30)  # type: ignore[attr-defined]
        if shown:
            body = "\n".join(f"• `{item.nome}`" for item in shown)
            if len(all_items) > len(shown):
                body += (
                    f"\n\n-# Exibindo {len(shown)} de {len(all_items)} crimes ativos. "
                    "Use o parâmetro `busca` para filtrar."
                )
        else:
            body = (
                f"*Nenhum crime encontrado para `{busca}`.*"
                if busca
                else "*Nenhum tipo de QRU cadastrado.*"
            )
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title=f"Tipos de QRU / Crimes ({len(all_items)})",
            description=body,
            accent_hex=cfg.cor_hex,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    @qru_group.command(
        name="adicionar",
        description="Adiciona 1 ou mais tipos de QRU (deixe vazio para abrir janela em lote)",
    )
    @app_commands.describe(
        nome="Opcional: 1 ou mais crimes separados por vírgula/ponto e vírgula. Vazio = abre janela multilinha."
    )
    @admin_only()
    async def qru_adicionar(
        self, interaction: discord.Interaction, nome: Optional[str] = None
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]

        if not nome or not nome.strip():
            await interaction.response.send_modal(
                AdicionarQrusModal(self.bot, guild_id=gid, accent_hex=cfg.cor_hex)
            )
            return

        parts = [p.strip() for p in re.split(r"[,;\n]+", nome) if p.strip()]
        try:
            res = await self.bot.config_repo.add_qrus_batch(gid, parts)  # type: ignore[attr-defined]
            desc = _format_qru_batch_summary(res)
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cadastro de crimes (QRU)",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @qru_group.command(name="editar", description="Renomeia ou fixa/remove uma QRU do dropdown do painel")
    @app_commands.describe(
        qru="QRU a editar (digite para buscar)",
        novo_nome="Opcional: novo nome da QRU",
        no_painel="Opcional: exibir (True) ou ocultar (False) no dropdown do botão /painel-apreensao",
    )
    @app_commands.autocomplete(qru=_qru_autocomplete)
    @admin_only()
    async def qru_editar(
        self,
        interaction: discord.Interaction,
        qru: int,
        novo_nome: Optional[str] = None,
        no_painel: Optional[bool] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.edit_qru(  # type: ignore[attr-defined]
                gid, qru, novo_nome, no_painel=no_painel
            )
            painel_txt = "No painel" if item.no_painel else "Somente autocomplete"
            desc = f"QRU atualizada: `{item.nome}` (`{painel_txt}`)."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Tipo de QRU",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @qru_group.command(name="remover", description="Remove uma QRU dos formulários (mantendo o histórico)")
    @app_commands.describe(qru="QRU a desativar")
    @app_commands.autocomplete(qru=_qru_autocomplete)
    @admin_only()
    async def qru_remover(self, interaction: discord.Interaction, qru: int) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.deactivate_qru(gid, qru)  # type: ignore[attr-defined]
            desc = f"QRU `{item.nome}` removida do formulário (os registros antigos continuam intactos)."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Tipo de QRU",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    # ---------- /config-apoio ----------

    @apoio_group.command(name="listar", description="Lista os grupamentos de apoio ativos")
    @admin_only()
    async def apoio_listar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        items = await self.bot.config_repo.list_apoios(gid, apenas_ativos=True)  # type: ignore[attr-defined]
        body = (
            "\n".join(f"• `{item.nome}`" for item in items)
            if items
            else "*Nenhum grupamento de apoio cadastrado.*"
        )
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title=f"Grupamentos de apoio ({len(items)}/{MAX_SELECT_OPTIONS})",
            description=body,
            accent_hex=cfg.cor_hex,
        )
        await interaction.response.send_message(view=view, ephemeral=True)

    @apoio_group.command(
        name="adicionar", description="Adiciona um grupamento de apoio (ex.: RPM, GRAER, COTE)"
    )
    @app_commands.describe(nome="Nome ou sigla do grupamento")
    @admin_only()
    async def apoio_adicionar(self, interaction: discord.Interaction, nome: str) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item, status = await self.bot.config_repo.add_apoio(gid, nome)  # type: ignore[attr-defined]
            desc = f"Grupamento `{item.nome}` {status}."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Grupamento de apoio",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @apoio_group.command(name="editar", description="Renomeia um grupamento de apoio")
    @app_commands.describe(grupamento="Grupamento a editar", novo_nome="Novo nome/sigla")
    @app_commands.autocomplete(grupamento=_apoio_autocomplete)
    @admin_only()
    async def apoio_editar(
        self, interaction: discord.Interaction, grupamento: int, novo_nome: str
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.edit_apoio(gid, grupamento, novo_nome)  # type: ignore[attr-defined]
            desc = f"Grupamento atualizado para `{item.nome}`."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Grupamento de apoio",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @apoio_group.command(
        name="remover", description="Remove um grupamento dos formulários (mantendo o histórico)"
    )
    @app_commands.describe(grupamento="Grupamento a desativar")
    @app_commands.autocomplete(grupamento=_apoio_autocomplete)
    @admin_only()
    async def apoio_remover(self, interaction: discord.Interaction, grupamento: int) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.deactivate_apoio(gid, grupamento)  # type: ignore[attr-defined]
            desc = f"Grupamento `{item.nome}` removido do formulário."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Grupamento de apoio",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    # ---------- /config-patente ----------

    @patente_group.command(name="listar", description="Lista todas as patentes cadastradas")
    @admin_only()
    async def patente_listar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        items = await self.bot.config_repo.list_patentes(gid, apenas_ativos=True)  # type: ignore[attr-defined]
        if items:
            lines = []
            for p in items:
                role_txt = f"<@&{p.role_id}>" if p.role_id else "*sem cargo*"
                lines.append(f"• **{p.nome}** (`{p.sigla}`) · ordem `{p.ordem}` · {role_txt}")
            body = "\n".join(lines)
        else:
            body = "*Nenhuma patente cadastrada.*"
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title=f"Patentes ({len(items)}/{MAX_SELECT_OPTIONS})",
            description=body,
            footer="Padrão de apelido: <Sigla> <Nome> | <ID>",
            accent_hex=cfg.cor_hex,
        )
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @patente_group.command(
        name="adicionar",
        description="Adiciona uma patente (ex.: Soldado / Sd.) com cargo opcional do Discord",
    )
    @app_commands.describe(
        nome="Nome completo da patente (ex.: Soldado)",
        sigla="Prefixo usado no apelido (ex.: Sd., Cb., 3ºSgt.)",
        cargo_discord="Cargo do Discord entregue ao aprovar esta patente",
        ordem="Ordem de exibição no formulário (menor aparece primeiro)",
    )
    @admin_only()
    async def patente_adicionar(
        self,
        interaction: discord.Interaction,
        nome: str,
        sigla: str,
        cargo_discord: Optional[discord.Role] = None,
        ordem: int = 0,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item, status = await self.bot.config_repo.add_patente(  # type: ignore[attr-defined]
                gid,
                nome,
                sigla,
                role_id=cargo_discord.id if cargo_discord else None,
                ordem=ordem,
            )
            role_txt = f"<@&{item.role_id}>" if item.role_id else "*nenhum*"
            desc = (
                f"Patente **{item.nome}** (`{item.sigla}`) {status}.\n\n"
                f"Cargo vinculado: {role_txt}\n"
                f"Ordem: `{item.ordem}`"
            )
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Patente",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @patente_group.command(
        name="editar", description="Edita nome, sigla, ordem ou cargo vinculado de uma patente"
    )
    @app_commands.describe(
        patente="Patente a editar",
        novo_nome="Novo nome da patente",
        nova_sigla="Nova sigla usada no apelido (ex.: 3ºSgt.)",
        cargo_discord="Cargo do Discord vinculado a esta patente",
        limpar_cargo="Remove o vínculo com cargo do Discord",
        ordem="Nova ordem de exibição",
    )
    @app_commands.autocomplete(patente=_patente_autocomplete)
    @admin_only()
    async def patente_editar(
        self,
        interaction: discord.Interaction,
        patente: int,
        novo_nome: Optional[str] = None,
        nova_sigla: Optional[str] = None,
        cargo_discord: Optional[discord.Role] = None,
        limpar_cargo: bool = False,
        ordem: Optional[int] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.edit_patente(  # type: ignore[attr-defined]
                gid,
                patente,
                nome=novo_nome,
                sigla=nova_sigla,
                role_id=cargo_discord.id if cargo_discord else None,
                limpar_role=limpar_cargo,
                ordem=ordem,
            )
            role_txt = f"<@&{item.role_id}>" if item.role_id else "*nenhum*"
            desc = (
                f"Patente atualizada: **{item.nome}** (`{item.sigla}`)\n\n"
                f"Cargo vinculado: {role_txt}\n"
                f"Ordem: `{item.ordem}`"
            )
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Patente",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @patente_group.command(
        name="remover", description="Remove uma patente dos formulários (mantendo o histórico)"
    )
    @app_commands.describe(patente="Patente a desativar")
    @app_commands.autocomplete(patente=_patente_autocomplete)
    @admin_only()
    async def patente_remover(self, interaction: discord.Interaction, patente: int) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.deactivate_patente(gid, patente)  # type: ignore[attr-defined]
            desc = f"Patente **{item.nome}** (`{item.sigla}`) removida do formulário."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Patente",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    # ---------- /config-cargo ----------

    @cargo_group.command(name="listar", description="Lista todos os cargos internos cadastrados")
    @admin_only()
    async def cargo_listar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        items = await self.bot.config_repo.list_cargos_internos(gid, apenas_ativos=True)  # type: ignore[attr-defined]
        if items:
            lines = []
            for c in items:
                role_txt = f"<@&{c.role_id}>" if c.role_id else "*sem cargo*"
                lines.append(f"• **{c.nome}** · ordem `{c.ordem}` · {role_txt}")
            body = "\n".join(lines)
        else:
            body = "*Nenhum cargo interno cadastrado.*"
        view = build_notice_view(
            eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
            title=f"Cargos internos ({len(items)}/{MAX_SELECT_OPTIONS})",
            description=body,
            accent_hex=cfg.cor_hex,
        )
        await interaction.response.send_message(
            view=view,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @cargo_group.command(
        name="adicionar",
        description="Adiciona um cargo interno (ex.: Piloto, Instrutor) com cargo opcional do Discord",
    )
    @app_commands.describe(
        nome="Nome do cargo interno",
        cargo_discord="Cargo do Discord entregue ao aprovar este cargo interno",
        ordem="Ordem de exibição no formulário",
    )
    @admin_only()
    async def cargo_adicionar(
        self,
        interaction: discord.Interaction,
        nome: str,
        cargo_discord: Optional[discord.Role] = None,
        ordem: int = 0,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item, status = await self.bot.config_repo.add_cargo_interno(  # type: ignore[attr-defined]
                gid,
                nome,
                role_id=cargo_discord.id if cargo_discord else None,
                ordem=ordem,
            )
            role_txt = f"<@&{item.role_id}>" if item.role_id else "*nenhum*"
            desc = (
                f"Cargo interno **{item.nome}** {status}.\n\n"
                f"Cargo vinculado: {role_txt}\n"
                f"Ordem: `{item.ordem}`"
            )
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cargo interno",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @cargo_group.command(
        name="editar", description="Edita nome, ordem ou cargo vinculado de um cargo interno"
    )
    @app_commands.describe(
        cargo="Cargo interno a editar",
        novo_nome="Novo nome do cargo interno",
        cargo_discord="Cargo do Discord vinculado",
        limpar_cargo="Remove o vínculo com cargo do Discord",
        ordem="Nova ordem de exibição",
    )
    @app_commands.autocomplete(cargo=_cargo_autocomplete)
    @admin_only()
    async def cargo_editar(
        self,
        interaction: discord.Interaction,
        cargo: int,
        novo_nome: Optional[str] = None,
        cargo_discord: Optional[discord.Role] = None,
        limpar_cargo: bool = False,
        ordem: Optional[int] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.edit_cargo_interno(  # type: ignore[attr-defined]
                gid,
                cargo,
                nome=novo_nome,
                role_id=cargo_discord.id if cargo_discord else None,
                limpar_role=limpar_cargo,
                ordem=ordem,
            )
            role_txt = f"<@&{item.role_id}>" if item.role_id else "*nenhum*"
            desc = (
                f"Cargo interno atualizado: **{item.nome}**\n\n"
                f"Cargo vinculado: {role_txt}\n"
                f"Ordem: `{item.ordem}`"
            )
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cargo interno",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @cargo_group.command(
        name="remover", description="Remove um cargo interno dos formulários (mantendo o histórico)"
    )
    @app_commands.describe(cargo="Cargo interno a desativar")
    @app_commands.autocomplete(cargo=_cargo_autocomplete)
    @admin_only()
    async def cargo_remover(self, interaction: discord.Interaction, cargo: int) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.config_repo.deactivate_cargo_interno(gid, cargo)  # type: ignore[attr-defined]
            desc = f"Cargo interno **{item.nome}** removido do formulário."
        except ValueError as exc:
            desc = str(exc)
        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cargo interno",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    # ---------- /config-veiculo ----------

    @veiculo_group.command(
        name="listar",
        description="Consulta o catálogo de veículos da cidade e nativos do GTA V",
    )
    @app_commands.describe(busca="Opcional: filtrar por nome ou categoria (ex.: Porsche, Moto, Tier S)")
    @admin_only()
    async def veiculo_listar(
        self, interaction: discord.Interaction, busca: Optional[str] = None
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        counts = await self.bot.veiculo_repo.count_veiculos(gid)  # type: ignore[attr-defined]
        matches = await self.bot.veiculo_repo.search_veiculos(gid, busca or "", limit=25)  # type: ignore[attr-defined]

        header_line = (
            f"Total ativo: `{counts['total']}` · "
            f"Cidade: `{counts['cidade']}` · "
            f"GTA V nativos: `{counts['gta_nativo']}`"
        )
        if matches:
            lines = "\n".join(f"• `{v.nome}` — {v.categoria}" for v in matches)
            extra = (
                f"\n\n-# Exibindo os {len(matches)} primeiros resultados."
                if len(matches) == 25
                else ""
            )
            body = f"{header_line}\n\n{lines}{extra}"
        else:
            body = f"{header_line}\n\n*Nenhum veículo encontrado para `{busca}`.*"

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Catálogo de veículos",
                description=body,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @veiculo_group.command(
        name="adicionar",
        description="Adiciona 1 ou mais veículos ao catálogo (vazio abre janela em lote)",
    )
    @app_commands.describe(
        nome="Opcional: 1 ou mais veículos separados por vírgula/ponto e vírgula. Vazio = abre janela multilinha.",
        categoria="Categoria opcional (padrão: Cidade)",
    )
    @admin_only()
    async def veiculo_adicionar(
        self,
        interaction: discord.Interaction,
        nome: Optional[str] = None,
        categoria: str = "Cidade",
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]

        if not nome or not nome.strip():
            await interaction.response.send_modal(
                AdicionarVeiculosModal(
                    self.bot, guild_id=gid, categoria=categoria, accent_hex=cfg.cor_hex
                )
            )
            return

        parts = [p.strip() for p in re.split(r"[,;\n]+", nome) if p.strip()]
        try:
            res = await self.bot.veiculo_repo.add_veiculos_batch(  # type: ignore[attr-defined]
                gid, parts, categoria=categoria, origem="cidade"
            )
            desc = _format_veiculo_batch_summary(res)
        except ValueError as exc:
            desc = str(exc)

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Cadastro de veículos",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @veiculo_group.command(name="editar", description="Renomeia um veículo do catálogo")
    @app_commands.describe(
        veiculo="Veículo a renomear (digite para buscar)",
        novo_nome="Novo nome oficial do veículo",
        categoria="Opcional: nova categoria",
    )
    @app_commands.autocomplete(veiculo=_veiculo_autocomplete)
    @admin_only()
    async def veiculo_editar(
        self,
        interaction: discord.Interaction,
        veiculo: int,
        novo_nome: str,
        categoria: Optional[str] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.veiculo_repo.edit_veiculo(  # type: ignore[attr-defined]
                gid, veiculo, novo_nome, categoria=categoria
            )
            desc = f"Veículo atualizado para `{item.nome}` ({item.categoria})."
        except ValueError as exc:
            desc = str(exc)

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Catálogo de veículos",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    @veiculo_group.command(name="remover", description="Desativa um veículo do catálogo")
    @app_commands.describe(veiculo="Veículo a desativar (digite para buscar)")
    @app_commands.autocomplete(veiculo=_veiculo_autocomplete)
    @admin_only()
    async def veiculo_remover(self, interaction: discord.Interaction, veiculo: int) -> None:
        gid = interaction.guild_id
        assert gid is not None
        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        try:
            item = await self.bot.veiculo_repo.deactivate_veiculo(gid, veiculo)  # type: ignore[attr-defined]
            desc = f"Veículo `{item.nome}` removido do catálogo."
        except ValueError as exc:
            desc = str(exc)

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · 1º BPM · CONFIGURAÇÃO",
                title="Catálogo de veículos",
                description=desc,
                accent_hex=cfg.cor_hex,
            ),
            ephemeral=True,
        )

    # ---------- /painel-dashboard ----------

    @app_commands.command(
        name="painel-dashboard",
        description="Publica o painel fixo de acesso ao Painel Tático Web no canal atual (ADM)",
    )
    @app_commands.describe(
        url="Opcional: URL personalizada do painel (padrão: painel oficial da G.A.R)",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @admin_only()
    async def painel_dashboard(
        self,
        interaction: discord.Interaction,
        url: Optional[str] = None,
    ) -> None:
        gid = interaction.guild_id
        assert gid is not None

        channel = interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · PAINEL TÁTICO",
                    title="Canal inválido",
                    description="Execute este comando em um canal de texto ou tópico do servidor.",
                ),
                ephemeral=True,
            )
            return

        cfg = await self.bot.config_repo.get_config(gid)  # type: ignore[attr-defined]
        default_url = getattr(
            getattr(self.bot, "settings", None),
            "dashboard_url",
            DEFAULT_DASHBOARD_URL,
        )
        target_url = (url or default_url or DEFAULT_DASHBOARD_URL).strip().rstrip("/")
        if not (target_url.startswith("https://") or target_url.startswith("http://")):
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · PAINEL TÁTICO",
                    title="URL inválida",
                    description="Informe um endereço completo iniciando com `https://` ou `http://`.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        logo_ref, _, files = resolve_visual_assets(
            cfg.logo_url,
            None,
            include_logo=True,
            include_banner=False,
        )
        banner_ref: Optional[str] = None
        if DEFAULT_DASHBOARD_BANNER_PATH.is_file():
            banner_ref = f"attachment://{DEFAULT_DASHBOARD_BANNER_FILENAME}"
            files.append(
                discord.File(
                    DEFAULT_DASHBOARD_BANNER_PATH,
                    filename=DEFAULT_DASHBOARD_BANNER_FILENAME,
                )
            )
        else:
            _, fallback_banner, banner_files = resolve_visual_assets(
                None,
                cfg.banner_url,
                include_logo=False,
                include_banner=True,
            )
            banner_ref = fallback_banner
            files.extend(banner_files)

        panel_view = build_dashboard_panel_view(
            dashboard_url=target_url,
            accent_hex=cfg.cor_hex,
            logo_url=logo_ref,
            banner_url=banner_ref,
        )

        try:
            panel_msg = await channel.send(view=panel_view, files=files)
        except discord.Forbidden:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · PAINEL TÁTICO",
                    title="Sem permissão",
                    description=f"Não tenho permissão para enviar mensagens em {channel.mention}.",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.response.send_message(
                view=build_notice_view(
                    eyebrow="G.A.R · PAINEL TÁTICO",
                    title="Erro ao publicar painel",
                    description=f"Não foi possível publicar o painel neste canal (`{exc.text or exc}`).",
                    accent_hex=cfg.cor_hex,
                    logo_url=cfg.logo_url,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            view=build_notice_view(
                eyebrow="G.A.R · PAINEL TÁTICO",
                title="Painel publicado",
                description=(
                    f"Painel de acesso ao site publicado em {channel.mention} "
                    f"([abrir mensagem]({panel_msg.jump_url})).\n\n"
                    f"Endereço vinculado: `{target_url}`"
                ),
                accent_hex=cfg.cor_hex,
                logo_url=cfg.logo_url,
            ),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ConfiguracaoCog(bot))
