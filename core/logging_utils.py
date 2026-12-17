from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import Optional

# Códigos ANSI (funcionam no Windows Terminal, PowerShell, cmd moderno e console Linux/Discloud)
RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"

FG_GRAY = "\x1b[90m"
FG_SILVER = "\x1b[37m"
FG_WHITE = "\x1b[97m"
FG_GOLD = "\x1b[38;5;179m"     # Dourado tático (#d8b268)
FG_BLUE = "\x1b[38;5;74m"      # Azul aço (#6ea8d6)
FG_CYAN = "\x1b[38;5;73m"      # Ciano petróleo (#5bb5b8)
FG_GREEN = "\x1b[38;5;78m"     # Esmeralda tático (#58b992)
FG_VIOLET = "\x1b[38;5;140m"   # Ardósia violeta (#978ec4)
FG_COPPER = "\x1b[38;5;173m"   # Cobre / âmbar (#c98a6b)
FG_YELLOW = "\x1b[93m"
FG_RED = "\x1b[91m"

# Mapeamento logger_name -> (etiqueta curta fixa, cor ANSI)
CATEGORY_MAP: tuple[tuple[str, str, str], ...] = (
    ("gar_bot.boot", "BOOT", FG_GOLD),
    ("gar_bot.db", "BANCO", FG_CYAN),
    ("gar_bot.cogs", "COGS", FG_BLUE),
    ("gar_bot.slash", "SLASH", FG_VIOLET),
    ("gar_bot.status", "STATUS", FG_GRAY),
    ("cogs.membros", "MEMBROS", FG_GREEN),
    ("cogs.apreensoes", "APREENSÃO", FG_COPPER),
    ("cogs.boas_vindas", "ENTRADA", FG_CYAN),
    ("cogs.configuracao", "CONFIG", FG_BLUE),
    ("cogs.admin_cogs", "COGS", FG_BLUE),
    ("database", "BANCO", FG_CYAN),
    ("discord.gateway", "DISCORD", FG_SILVER),
    ("discord.client", "DISCORD", FG_SILVER),
    ("discord", "DISCORD", FG_SILVER),
    ("gar_bot", "SISTEMA", FG_GOLD),
)

IGNORED_DISCORD_VOICE_SNIPPETS = (
    "PyNaCl is not installed, voice will NOT be supported",
    "davey is not installed, voice will NOT be supported",
)


def _enable_windows_ansi() -> bool:
    """Ativa suporte a sequências ANSI (VT100) no console nativo do Windows."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
            kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        return True
    except Exception:
        return True


def _resolve_category(logger_name: str) -> tuple[str, str]:
    for prefix, label, color in CATEGORY_MAP:
        if logger_name == prefix or logger_name.startswith(f"{prefix}."):
            return label, color
    short = logger_name.split(".")[-1].upper()[:9]
    return short or "GERAL", FG_SILVER


class _VoiceNoiseFilter(logging.Filter):
    """Remove avisos inúteis de biblioteca de voz do discord.py (bot não usa canais de voz)."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not any(snippet in msg for snippet in IGNORED_DISCORD_VOICE_SNIPPETS)


class TacticalConsoleFormatter(logging.Formatter):
    """Formatter colorido, alinhado e separado por categoria operacional."""

    def __init__(self, *, use_color: bool = True) -> None:
        super().__init__(datefmt="%H:%M:%S")
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        timestamp = self.formatTime(record, self.datefmt)
        cat_label, cat_color = _resolve_category(record.name)
        level_no = record.levelno

        if level_no >= logging.ERROR:
            lvl_tag, lvl_color, msg_color = "ERR", FG_RED, FG_RED
        elif level_no >= logging.WARNING:
            lvl_tag, lvl_color, msg_color = "WRN", FG_YELLOW, FG_YELLOW
        elif level_no >= logging.INFO:
            lvl_tag, lvl_color, msg_color = "INF", FG_GRAY, FG_WHITE
        else:
            lvl_tag, lvl_color, msg_color = "DBG", FG_GRAY, FG_GRAY

        message = record.getMessage()
        if record.exc_info:
            exc_text = self.formatException(record.exc_info)
            message = f"{message}\n{exc_text}"

        cat_padded = f"{cat_label:<9}"

        if not self.use_color:
            return f"{timestamp}  {lvl_tag}  [{cat_padded}]  {message}"

        return (
            f"{FG_GRAY}{timestamp}{RESET}  "
            f"{lvl_color}{lvl_tag}{RESET}  "
            f"{cat_color}{BOLD}{cat_padded}{RESET}  "
            f"{FG_GRAY}│{RESET}  "
            f"{msg_color}{message}{RESET}"
        )


def configure_tactical_logging(level_name: str = "INFO") -> bool:
    """Configura logging colorido e categorizado para o Bot G.A.R."""
    use_color = _enable_windows_ansi()
    level = getattr(logging, (level_name or "INFO").upper(), logging.INFO)

    # Garante UTF-8 no stdout/stderr do Windows para bordas e acentos sem quebrar
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(TacticalConsoleFormatter(use_color=use_color))
    handler.addFilter(_VoiceNoiseFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(handler)

    logging.getLogger("discord.http").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    return use_color


def print_startup_banner(*, use_color: bool = True) -> None:
    """Imprime cabeçalho limpo de inicialização no console."""
    line = "─" * 64
    if not use_color:
        print(f"\n{line}")
        print("  G.A.R · 1º BPM  —  BOT G.A.R (DISCORD)")
        print(f"{line}\n", flush=True)
        return

    print(f"\n{FG_GRAY}{line}{RESET}")
    print(
        f"  {FG_GOLD}{BOLD}G.A.R · 1º BPM{RESET}  "
        f"{FG_GRAY}—{RESET}  "
        f"{FG_WHITE}{BOLD}BOT G.A.R{RESET} "
        f"{FG_GRAY}(Bot Operacional){RESET}"
    )
    print(f"{FG_GRAY}{line}{RESET}\n", flush=True)


def print_ready_summary(
    *,
    bot_tag: str,
    bot_id: Optional[int],
    guild_count: int,
    cogs: list[str],
    synced_commands: int,
    sync_scope: str,
    database_url: str,
    pilotos_ativos: int,
    apreensoes_semana: int,
    use_color: bool = True,
) -> None:
    """Imprime painel resumido organizado assim que o bot fica online."""
    cog_names = ", ".join(c.removeprefix("cogs.") for c in cogs) or "nenhum"
    rows = [
        ("Bot", f"{bot_tag} ({bot_id or 'N/A'})", FG_WHITE),
        ("Servidores", f"{guild_count} conectado(s)", FG_GREEN),
        ("Comandos", f"{synced_commands} slash ({sync_scope})", FG_VIOLET),
        ("Módulos", f"{len(cogs)} ativos ({cog_names})", FG_BLUE),
        ("Efetivo", f"{pilotos_ativos} pilotos ativos · {apreensoes_semana} apreensões na semana", FG_GOLD),
        ("Banco", database_url, FG_CYAN),
    ]

    width = 76
    top = "┌" + "─" * width + "┐"
    mid = "├" + "─" * width + "┤"
    bot = "└" + "─" * width + "┘"

    if not use_color:
        print(f"\n{top}")
        print(f"│ {'BOT ONLINE · PRONTO PARA OPERAÇÃO':<{width - 2}} │")
        print(mid)
        for label, value, _ in rows:
            txt = f"{label:<11} {value}"
            if len(txt) > width - 2:
                txt = txt[: width - 5] + "..."
            print(f"│ {txt:<{width - 2}} │")
        print(f"{bot}\n", flush=True)
        return

    print(f"\n{FG_GRAY}{top}{RESET}")
    header_txt = "●  BOT ONLINE · PRONTO PARA OPERAÇÃO"
    pad_h = max(0, width - 2 - len(header_txt))
    print(
        f"{FG_GRAY}│{RESET} {FG_GREEN}{BOLD}●{RESET}  "
        f"{FG_WHITE}{BOLD}BOT ONLINE{RESET} {FG_GRAY}· PRONTO PARA OPERAÇÃO{RESET}"
        f"{' ' * pad_h} {FG_GRAY}│{RESET}"
    )
    print(f"{FG_GRAY}{mid}{RESET}")
    for label, value, val_color in rows:
        max_val = width - 15
        shown = value if len(value) <= max_val else value[: max_val - 3] + "..."
        pad = max(0, max_val - len(shown))
        print(
            f"{FG_GRAY}│{RESET} {FG_GRAY}{label:<11}{RESET} "
            f"{val_color}{shown}{RESET}{' ' * pad}  {FG_GRAY}│{RESET}"
        )
    print(f"{FG_GRAY}{bot}{RESET}\n", flush=True)
