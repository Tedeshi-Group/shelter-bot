"""add new_year_greetings for secret midnight deliveries

Revision ID: m8n9o0p1q2r3
Revises: l7m8n9o0p1q2
Create Date: 2026-12-30 13:00:00.000000

Тайные поздравления: доставка в полночь Нового года по TZ получателя.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'm8n9o0p1q2r3'
down_revision: Union[str, Sequence[str], None] = 'l7m8n9o0p1q2'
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

    if not _table_exists(conn, 'new_year_greetings'):
        op.create_table(
            'new_year_greetings',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('author_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('recipient_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('recipient_tz', sa.String(length=64), nullable=False),
            sa.Column('utc_offset_minutes', sa.Integer(), nullable=False),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('anonymous', sa.Boolean(), nullable=False, server_default='0'),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.Column('deliver_at', sa.DateTime(), nullable=False),
            sa.Column('delivered_at', sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index('ix_new_year_greetings_author_discord_id', 'new_year_greetings', ['author_discord_id'])
        op.create_index('ix_new_year_greetings_recipient_discord_id', 'new_year_greetings', ['recipient_discord_id'])
        op.create_index('ix_new_year_greetings_deliver_at', 'new_year_greetings', ['deliver_at'])

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'new_year_greetings'):
        op.drop_index('ix_new_year_greetings_deliver_at', table_name='new_year_greetings')
        op.drop_index('ix_new_year_greetings_recipient_discord_id', table_name='new_year_greetings')
        op.drop_index('ix_new_year_greetings_author_discord_id', table_name='new_year_greetings')
        op.drop_table('new_year_greetings')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
