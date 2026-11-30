"""add analysis_directives to analysis_sessions

User-directed analysis: stores the user's method requests, their validated interpretation
and the verified outcome of each. Nullable and additive — existing sessions are unaffected.

Revision ID: b5e1d7c4a2f9
Revises: a7c3e91f2b10
Create Date: 2026-11-30 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b5e1d7c4a2f9'
down_revision: Union[str, None] = 'a7c3e91f2b10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'analysis_sessions',
        sa.Column('analysis_directives', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('analysis_sessions', 'analysis_directives')
