"""new year update: points, daily challenges, custom roles

Revision ID: e7f8a9b0c1d2
Revises: d1b2c3d4e5f6
Create Date: 2026-12-30 12:00:00.000000

Новогоднее обновление:
- users.points — денормализованный баланс
- point_transactions — ledger начислений/списаний
- daily_challenges — дейлик-лотерея (2 события за сутки)
- custom_roles — кастомные роли + тред управления
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e7f8a9b0c1d2'
down_revision: Union[str, Sequence[str], None] = 'd1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    result = conn.execute(
        sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
        {"name": table_name},
    )
    return result.fetchone() is not None


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    result = conn.execute(sa.text(f"PRAGMA table_info({table_name})"))
    return any(row[1] == column_name for row in result.fetchall())


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    # 1) users.points
    if not _column_exists(conn, 'users', 'points'):
        with op.batch_alter_table('users') as batch_op:
            batch_op.add_column(
                sa.Column('points', sa.Integer(), nullable=False, server_default='0')
            )

    # 2) point_transactions
    if not _table_exists(conn, 'point_transactions'):
        op.create_table(
            'point_transactions',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('amount', sa.Integer(), nullable=False),
            sa.Column('reason', sa.String(length=64), nullable=False),
            sa.Column('source_type', sa.String(length=32), nullable=True),
            sa.Column('source_id', sa.BigInteger(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(
                ['user_discord_id'], ['users.discord_id'],
                name=op.f('fk_point_transactions_user_discord_id_users'),
            ),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index(
            'ix_point_transactions_user',
            'point_transactions',
            ['user_discord_id'],
        )
        # UNIQUE (source_type, source_id) — идемпотентность начислений.
        # NULL в source_* в SQLite в unique-индексе различимы.
        op.create_index(
            'uq_point_transactions_source',
            'point_transactions',
            ['source_type', 'source_id'],
            unique=True,
        )

    # 3) daily_challenges
    if not _table_exists(conn, 'daily_challenges'):
        op.create_table(
            'daily_challenges',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('day', sa.String(length=10), nullable=False),
            sa.Column('event_type_1', sa.String(length=64), nullable=False),
            sa.Column('event_type_2', sa.String(length=64), nullable=False),
            sa.Column('done_1', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('done_2', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('claimed', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(
                ['user_discord_id'], ['users.discord_id'],
                name=op.f('fk_daily_challenges_user_discord_id_users'),
            ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint(
                'user_discord_id', 'day',
                name='uq_daily_challenges_user_day',
            ),
        )

    # 4) custom_roles
    if not _table_exists(conn, 'custom_roles'):
        op.create_table(
            'custom_roles',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('owner_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('role_id', sa.BigInteger(), nullable=False),
            sa.Column('control_thread_id', sa.BigInteger(), nullable=False),
            sa.Column('name', sa.String(length=100), nullable=False),
            sa.Column('color', sa.Integer(), nullable=False),
            sa.Column('icon_asset', sa.String(length=255), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(
                ['owner_discord_id'], ['users.discord_id'],
                name=op.f('fk_custom_roles_owner_discord_id_users'),
            ),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('role_id', name='uq_custom_roles_role_id'),
        )
        op.create_index(
            'ix_custom_roles_owner_discord_id',
            'custom_roles',
            ['owner_discord_id'],
        )

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if _table_exists(conn, 'custom_roles'):
        op.drop_index('ix_custom_roles_owner_discord_id', table_name='custom_roles')
        op.drop_table('custom_roles')

    if _table_exists(conn, 'daily_challenges'):
        op.drop_table('daily_challenges')

    if _table_exists(conn, 'point_transactions'):
        op.drop_index('uq_point_transactions_source', table_name='point_transactions')
        op.drop_index('ix_point_transactions_user', table_name='point_transactions')
        op.drop_table('point_transactions')

    if _column_exists(conn, 'users', 'points'):
        with op.batch_alter_table('users') as batch_op:
            batch_op.drop_column('points')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
