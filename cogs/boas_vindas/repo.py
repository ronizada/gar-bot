from __future__ import annotations

from typing import Optional

from database.models import BoasVindasConfig
from database.engine import DatabaseManager


class BoasVindasRepository:
    """Camada de acesso a dados da configuração de boas-vindas."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    async def get_config(self, guild_id: int) -> BoasVindasConfig:
        async with self.db.session() as session:
            cfg = await session.get(BoasVindasConfig, guild_id)
            if cfg is None:
                cfg = BoasVindasConfig(guild_id=guild_id, ativo=False, mostrar_banner=True)
                session.add(cfg)
                await session.flush()
            return cfg

    async def update_config(
        self,
        guild_id: int,
        *,
        canal_entrada_id: Optional[int] = None,
        canal_registro_id: Optional[int] = None,
        limpar_canal_registro: bool = False,
        cargo_auto_id: Optional[int] = None,
        limpar_cargo_auto: bool = False,
        mensagem_custom: Optional[str] = None,
        resetar_mensagem: bool = False,
        mostrar_banner: Optional[bool] = None,
        ativo: Optional[bool] = None,
    ) -> BoasVindasConfig:
        async with self.db.session() as session:
            cfg = await session.get(BoasVindasConfig, guild_id)
            if cfg is None:
                cfg = BoasVindasConfig(guild_id=guild_id, ativo=False, mostrar_banner=True)
                session.add(cfg)

            if canal_entrada_id is not None:
                cfg.canal_entrada_id = canal_entrada_id
            if limpar_canal_registro:
                cfg.canal_registro_id = None
            elif canal_registro_id is not None:
                cfg.canal_registro_id = canal_registro_id

            if limpar_cargo_auto:
                cfg.cargo_auto_id = None
            elif cargo_auto_id is not None:
                cfg.cargo_auto_id = cargo_auto_id

            if resetar_mensagem:
                cfg.mensagem_custom = None
            elif mensagem_custom is not None:
                cleaned = mensagem_custom.strip()
                cfg.mensagem_custom = cleaned or None

            if mostrar_banner is not None:
                cfg.mostrar_banner = mostrar_banner
            if ativo is not None:
                cfg.ativo = ativo
            elif canal_entrada_id is not None and not cfg.ativo:
                # Ao definir o canal de entrada pela primeira vez sem passar ativo=False, liga automaticamente.
                cfg.ativo = True

            await session.flush()
            return cfg

    async def set_ativo(self, guild_id: int, ativo: bool) -> BoasVindasConfig:
        async with self.db.session() as session:
            cfg = await session.get(BoasVindasConfig, guild_id)
            if cfg is None:
                cfg = BoasVindasConfig(guild_id=guild_id, ativo=ativo, mostrar_banner=True)
                session.add(cfg)
            else:
                cfg.ativo = ativo
            await session.flush()
            return cfg
