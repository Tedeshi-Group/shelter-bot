from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class NewYearGreeting(Base):
    """Secret New Year greeting queued for local midnight delivery."""

    __tablename__ = "new_year_greetings"

    id: Mapped[int] = mapped_column(primary_key=True)
    author_discord_id: Mapped[int] = mapped_column(BigInteger, index=True)
    recipient_discord_id: Mapped[int] = mapped_column(BigInteger, index=True)
    recipient_tz: Mapped[str] = mapped_column(String(64))
    utc_offset_minutes: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    anonymous: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utc_now)
    deliver_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
