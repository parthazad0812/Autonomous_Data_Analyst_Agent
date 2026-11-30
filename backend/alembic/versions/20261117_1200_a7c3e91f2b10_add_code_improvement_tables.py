"""add_code_improvement_tables

Revision ID: a7c3e91f2b10
Revises: cc76b8047472
Create Date: 2026-11-17 12:00:00.000000

Adds the Code Improvement Studio tables. Purely additive: no existing table is touched.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a7c3e91f2b10'
down_revision: Union[str, None] = 'cc76b8047472'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table('code_improvement_sessions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=True),
    sa.Column('original_filename', sa.String(length=500), nullable=False),
    sa.Column('programming_language', sa.String(length=50), nullable=False),
    sa.Column('file_size_bytes', sa.BigInteger(), nullable=False),
    sa.Column('line_count', sa.Integer(), nullable=False),
    sa.Column('source_sha256', sa.String(length=64), nullable=False),
    sa.Column('original_source', sa.Text(), nullable=False),
    sa.Column('original_file_location', sa.String(length=500), nullable=True),
    sa.Column('task_prompt', sa.Text(), nullable=False),
    sa.Column('technical_methodology', sa.Text(), nullable=True),
    sa.Column('analytical_methodology', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=50), nullable=False),
    sa.Column('stage', sa.String(length=100), nullable=True),
    sa.Column('current_iteration', sa.Integer(), nullable=False),
    sa.Column('final_status', sa.String(length=50), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('upload_warnings', JSONB, nullable=True),
    sa.Column('environment', JSONB, nullable=True),
    sa.Column('capabilities', JSONB, nullable=True),
    sa.Column('original_assessment', JSONB, nullable=True),
    sa.Column('baseline_validation', JSONB, nullable=True),
    sa.Column('comparative_metrics', JSONB, nullable=True),
    sa.Column('total_llm_calls', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_code_improvement_sessions_user_id'), 'code_improvement_sessions', ['user_id'], unique=False)

    op.create_table('code_improvement_iterations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('iteration_number', sa.Integer(), nullable=False),
    sa.Column('input_version', sa.Integer(), nullable=False),
    sa.Column('input_source', sa.Text(), nullable=False),
    sa.Column('generated_source', sa.Text(), nullable=True),
    sa.Column('generated_file_location', sa.String(length=500), nullable=True),
    sa.Column('status', sa.String(length=50), nullable=False),
    sa.Column('validation_status', sa.String(length=50), nullable=True),
    sa.Column('change_summary', sa.Text(), nullable=True),
    sa.Column('improvement_rationale', sa.Text(), nullable=True),
    sa.Column('no_change_reason', sa.Text(), nullable=True),
    sa.Column('methodology_adherence', JSONB, nullable=True),
    sa.Column('methodology_conflicts', JSONB, nullable=True),
    sa.Column('carried_in_errors', JSONB, nullable=True),
    sa.Column('unresolved_errors', JSONB, nullable=True),
    sa.Column('resolved_errors', JSONB, nullable=True),
    sa.Column('diff', JSONB, nullable=True),
    sa.Column('metrics', JSONB, nullable=True),
    sa.Column('llm_error', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['session_id'], ['code_improvement_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_code_improvement_iterations_session_id'), 'code_improvement_iterations', ['session_id'], unique=False)

    op.create_table('code_execution_attempts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('iteration_id', sa.String(length=36), nullable=True),
    sa.Column('is_baseline', sa.Boolean(), nullable=False),
    sa.Column('attempt_number', sa.Integer(), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('execution_status', sa.String(length=50), nullable=False),
    sa.Column('stdout', sa.Text(), nullable=True),
    sa.Column('stderr', sa.Text(), nullable=True),
    sa.Column('exit_code', sa.Integer(), nullable=True),
    sa.Column('error_type', sa.String(length=50), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('repairable', sa.Boolean(), nullable=False),
    sa.Column('validation_results', JSONB, nullable=True),
    sa.Column('environment_details', JSONB, nullable=True),
    sa.Column('repair_diagnosis', sa.Text(), nullable=True),
    sa.Column('duration_seconds', sa.Numeric(precision=10, scale=3), nullable=True),
    sa.Column('peak_memory_mb', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['code_improvement_sessions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['iteration_id'], ['code_improvement_iterations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_code_execution_attempts_session_id'), 'code_execution_attempts', ['session_id'], unique=False)
    op.create_index(op.f('ix_code_execution_attempts_iteration_id'), 'code_execution_attempts', ['iteration_id'], unique=False)

    op.create_table('code_change_records',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('iteration_id', sa.String(length=36), nullable=False),
    sa.Column('iteration_number', sa.Integer(), nullable=False),
    sa.Column('origin', sa.String(length=30), nullable=False),
    sa.Column('change_type', sa.String(length=50), nullable=False),
    sa.Column('file_reference', sa.String(length=500), nullable=True),
    sa.Column('line_reference', sa.String(length=100), nullable=True),
    sa.Column('old_code', sa.Text(), nullable=True),
    sa.Column('new_code', sa.Text(), nullable=True),
    sa.Column('explanation', sa.Text(), nullable=True),
    sa.Column('rationale', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['code_improvement_sessions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['iteration_id'], ['code_improvement_iterations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_code_change_records_session_id'), 'code_change_records', ['session_id'], unique=False)
    op.create_index(op.f('ix_code_change_records_iteration_id'), 'code_change_records', ['iteration_id'], unique=False)

    op.create_table('code_improvement_reports',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=50), nullable=False),
    sa.Column('report_markdown', sa.Text(), nullable=True),
    sa.Column('report_content', JSONB, nullable=True),
    sa.Column('report_location', sa.String(length=500), nullable=True),
    sa.Column('recommendations', JSONB, nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['code_improvement_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_code_improvement_reports_session_id'), 'code_improvement_reports', ['session_id'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_code_improvement_reports_session_id'), table_name='code_improvement_reports')
    op.drop_table('code_improvement_reports')
    op.drop_index(op.f('ix_code_change_records_iteration_id'), table_name='code_change_records')
    op.drop_index(op.f('ix_code_change_records_session_id'), table_name='code_change_records')
    op.drop_table('code_change_records')
    op.drop_index(op.f('ix_code_execution_attempts_iteration_id'), table_name='code_execution_attempts')
    op.drop_index(op.f('ix_code_execution_attempts_session_id'), table_name='code_execution_attempts')
    op.drop_table('code_execution_attempts')
    op.drop_index(op.f('ix_code_improvement_iterations_session_id'), table_name='code_improvement_iterations')
    op.drop_table('code_improvement_iterations')
    op.drop_index(op.f('ix_code_improvement_sessions_user_id'), table_name='code_improvement_sessions')
    op.drop_table('code_improvement_sessions')
