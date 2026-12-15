from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class RoleGrant(Base):
    """Who was given a custom role (privileges), and whether they wear it.

    Privileges apply from the moment of the grant — the recipient does not
    need to press «Забрать роль». Wearing is optional cosmetics (Discord role).
    """

    __tablename__ = "role_grants"
    __table_args__ = (
        UniqueConstraint("role_id", "user_discord_id", name="uq_role_grants_role_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_discord_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.discord_id"))
    granted_by: Mapped[int] = mapped_column(BigInteger)
    worn: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    granted_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    worn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
