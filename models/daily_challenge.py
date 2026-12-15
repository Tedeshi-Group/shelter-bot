from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class DailyChallenge(Base):
    __tablename__ = "daily_challenges"
    __table_args__ = (
        UniqueConstraint("user_discord_id", "day", name="uq_daily_challenges_user_day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_discord_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.discord_id"))
    day: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD UTC
    event_type_1: Mapped[str] = mapped_column(String(64))
    event_type_2: Mapped[str] = mapped_column(String(64))
    done_1: Mapped[bool] = mapped_column(Boolean, default=False)
    done_2: Mapped[bool] = mapped_column(Boolean, default=False)
    claimed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
