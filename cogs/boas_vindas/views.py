from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

import discord
from discord import ui

from config import DEFAULT_ACCENT_HEX
from core.time_utils import format_discord_ts, now_utc
from core.ui import (
    add_banner,
    add_divider,
    add_footer,
    add_header,
    create_container,
)
from database.models import BoasVindasConfig

DEFAULT_WELCOME_BODY = (
    "É uma honra recebê-lo no servidor oficial do **Grupamento de Apoio Rápido (1º BPM)**.\n\n"
    "Para liberar seu acesso, realize seu cadastro {registro_ref} informando seu **QRA**, "
    "**passaporte**, **patente** e **cargo interno**. Assim que o Comando aprovar, "
    "sua identificação e seus cargos serão aplicados automaticamente."
)


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render_welcome_message(
    template: Optional[str],
    *,
    member_mention: str,
    member_name: str,
    guild_name: str,
    registro_channel_id: Optional[int],
    member_count: int,
) -> str:
    """Renderiza a mensagem de boas-vindas com suporte seguro a placeholders."""
    raw = (template or "").strip() or DEFAULT_WELCOME_BODY
    if registro_channel_id:
        registro_mention = f"<#{registro_channel_id}>"
        registro_ref = f"em {registro_mention}"
    else:
        raw = re.sub(r"\bem\s+\{registro\}", "no canal de registro", raw)
        raw = re.sub(r"\bEm\s+\{registro\}", "No canal de registro", raw)
        registro_mention = "canal de registro"
        registro_ref = "no canal de registro"

    values = _SafeFormatDict(
        membro=member_mention,
        nome=member_name,
        servidor=guild_name,
        registro=registro_mention,
        registro_ref=registro_ref,
        total=str(member_count),
    )
    return raw.format_map(values)[:1800]


def build_welcome_view(
    *,
    member_id: int,
    member_mention: str,
    member_name: str,
    guild_id: int,
    guild_name: str,
    member_count: int,
    welcome_cfg: BoasVindasConfig,
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    thumbnail_url: Optional[str] = None,
    banner_url: Optional[str] = None,
    joined_at: Optional[datetime] = None,
    is_preview: bool = False,
) -> ui.LayoutView:
    """Monta a caixinha oficial de boas-vindas da G.A.R em Components V2."""
    view = ui.LayoutView(timeout=None)
    container = create_container(accent_hex)

    eyebrow = (
        "1º BPM · GRUPAMENTO DE APOIO RÁPIDO · PRÉVIA"
        if is_preview
        else "1º BPM · GRUPAMENTO DE APOIO RÁPIDO"
    )
    if member_count > 0:
        subtitle = f"Olá, {member_mention}! Você é o integrante `#{member_count}` no servidor."
    else:
        subtitle = f"Olá, {member_mention}!"

    add_header(
        container,
        eyebrow=eyebrow,
        title="Bem-vindo ao G.A.R!",
        subtitle=subtitle,
        logo_url=thumbnail_url,
    )
    add_divider(container, large=True)

    body = render_welcome_message(
        welcome_cfg.mensagem_custom,
        member_mention=member_mention,
        member_name=member_name,
        guild_name=guild_name,
        registro_channel_id=welcome_cfg.canal_registro_id,
        member_count=member_count,
    )
    container.add_item(ui.TextDisplay(body))

    if welcome_cfg.canal_registro_id:
        add_divider(container, visible=False, large=False)
        registro_url = f"https://discord.com/channels/{guild_id}/{welcome_cfg.canal_registro_id}"
        link_btn = ui.Button(
            label="Ir para registro",
            style=discord.ButtonStyle.link,
            url=registro_url,
        )
        container.add_item(
            ui.Section(
                ui.TextDisplay(
                    "**Cadastro obrigatório**\n"
                    "-# Envie sua ficha para liberar acesso aos canais operacionais."
                ),
                accessory=link_btn,
            )
        )

    if welcome_cfg.mostrar_banner and banner_url:
        add_divider(container, large=True)
        add_banner(container, banner_url)
        add_divider(container, visible=False, large=False)
    else:
        add_divider(container, large=True)

    ts = format_discord_ts(joined_at or now_utc(), "f")
    add_footer(container, f"G.A.R · 1º BPM · {ts}")
    view.add_item(container)
    return view


def build_welcome_config_view(
    *,
    welcome_cfg: BoasVindasConfig,
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    logo_url: Optional[str] = None,
) -> ui.LayoutView:
    """Exibe resumo da configuração atual do módulo de boas-vindas."""
    view = ui.LayoutView(timeout=None)
    container = create_container(accent_hex)

    status_badge = "`ATIVO`" if welcome_cfg.ativo else "`DESATIVADO`"
    canal_entrada = (
        f"<#{welcome_cfg.canal_entrada_id}>"
        if welcome_cfg.canal_entrada_id
        else "*Não definido*"
    )
    canal_registro = (
        f"<#{welcome_cfg.canal_registro_id}>"
        if welcome_cfg.canal_registro_id
        else "*Não definido*"
    )
    cargo_auto = (
        f"<@&{welcome_cfg.cargo_auto_id}>"
        if welcome_cfg.cargo_auto_id
        else "*Nenhum*"
    )
    banner_txt = "`Sim`" if welcome_cfg.mostrar_banner else "`Não`"
    msg_txt = (
        f">>> {welcome_cfg.mensagem_custom[:400]}"
        if welcome_cfg.mensagem_custom
        else "*Padrão oficial do G.A.R*"
    )

    add_header(
        container,
        eyebrow="G.A.R · BOAS-VINDAS",
        title="Configuração de entrada",
        subtitle=f"Status: {status_badge}",
        logo_url=logo_url,
    )
    add_divider(container, large=True)
    container.add_item(
        ui.TextDisplay(
            "**Canais e entrada**\n"
            f"Canal de entrada: {canal_entrada}\n"
            f"Canal de registro: {canal_registro}\n"
            f"Cargo automático: {cargo_auto}\n"
            f"Exibir banner: {banner_txt}"
        )
    )
    add_divider(container)
    container.add_item(
        ui.TextDisplay(
            "**Mensagem configurada**\n"
            f"{msg_txt}\n\n"
            "-# Variáveis aceitas: `{membro}`, `{nome}`, `{servidor}`, `{registro}`, `{total}`"
        )
    )
    add_divider(container)
    add_footer(container, "G.A.R · 1º BPM · Use /testar-entrada para pré-visualizar")
    view.add_item(container)
    return view
