"""add alerts table

Revision ID: c8d9e0f1a2b3
Revises: e7a9c1d3f5b2
Create Date: 2026-12-15 09:00:00.000000

B1 (auto status scanner): user-facing notification for every detected change
in a portal application status ("your application was shortlisted"). The
scanner also writes the durable audit row to the existing `status_history`
table; `alerts` carries the extra context the UI needs (portal, job title,
company, the portal's own words, read/unread state).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c8d9e0f1a2b3'
down_revision: Union[str, None] = 'e7a9c1d3f5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('application_id', sa.Integer(), nullable=True),
        sa.Column('portal', sa.String(length=50), nullable=False),
        sa.Column('job_title', sa.String(length=500), nullable=False),
        sa.Column('company', sa.String(length=255), nullable=True),
        sa.Column('old_status', sa.String(length=50), nullable=True),
        sa.Column('new_status', sa.String(length=50), nullable=False),
        sa.Column('portal_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['application_id'], ['applications.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_alerts_id', 'alerts', ['id'])
    op.create_index('ix_alerts_application_id', 'alerts', ['application_id'])
    op.create_index('ix_alerts_new_status', 'alerts', ['new_status'])
    op.create_index('ix_alerts_created_at', 'alerts', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_alerts_created_at', table_name='alerts')
    op.drop_index('ix_alerts_new_status', table_name='alerts')
    op.drop_index('ix_alerts_application_id', table_name='alerts')
    op.drop_index('ix_alerts_id', table_name='alerts')
    op.drop_table('alerts')
