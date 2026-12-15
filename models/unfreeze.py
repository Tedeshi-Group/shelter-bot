from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class UnfreezeProgress(Base):
    """Secret pre-New-Year easter egg: freeze-thaw attempts per user."""

    __tablename__ = "unfreeze_progress"

    user_discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    unfrozen: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    unfrozen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
