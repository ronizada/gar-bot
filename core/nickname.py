from __future__ import annotations

import re
from dataclasses import dataclass

DISCORD_MAX_NICK_LENGTH = 32
_NICK_PATTERN = re.compile(r"^(?P<sigla>\S+)\s+(?P<nome>.+?)\s*\|\s*(?P<passaporte>\S+)$")


@dataclass(frozen=True)
class ParsedNickname:
    sigla: str
    nome_rp: str
    passaporte_id: str


def format_nickname(sigla: str, nome_rp: str, passaporte_id: str) -> str:
    """
    Formata o apelido no padrão oficial da GAR: `<Sigla> <Nome> | <ID>`.
    Exemplo: `Sd. Lucas Silva | 336`.
    Garante o limite máximo de 32 caracteres do Discord preservando a sigla e o ID.
    """
    clean_sigla = sigla.strip()
    clean_nome = " ".join(nome_rp.strip().split())
    clean_id = passaporte_id.strip()

    prefix = f"{clean_sigla} " if clean_sigla else ""
    suffix = f" | {clean_id}" if clean_id else ""

    full = f"{prefix}{clean_nome}{suffix}"
    if len(full) <= DISCORD_MAX_NICK_LENGTH:
        return full

    available_for_name = DISCORD_MAX_NICK_LENGTH - len(prefix) - len(suffix)
    if available_for_name <= 0:
        return full[:DISCORD_MAX_NICK_LENGTH].rstrip()

    truncated_name = clean_nome[:available_for_name].rstrip()
    return f"{prefix}{truncated_name}{suffix}"


def parse_nickname(nick: str | None) -> ParsedNickname | None:
    """Tenta extrair (sigla, nome_rp, passaporte_id) de um apelido no padrão oficial."""
    if not nick:
        return None
    match = _NICK_PATTERN.match(nick.strip())
    if not match:
        return None
    return ParsedNickname(
        sigla=match.group("sigla").strip(),
        nome_rp=" ".join(match.group("nome").strip().split()),
        passaporte_id=match.group("passaporte").strip(),
    )
