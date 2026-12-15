"""add season column to point_transactions

Revision ID: f1a2b3c4d5e6
Revises: e7f8a9b0c1d2
Create Date: 2026-12-15 18:00:00.000000

Валюта считается в рамках сезона (снежки/цветочки/лучики/листики).
Балансы между сезонами не переносятся; season_key = "<start_year>-<season>".
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'e7f8a9b0c1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    result = conn.execute(sa.text(f"PRAGMA table_info({table_name})"))
    return any(row[1] == column_name for row in result.fetchall())


def _current_season_key() -> str:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    month = now.month
    year = now.year
    if month == 12:
        return f"{year}-winter"
    if month in (1, 2):
        return f"{year - 1}-winter"
    if month in (3, 4, 5):
        return f"{year}-spring"
    if month in (6, 7, 8):
        return f"{year}-summer"
    return f"{year}-autumn"


def upgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if not _column_exists(conn, 'point_transactions', 'season'):
        with op.batch_alter_table('point_transactions') as batch_op:
            batch_op.add_column(sa.Column('season', sa.String(length=16), nullable=True))
        season = _current_season_key()
        conn.execute(
            sa.text("UPDATE point_transactions SET season = :s WHERE season IS NULL"),
            {"s": season},
        )
        with op.batch_alter_table('point_transactions') as batch_op:
            batch_op.alter_column('season', existing_type=sa.String(length=16), nullable=False)

    # Second index for per-season SUM queries.
    try:
        op.create_index(
            'ix_point_transactions_user_season',
            'point_transactions',
            ['user_discord_id', 'season'],
        )
    except Exception:
        # Already created by SQLAlchemy metadata / prior run.
        pass

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    try:
        op.drop_index('ix_point_transactions_user_season', table_name='point_transactions')
    except Exception:
        pass

    if _column_exists(conn, 'point_transactions', 'season'):
        with op.batch_alter_table('point_transactions') as batch_op:
            batch_op.drop_column('season')

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
