"""add app_settings for currency emoji

Revision ID: g2h3i4j5k6l7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-15 18:30:00.000000

Ключ currency_emoji — raw-эмодзи (unicode или <:name:id>) для отображения валюты.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'g2h3i4j5k6l7'
down_revision: Union[str, Sequence[str], None] = 'f1a2b3c4d5e6'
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

    if not _table_exists(conn, 'app_settings'):
        op.create_table(
            'app_settings',
            sa.Column('key', sa.String(length=64), nullable=False),
            sa.Column('value', sa.String(length=255), nullable=False),
            sa.PrimaryKeyConstraint('key'),
        )

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'app_settings'):
        op.drop_table('app_settings')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
