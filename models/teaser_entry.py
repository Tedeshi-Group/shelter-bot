from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TeaserEntry(Base):
    """One secret find per user (pre-NY teaser contest)."""

    __tablename__ = "teaser_entries"
    __table_args__ = (
        UniqueConstraint("user_discord_id", "secret_key", name="uq_teaser_user_secret"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_discord_id: Mapped[int] = mapped_column(BigInteger, index=True)
    secret_key: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utc_now)
