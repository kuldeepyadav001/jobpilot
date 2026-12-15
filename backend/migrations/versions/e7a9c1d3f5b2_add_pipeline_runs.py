"""add pipeline_runs table

Revision ID: e7a9c1d3f5b2
Revises: d6f8a0b2c4e1
Create Date: 2026-12-15 06:00:00.000000

A3 (run history): durable record of every pipeline run — start/finish time,
trigger, status, what it did (stats JSON) and any error. Previously run-state
lived only in process memory and was lost on restart.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e7a9c1d3f5b2'
down_revision: Union[str, None] = 'd6f8a0b2c4e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'pipeline_runs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('trigger', sa.String(length=20), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_step', sa.String(length=255), nullable=True),
        sa.Column('stats', sa.JSON(), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_pipeline_runs_id', 'pipeline_runs', ['id'])
    op.create_index('ix_pipeline_runs_trigger', 'pipeline_runs', ['trigger'])
    op.create_index('ix_pipeline_runs_status', 'pipeline_runs', ['status'])


def downgrade() -> None:
    op.drop_index('ix_pipeline_runs_status', table_name='pipeline_runs')
    op.drop_index('ix_pipeline_runs_trigger', table_name='pipeline_runs')
    op.drop_index('ix_pipeline_runs_id', table_name='pipeline_runs')
    op.drop_table('pipeline_runs')
