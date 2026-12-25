"""Durable generation jobs and atomically reserved wallet cost."""
from alembic import op
import sqlalchemy as sa
revision = '0004_max_generation_jobs'
down_revision = '0003_max_catalog'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('max_generation_jobs',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('user_id', sa.Integer, sa.ForeignKey('max_users.id'), nullable=False),
        sa.Column('request_key', sa.String(128), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('model_key', sa.String(128), sa.ForeignKey('max_catalog_models.key'), nullable=False),
        sa.Column('catalog_revision', sa.Integer, nullable=False),
        sa.Column('cost_minor', sa.BigInteger, nullable=False),
        sa.Column('payload', sa.JSON, nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('provider_task_id', sa.String(256), nullable=True),
        sa.Column('result', sa.JSON, nullable=True),
        sa.Column('error_code', sa.String(64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('poll_after', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('user_id', 'request_key', name='uq_generation_request'),
        sa.CheckConstraint('cost_minor > 0', name='ck_generation_cost'),
        sa.CheckConstraint("status IN ('pending','submitting','processing','unknown','done','failed')", name='ck_generation_status'))
    op.create_index('ix_max_generation_jobs_user_id','max_generation_jobs',['user_id'])


def downgrade():
    op.drop_index('ix_max_generation_jobs_user_id', table_name='max_generation_jobs')
    op.drop_table('max_generation_jobs')
