"""add role_grants (privileges vs wearing)

Revision ID: j4k5l6m7n8o9
Revises: h3i4j5k6l7m8
Create Date: 2026-12-15 19:30:00.000000

Привилегии роли выдаются сразу; кнопка «Забрать роль» — только надеть (worn).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'j4k5l6m7n8o9'
down_revision: Union[str, Sequence[str], None] = 'h3i4j5k6l7m8'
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

    if not _table_exists(conn, 'role_grants'):
        op.create_table(
            'role_grants',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('role_id', sa.BigInteger(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('granted_by', sa.BigInteger(), nullable=False),
            sa.Column('worn', sa.Boolean(), nullable=False, server_default='0'),
            sa.Column('granted_at', sa.DateTime(), nullable=False),
            sa.Column('worn_at', sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(
                ['user_discord_id'], ['users.discord_id'],
                name=op.f('fk_role_grants_user_discord_id_users'),
            ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('role_id', 'user_discord_id', name='uq_role_grants_role_user'),
        )
        op.create_index('ix_role_grants_role_id', 'role_grants', ['role_id'])

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'role_grants'):
        op.drop_index('ix_role_grants_role_id', table_name='role_grants')
        op.drop_table('role_grants')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
