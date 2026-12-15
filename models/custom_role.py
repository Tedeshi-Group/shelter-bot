from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base

if TYPE_CHECKING:
    from models.user import User


class CustomRole(Base):
    __tablename__ = "custom_roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_discord_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.discord_id"), index=True)
    role_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    control_thread_id: Mapped[int] = mapped_column(BigInteger)
    # Permanent private voice channel for this role (category from config).
    voice_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[int] = mapped_column(Integer)
    icon_asset: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )

    owner: Mapped[User] = relationship()
