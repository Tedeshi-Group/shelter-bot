"""drop achievements tables

Revision ID: c0a1b2c3d4e5
Revises: fe77d6b7d257
Create Date: 2026-08-27 12:00:00.000000

Удаляет систему достижений.
users.total_messages не трогаем — его использует счётчик сообщений.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c0a1b2c3d4e5'
down_revision: Union[str, Sequence[str], None] = 'fe77d6b7d257'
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

    # Drop children first (FK -> achievements / users)
    for table in ('user_achievements', 'achievement_levels', 'achievements'):
        if _table_exists(conn, table):
            op.drop_table(table)

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    """Восстанавливает схему (без данных и без seed-каталога)."""
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if not _table_exists(conn, 'achievements'):
        op.create_table('achievements',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('name', sa.String(length=100), nullable=False),
            sa.Column('display_name', sa.String(length=100), nullable=False),
            sa.Column('description', sa.String(length=500), nullable=False),
            sa.Column('icon', sa.String(length=50), nullable=True),
            sa.Column('max_level', sa.Integer(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('name'),
        )

    if not _table_exists(conn, 'achievement_levels'):
        op.create_table('achievement_levels',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('achievement_id', sa.Integer(), nullable=False),
            sa.Column('level', sa.Integer(), nullable=False),
            sa.Column('threshold', sa.Integer(), nullable=False),
            sa.Column('role_id', sa.BigInteger(), nullable=True),
            sa.Column('name', sa.String(length=100), nullable=False),
            sa.ForeignKeyConstraint(['achievement_id'], ['achievements.id'], ),
            sa.PrimaryKeyConstraint('id'),
        )

    if not _table_exists(conn, 'user_achievements'):
        op.create_table('user_achievements',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('achievement_id', sa.Integer(), nullable=False),
            sa.Column('level', sa.Integer(), nullable=False),
            sa.Column('unlocked_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['achievement_id'], ['achievements.id'], ),
            sa.ForeignKeyConstraint(['user_discord_id'], ['users.discord_id'], ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_discord_id', 'achievement_id', name='uq_user_achievement'),
        )

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
