from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
UTC = timezone.utc


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_brt() -> datetime:
    return datetime.now(BRT)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_brt(dt: datetime) -> datetime:
    return ensure_utc(dt).astimezone(BRT)


def current_week_bounds(ref: datetime | None = None) -> tuple[datetime, datetime]:
    """
    Retorna (inicio_utc, fim_exclusivo_utc) da semana atual em horário de Brasília.
    Regra da GAR: semana começa no Domingo 00:00:00 BRT e termina no Sábado 23:59:59 BRT.
    """
    ref_brt = to_brt(ref) if ref is not None else now_brt()
    # Python weekday(): Segunda=0 ... Sábado=5, Domingo=6
    days_since_sunday = (ref_brt.weekday() + 1) % 7
    sunday_brt = (ref_brt - timedelta(days=days_since_sunday)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    next_sunday_brt = sunday_brt + timedelta(days=7)
    return sunday_brt.astimezone(UTC), next_sunday_brt.astimezone(UTC)


def previous_week_bounds(ref: datetime | None = None) -> tuple[datetime, datetime]:
    """
    Retorna (inicio_utc, fim_exclusivo_utc) da semana passada (Dom 00:00 -> Sáb 23:59:59 BRT).
    """
    curr_start_utc, _ = current_week_bounds(ref)
    curr_start_brt = curr_start_utc.astimezone(BRT)
    prev_start_brt = curr_start_brt - timedelta(days=7)
    return prev_start_brt.astimezone(UTC), curr_start_utc


def format_week_label(start_utc: datetime, end_exclusive_utc: datetime) -> str:
    start_brt = to_brt(start_utc)
    end_inclusive_brt = to_brt(end_exclusive_utc) - timedelta(seconds=1)
    return f"Dom {start_brt:%d/%m/%Y} a Sáb {end_inclusive_brt:%d/%m/%Y}"


def format_brt(dt: datetime) -> str:
    return to_brt(dt).strftime("%d/%m/%Y %H:%M")


def format_discord_ts(dt: datetime, style: str = "f") -> str:
    ts = int(ensure_utc(dt).timestamp())
    return f"<t:{ts}:{style}>"
