"""add qa_answers table

Revision ID: f5a6b7c8d9e0
Revises: c8d9e0f1a2b3
Create Date: 2026-12-15 10:00:00.000000

B2 (screener Q&A bank): answer a screener question once, reuse it on every
form. Also the source of profile facts (name/email/phone/salary/availability)
for the generic form auto-filler. `question_key` is a normalized form of the
question (lowercase ascii, no punctuation/digits) so re-wordings that
normalize identically collide (409 in the API, unique index here).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f5a6b7c8d9e0'
down_revision: Union[str, None] = 'c8d9e0f1a2b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'qa_answers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('question', sa.String(length=500), nullable=False),
        sa.Column('question_key', sa.String(length=300), nullable=False),
        sa.Column('answer', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('question_key'),
    )
    op.create_index('ix_qa_answers_id', 'qa_answers', ['id'])
    op.create_index('ix_qa_answers_question_key', 'qa_answers', ['question_key'])


def downgrade() -> None:
    op.drop_index('ix_qa_answers_question_key', table_name='qa_answers')
    op.drop_index('ix_qa_answers_id', table_name='qa_answers')
    op.drop_table('qa_answers')
