"""add embedding vectors + near-duplicate flag

Revision ID: d6f8a0b2c4e1
Revises: c5e7f9a1b3d5
Create Date: 2026-10-08 12:00:00.000000

A2 (semantic search + dedup): jobs and resumes carry an embedding vector
(nomic-embed-text, 768-dim) and jobs can flag which canonical job they are a
cross-portal repost of. Native float8[] on Postgres; JSON on SQLite (the
migration test runs on SQLite).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'd6f8a0b2c4e1'
down_revision: Union[str, None] = 'c5e7f9a1b3d5'
branch_labels: Union[str, Union[Sequence[str], None]] = None
depends_on: Union[str, Sequence[str], None] = None

EMBEDDING = sa.ARRAY(sa.Float()).with_variant(sa.JSON(), 'sqlite')


def upgrade() -> None:
    op.add_column('jobs', sa.Column('embedding', EMBEDDING, nullable=True))
    op.add_column('jobs', sa.Column('duplicate_of', sa.Integer(), nullable=True))
    op.create_index('ix_jobs_duplicate_of', 'jobs', ['duplicate_of'])
    op.add_column('resumes', sa.Column('embedding', EMBEDDING, nullable=True))
    # Real FK on Postgres; SQLite (the migration test) cannot ALTER ADD CONSTRAINT.
    if op.get_context().dialect.name != 'sqlite':
        op.create_foreign_key('fk_jobs_duplicate_of_jobs', 'jobs', 'jobs', ['duplicate_of'], ['id'])


def downgrade() -> None:
    op.drop_column('resumes', 'embedding')
    if op.get_context().dialect.name != 'sqlite':
        op.drop_constraint('fk_jobs_duplicate_of_jobs', 'jobs', type_='foreignkey')
    op.drop_index('ix_jobs_duplicate_of', table_name='jobs')
    op.drop_column('jobs', 'duplicate_of')
    op.drop_column('jobs', 'embedding')
