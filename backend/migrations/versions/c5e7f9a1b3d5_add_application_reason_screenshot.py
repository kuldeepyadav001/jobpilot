"""add failure_reason + screenshot_path to applications

Revision ID: c5e7f9a1b3d5
Revises: b4e6c8d9a1f2
Create Date: 2026-10-08 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5e7f9a1b3d5'
down_revision: Union[str, None] = 'b4e6c8d9a1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # WHY an application is not "applied" (structured reason code) + the failure
    # screenshot path, so the UI can finally show what actually went wrong.
    op.add_column('applications', sa.Column('failure_reason', sa.String(length=50), nullable=True))
    op.add_column('applications', sa.Column('screenshot_path', sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column('applications', 'screenshot_path')
    op.drop_column('applications', 'failure_reason')
