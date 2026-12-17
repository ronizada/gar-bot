from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Sequence

import discord

from core.nickname import parse_nickname
from database.models import CargoInterno, Patente

# Aceita também siglas compostas com espaço (ex.: "3º SGT. Fulano | 123", "SUB TEN. Fulano | 456")
_LOOSE_NICK_PATTERN = re.compile(
    r"^(?P<prefix>.+?)\s*\|\s*(?P<passaporte>[A-Za-z0-9._-]{1,32})$"
)

_REG_NOME_RE = re.compile(
    r"(?im)^\s*\*{0,2}\s*(?:nome(?:\s*\(qra\))?|qra)\s*:\s*\*{0,2}\s*(.+?)\s*$"
)
_REG_PATENTE_RE = re.compile(
    r"(?im)^\s*\*{0,2}\s*patente\s*:\s*\*{0,2}\s*(.+?)\s*$"
)
_REG_ID_RE = re.compile(
    r"(?im)^\s*\*{0,2}\s*(?:id|passaporte)\s*:\s*\*{0,2}\s*#?([A-Za-z0-9._-]{1,32})\b"
)


@dataclass(frozen=True)
class HistoricalRegistration:
    discord_id: int
    nome_rp: Optional[str] = None
    patente_text: Optional[str] = None
    passaporte_id: Optional[str] = None


@dataclass(frozen=True)
class ImportCandidate:
    discord_id: int
    display_name: str
    nome_rp: str
    passaporte_id: str
    patente: Patente
    cargo_interno: CargoInterno
    fonte: str  # "apelido" | "historico" | "apelido+historico"


@dataclass(frozen=True)
class ImportSkipped:
    discord_id: int
    display_name: str
    motivo: str


def _norm_key(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = stripped.lower().replace("º", "").replace("°", "")
    return re.sub(r"[^a-z0-9]+", "", cleaned)


def parse_registration_message(
    author_id: int, content: str
) -> Optional[HistoricalRegistration]:
    """
    Extrai Nome (QRA), Patente e ID de mensagens de canais antigos de registro
    no formato:
        Nome: Lucas Ferreira Silva
        Patente: Soldado
        ID: 336
    """
    if not content:
        return None
    nome_m = _REG_NOME_RE.search(content)
    pat_m = _REG_PATENTE_RE.search(content)
    id_m = _REG_ID_RE.search(content)

    nome = " ".join(nome_m.group(1).strip().strip("*").split())[:100] if nome_m else None
    patente = " ".join(pat_m.group(1).strip().strip("*").split())[:60] if pat_m else None
    passaporte = id_m.group(1).strip().strip("*")[:32] if id_m else None

    if not any((nome, patente, passaporte)):
        return None

    return HistoricalRegistration(
        discord_id=author_id,
        nome_rp=nome or None,
        patente_text=patente or None,
        passaporte_id=passaporte or None,
    )


def match_patente(
    raw_token: str | None, patentes: Sequence[Patente]
) -> Optional[Patente]:
    """
    Combina sigla ou nome de patente de forma tolerante a maiúsculas, pontos e acentos.
    Exemplos: 'SD.', 'SD', 'sd.', 'Soldado', '3ºSGT.', '3SGT', 'SubTen', 'CAP.'.
    """
    if not raw_token:
        return None
    key = _norm_key(raw_token)
    if not key:
        return None

    for pat in patentes:
        if _norm_key(pat.sigla) == key or _norm_key(pat.nome) == key:
            return pat

    # Apelidos curtos comuns de patentes militares brasileiras
    short_aliases = {
        "rec": "rec",
        "sd": "sd",
        "sold": "sd",
        "cb": "cb",
        "cabo": "cb",
        "3sgt": "3sgt",
        "3osgt": "3sgt",
        "2sgt": "2sgt",
        "2osgt": "2sgt",
        "1sgt": "1sgt",
        "1osgt": "1sgt",
        "sub": "subten",
        "st": "subten",
        "subten": "subten",
        "subtenente": "subten",
        "ten": "ten",
        "1ten": "ten",
        "2ten": "ten",
        "cap": "cap",
        "capitao": "cap",
    }
    mapped = short_aliases.get(key)
    if mapped:
        for pat in patentes:
            if _norm_key(pat.sigla) == mapped or _norm_key(pat.nome) == mapped:
                return pat

    return None


def _split_nick_with_patentes(
    raw_nick: str, patentes: Sequence[Patente]
) -> tuple[Optional[Patente], Optional[str], Optional[str]]:
    """
    Extrai (Patente, nome_rp, passaporte_id) de apelidos como:
    - 'SD. Marcos Oliveira | 362'
    - '3º Sgt. João Silva | 104'
    - 'Sub Ten. Maria | 99'
    - 'Marcos Oliveira | 362' (sem sigla -> patente=None)
    """
    cleaned = " ".join((raw_nick or "").split()).strip()
    if not cleaned:
        return None, None, None

    # 1. Padrão padrão `<Sigla> <Nome> | <ID>`
    parsed = parse_nickname(cleaned)
    if parsed is not None:
        pat = match_patente(parsed.sigla, patentes)
        if pat is not None:
            return pat, parsed.nome_rp, parsed.passaporte_id

    # 2. Tenta dividir na barra `|` e testar prefixo de 2 tokens ou 1 token como sigla
    m = _LOOSE_NICK_PATTERN.match(cleaned)
    if not m:
        return None, None, None

    prefix = " ".join(m.group("prefix").split()).strip()
    passaporte = m.group("passaporte").strip()
    words = prefix.split()
    if not words:
        return None, None, passaporte

    # Tenta 2 primeiros tokens como sigla composta ("3º Sgt.", "Sub Ten.")
    if len(words) >= 3:
        two_tok = f"{words[0]} {words[1]}"
        pat2 = match_patente(two_tok, patentes)
        if pat2 is not None:
            nome = " ".join(words[2:]).strip()
            return pat2, (nome or None), passaporte

    # Tenta 1º token como sigla ("SD.", "CB.", "CAP.")
    if len(words) >= 2:
        pat1 = match_patente(words[0], patentes)
        if pat1 is not None:
            nome = " ".join(words[1:]).strip()
            return pat1, (nome or None), passaporte

    # Sem sigla reconhecida: retorna nome bruto + passaporte para tentar complementar por cargo/histórico
    return None, prefix, passaporte


def _detect_member_cargo(
    member: discord.Member,
    cargos_internos: Sequence[CargoInterno],
    default_cargo: CargoInterno,
) -> CargoInterno:
    role_ids = {r.id for r in member.roles}
    matched = [c for c in cargos_internos if c.role_id is not None and c.role_id in role_ids]
    if matched:
        matched.sort(key=lambda c: (-c.ordem, c.nome.lower()))
        return matched[0]
    return default_cargo


def _detect_member_patente_role(
    member: discord.Member, patentes: Sequence[Patente]
) -> Optional[Patente]:
    role_ids = {r.id for r in member.roles}
    matched = [p for p in patentes if p.role_id is not None and p.role_id in role_ids]
    if matched:
        matched.sort(key=lambda p: (-p.ordem, p.nome.lower()))
        return matched[0]
    return None


def analyze_member_for_import(
    member: discord.Member,
    *,
    patentes: Sequence[Patente],
    cargos_internos: Sequence[CargoInterno],
    default_cargo: CargoInterno,
    hist_reg: Optional[HistoricalRegistration] = None,
) -> ImportCandidate | ImportSkipped:
    """Analisa um membro do Discord e retorna um candidato pronto ou o motivo de revisão manual."""
    nick_source = member.nick or member.display_name or member.name
    nick_pat, nick_nome, nick_id = _split_nick_with_patentes(nick_source, patentes)
    role_pat = _detect_member_patente_role(member, patentes)
    hist_pat = match_patente(hist_reg.patente_text, patentes) if hist_reg else None

    # Prioridade da patente: sigla do apelido > cargo de patente no Discord > mensagem histórica
    patente = nick_pat or role_pat or hist_pat

    # Prioridade de nome e ID: se o histórico tiver nome/ID completos, usa para evitar corte de 32 chars do Discord
    used_hist = False
    used_nick = bool(nick_pat or nick_nome or nick_id)

    nome_rp = nick_nome
    if hist_reg and hist_reg.nome_rp:
        # Prefere o nome completo do registro antigo quando o apelido foi truncado ou não bateu
        if not nome_rp or len(hist_reg.nome_rp) > len(nome_rp):
            nome_rp = hist_reg.nome_rp
            used_hist = True

    passaporte_id = nick_id
    if hist_reg and hist_reg.passaporte_id:
        # Prefere ID do registro antigo quando apelido cortou o final (ex.: '36' vs '336') ou não tinha ID
        if not passaporte_id or len(hist_reg.passaporte_id) > len(passaporte_id):
            passaporte_id = hist_reg.passaporte_id
            used_hist = True

    if hist_pat is not None and patente is hist_pat and nick_pat is None and role_pat is None:
        used_hist = True

    if not nome_rp or not passaporte_id:
        return ImportSkipped(
            discord_id=member.id,
            display_name=nick_source,
            motivo="Apelido fora do padrão (`<Sigla> <Nome> | <ID>`)",
        )

    if patente is None:
        return ImportSkipped(
            discord_id=member.id,
            display_name=nick_source,
            motivo="Patente não identificada pela sigla do apelido",
        )

    cargo_interno = _detect_member_cargo(member, cargos_internos, default_cargo)

    if used_hist and used_nick:
        fonte = "apelido+historico"
    elif used_hist:
        fonte = "historico"
    else:
        fonte = "apelido"

    return ImportCandidate(
        discord_id=member.id,
        display_name=nick_source,
        nome_rp=nome_rp[:100],
        passaporte_id=passaporte_id[:32],
        patente=patente,
        cargo_interno=cargo_interno,
        fonte=fonte,
    )
