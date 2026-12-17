from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import discord
from discord import ui

from config import DEFAULT_ACCENT_HEX, parse_hex_color

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
DEFAULT_LOGO_FILENAME = "logo_gar.png"
DEFAULT_BANNER_FILENAME = "banner_gar.png"
DEFAULT_DASHBOARD_BANNER_FILENAME = "og_painel_gar.png"
DEFAULT_LOGO_PATH = ASSETS_DIR / DEFAULT_LOGO_FILENAME
DEFAULT_BANNER_PATH = ASSETS_DIR / DEFAULT_BANNER_FILENAME
DEFAULT_DASHBOARD_BANNER_PATH = ASSETS_DIR / DEFAULT_DASHBOARD_BANNER_FILENAME

ALLOWED_MENTIONS_USERS_ONLY = discord.AllowedMentions(
    users=True,
    roles=False,
    everyone=False,
)


def resolve_visual_assets(
    logo_url: Optional[str],
    banner_url: Optional[str] = None,
    *,
    include_logo: bool = True,
    include_banner: bool = False,
) -> tuple[Optional[str], Optional[str], list[discord.File]]:
    """
    Resolve URLs ou anexos locais padrão da GAR (`assets/logo_gar.png` e `assets/banner_gar.png`).
    Se o servidor configurar URLs próprias via `/config visual`, elas têm prioridade.
    """
    files: list[discord.File] = []

    resolved_logo = logo_url
    if include_logo and not resolved_logo and DEFAULT_LOGO_PATH.is_file():
        resolved_logo = f"attachment://{DEFAULT_LOGO_FILENAME}"
        files.append(discord.File(DEFAULT_LOGO_PATH, filename=DEFAULT_LOGO_FILENAME))

    resolved_banner = banner_url
    if include_banner and not resolved_banner and DEFAULT_BANNER_PATH.is_file():
        resolved_banner = f"attachment://{DEFAULT_BANNER_FILENAME}"
        files.append(discord.File(DEFAULT_BANNER_PATH, filename=DEFAULT_BANNER_FILENAME))

    return resolved_logo, resolved_banner, files


def extract_message_logo_url(message: Optional[discord.Message]) -> Optional[str]:
    """
    Extrai a URL atual do brasão (Thumbnail) de uma mensagem Components V2,
    permitindo preservá-lo ao editar cartões sem precisar reenviar o arquivo.
    """
    if message is None:
        return None

    def _walk(components: Sequence[discord.Component]) -> Optional[str]:
        for comp in components:
            if isinstance(comp, discord.components.SectionComponent):
                acc = getattr(comp, "accessory", None)
                if isinstance(acc, discord.components.ThumbnailComponent):
                    url = getattr(acc.media, "url", None)
                    if url:
                        return url
            children = getattr(comp, "children", None)
            if children:
                found = _walk(children)
                if found:
                    return found
        return None

    found_url = _walk(message.components)
    if found_url:
        return found_url

    for att in message.attachments:
        if att.filename == DEFAULT_LOGO_FILENAME:
            return att.url
    return None


def resolve_edit_logo(
    cfg_logo_url: Optional[str],
    message: Optional[discord.Message] = None,
) -> tuple[Optional[str], list[discord.File]]:
    """
    Resolve o brasão ao editar uma mensagem já publicada:
    1. Usa `cfg_logo_url` se configurado externamente;
    2. Reaproveita o Thumbnail já presente na mensagem para não perturbar anexos;
    3. Caso contrário, anexa o brasão local padrão (`assets/logo_gar.png`).
    """
    if cfg_logo_url:
        return cfg_logo_url, []

    existing = extract_message_logo_url(message)
    if existing:
        return existing, []

    logo_ref, _, files = resolve_visual_assets(
        None,
        include_logo=True,
        include_banner=False,
    )
    return logo_ref, files


def create_container(
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    *,
    spoiler: bool = False,
) -> ui.Container:
    """Cria um Container Components V2 com a cor padrão da GAR (branca #FFFFFF)."""
    color = parse_hex_color(accent_hex)
    return ui.Container(accent_colour=color, spoiler=spoiler)


def add_header(
    container: ui.Container,
    *,
    title: str,
    subtitle: Optional[str] = None,
    eyebrow: Optional[str] = None,
    logo_url: Optional[str] = None,
    heading_level: int = 2,
) -> None:
    """
    Adiciona cabeçalho editorial ao Container.
    Suporta `eyebrow` discreto (`-# ...`), título em H2 padrão e `Thumbnail` à direita.
    """
    lines: list[str] = []
    if eyebrow:
        lines.append(f"-# {eyebrow}")
    level = max(1, min(heading_level, 3))
    lines.append(f"{'#' * level} {title}")
    if subtitle:
        lines.append(subtitle)
    header_md = "\n".join(lines)

    if logo_url:
        container.add_item(
            ui.Section(
                ui.TextDisplay(header_md),
                accessory=ui.Thumbnail(logo_url),
            )
        )
    else:
        container.add_item(ui.TextDisplay(header_md))


def add_divider(
    container: ui.Container,
    *,
    large: bool = False,
    visible: bool = True,
) -> None:
    spacing = (
        discord.SeparatorSpacing.large if large else discord.SeparatorSpacing.small
    )
    container.add_item(ui.Separator(visible=visible, spacing=spacing))


def add_banner(container: ui.Container, banner_url: Optional[str]) -> None:
    if banner_url:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(banner_url)))


def add_footer(container: ui.Container, text: str) -> None:
    container.add_item(ui.TextDisplay(f"-# {text}"))


def build_notice_view(
    *,
    title: str,
    description: str,
    subtitle: Optional[str] = None,
    eyebrow: Optional[str] = None,
    footer: Optional[str] = None,
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    logo_url: Optional[str] = None,
    banner_url: Optional[str] = None,
    extra_sections: Optional[Sequence[str]] = None,
    large_divider: bool = False,
) -> ui.LayoutView:
    """Cria uma mensagem padronizada em Components V2 (Container com barrinha branca)."""
    view = ui.LayoutView(timeout=None)
    container = create_container(accent_hex)
    add_header(
        container,
        title=title,
        subtitle=subtitle,
        eyebrow=eyebrow,
        logo_url=logo_url,
    )
    add_divider(container, large=large_divider)
    container.add_item(ui.TextDisplay(description))
    if extra_sections:
        for section_md in extra_sections:
            if section_md and section_md.strip():
                add_divider(container)
                container.add_item(ui.TextDisplay(section_md))
    if banner_url:
        add_divider(container)
        add_banner(container, banner_url)
    if footer:
        add_divider(container)
        add_footer(container, footer)
    view.add_item(container)
    return view


def build_dashboard_panel_view(
    *,
    dashboard_url: str,
    accent_hex: Optional[str] = DEFAULT_ACCENT_HEX,
    logo_url: Optional[str] = None,
    banner_url: Optional[str] = None,
) -> ui.LayoutView:
    """Monta o painel fixo Components V2 de acesso ao Painel Tático Web da G.A.R."""
    base_url = dashboard_url.strip().rstrip("/")
    view = ui.LayoutView(timeout=None)
    container = create_container(accent_hex)

    add_header(
        container,
        eyebrow="GRUPAMENTO DE APOIO RÁPIDO · 1º BPM",
        title="Painel tático",
        subtitle=(
            "Acompanhe efetivo, apreensões, estatísticas operacionais "
            "e relatórios oficiais em tempo real."
        ),
        logo_url=logo_url,
    )
    add_divider(container, large=True)

    container.add_item(
        ui.Section(
            ui.TextDisplay(
                "**Acesso ao painel**\n"
                "-# Sincronizado automaticamente com os registros e apreensões do Discord."
            ),
            accessory=ui.Button(
                label="Abrir painel",
                style=discord.ButtonStyle.link,
                url=base_url,
            ),
        )
    )
    container.add_item(
        ui.ActionRow(
            ui.Button(
                label="Pilotos",
                style=discord.ButtonStyle.link,
                url=f"{base_url}/pilotos",
            ),
            ui.Button(
                label="Apreensões",
                style=discord.ButtonStyle.link,
                url=f"{base_url}/apreensoes",
            ),
            ui.Button(
                label="Relatórios",
                style=discord.ButtonStyle.link,
                url=f"{base_url}/relatorios",
            ),
        )
    )

    if banner_url:
        add_divider(container, large=True)
        add_banner(container, banner_url)
        add_divider(container, visible=False, large=False)
    else:
        add_divider(container, large=True)

    add_footer(container, "G.A.R · 1º BPM")
    view.add_item(container)
    return view


def build_labeled_select(
    *,
    text: str,
    description: Optional[str],
    placeholder: str,
    options: Sequence[discord.SelectOption],
    min_values: int = 1,
    max_values: int = 1,
    required: bool = True,
    custom_id: Optional[str] = None,
) -> tuple[ui.Label, ui.Select]:
    kwargs: dict = {
        "placeholder": placeholder,
        "options": list(options)[:25],
        "min_values": min_values,
        "max_values": min(max_values, len(options), 25),
        "required": required,
    }
    if custom_id is not None:
        kwargs["custom_id"] = custom_id
    select = ui.Select(**kwargs)
    label = ui.Label(text=text, description=description, component=select)
    return label, select
