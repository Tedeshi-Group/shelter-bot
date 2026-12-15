"""add unfreeze_progress for secret pre-New-Year achievement

Revision ID: h3i4j5k6l7m8
Revises: g2h3i4j5k6l7
Create Date: 2026-12-15 19:00:00.000000

Секретная ачивка «разморозка сервера» до Нового года.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'h3i4j5k6l7m8'
down_revision: Union[str, Sequence[str], None] = 'g2h3i4j5k6l7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    result = conn.execute(
        sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
        {"name": table_name},
    )
    return result.fetchone() is not None


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if not _table_exists(conn, 'unfreeze_progress'):
        op.create_table(
            'unfreeze_progress',
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('unfrozen', sa.Boolean(), nullable=False, server_default='0'),
            sa.Column('unfrozen_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('user_discord_id'),
        )

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'unfreeze_progress'):
        op.drop_table('unfreeze_progress')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
