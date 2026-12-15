"""drop voice recording tables

Revision ID: d1b2c3d4e5f6
Revises: c0a1b2c3d4e5
Create Date: 2026-08-27 12:05:00.000000

Удаляет систему записи голоса (мастер-бот + воркеры + S3).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'c0a1b2c3d4e5'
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

    # Drop children first (FK -> voice_recordings)
    for table in (
        'voice_recording_tracks',
        'voice_recording_participants',
        'voice_recording_queue',
        'voice_recordings',
    ):
        if _table_exists(conn, table):
            op.drop_table(table)

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    """Восстанавливает схему (без данных)."""
    conn = op.get_bind()
    is_sqlite = conn.dialect.name == 'sqlite'
    if is_sqlite:
        op.execute("PRAGMA foreign_keys=OFF")

    if not _table_exists(conn, 'voice_recordings'):
        op.create_table('voice_recordings',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('channel_id', sa.BigInteger(), nullable=False),
            sa.Column('channel_name', sa.String(length=255), nullable=False),
            sa.Column('worker_bot_id', sa.Integer(), nullable=False),
            sa.Column('started_at', sa.DateTime(), nullable=False),
            sa.Column('ended_at', sa.DateTime(), nullable=True),
            sa.Column('duration_seconds', sa.Integer(), nullable=True),
            sa.Column('s3_key', sa.String(length=512), nullable=True),
            sa.Column('file_size_bytes', sa.BigInteger(), nullable=True),
            sa.Column('status', sa.String(length=20), nullable=False, server_default='recording'),
            sa.Column('error_message', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )

    if not _table_exists(conn, 'voice_recording_participants'):
        op.create_table('voice_recording_participants',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('recording_id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('username', sa.String(length=255), nullable=False),
            sa.Column('joined_at', sa.DateTime(), nullable=False),
            sa.Column('left_at', sa.DateTime(), nullable=True),
            sa.Column('duration_seconds', sa.Integer(), nullable=True),
            sa.ForeignKeyConstraint(['recording_id'], ['voice_recordings.id'], ),
            sa.PrimaryKeyConstraint('id'),
        )

    if not _table_exists(conn, 'voice_recording_queue'):
        op.create_table('voice_recording_queue',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('channel_id', sa.BigInteger(), nullable=False),
            sa.Column('channel_name', sa.String(length=255), nullable=False),
            sa.Column('queued_at', sa.DateTime(), nullable=False),
            sa.Column('status', sa.String(length=20), nullable=False, server_default='waiting'),
            sa.Column('assigned_worker_id', sa.Integer(), nullable=True),
            sa.Column('expires_at', sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint('id'),
        )

    if not _table_exists(conn, 'voice_recording_tracks'):
        op.create_table('voice_recording_tracks',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('recording_id', sa.Integer(), nullable=False),
            sa.Column('user_discord_id', sa.BigInteger(), nullable=False),
            sa.Column('username', sa.String(length=255), nullable=False),
            sa.Column('s3_key', sa.String(length=512), nullable=False),
            sa.Column('file_size_bytes', sa.BigInteger(), nullable=True),
            sa.Column('duration_seconds', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['recording_id'], ['voice_recordings.id'], ),
            sa.PrimaryKeyConstraint('id'),
        )

    if is_sqlite:
        op.execute("PRAGMA foreign_keys=ON")
