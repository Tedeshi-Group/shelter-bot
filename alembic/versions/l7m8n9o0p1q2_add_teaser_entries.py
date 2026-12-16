"""add teaser_entries for pre-NY secret contest finds

Revision ID: l7m8n9o0p1q2
Revises: k5l6m7n8o9p0
Create Date: 2026-12-30 12:00:00.000000

Тизер-конкурс «разморозим сервер»: учёт тайных находок участников.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'l7m8n9o0p1q2'
down_revision: Union[str, Sequence[str], None] = 'k5l6m7n8o9p0'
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

    if not _table_exists(conn, 'teaser_entries'):
        op.create_table(
            'teaser_entries',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('secret_key', sa.String(length=64), nullable=False),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_discord_id', 'secret_key', name='uq_teaser_user_secret'),
        )
        op.create_index('ix_teaser_entries_user_discord_id', 'teaser_entries', ['user_discord_id'])

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'teaser_entries'):
        op.drop_index('ix_teaser_entries_user_discord_id', table_name='teaser_entries')
        op.drop_table('teaser_entries')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
