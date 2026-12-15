"""add voice_channel_id to custom_roles

Revision ID: k5l6m7n8o9p0
Revises: j4k5l6m7n8o9
Create Date: 2026-12-15 20:00:00.000000

Постоянный приватный войс-канал на каждую кастомную роль.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'k5l6m7n8o9p0'
down_revision: Union[str, Sequence[str], None] = 'j4k5l6m7n8o9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    result = conn.execute(sa.text(f"PRAGMA table_info({table_name})"))
    return any(row[1] == column_name for row in result.fetchall())


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if not _column_exists(conn, 'custom_roles', 'voice_channel_id'):
        with op.batch_alter_table('custom_roles') as batch_op:
            batch_op.add_column(sa.Column('voice_channel_id', sa.BigInteger(), nullable=True))

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _column_exists(conn, 'custom_roles', 'voice_channel_id'):
        with op.batch_alter_table('custom_roles') as batch_op:
            batch_op.drop_column('voice_channel_id')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
