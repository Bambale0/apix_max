"""Durable private MAX result delivery requests and individual parts."""
from alembic import op
import sqlalchemy as sa
revision='0015_max_bot_result_delivery'
down_revision='0014_max_bot_media_imports'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('max_bot_result_requests',sa.Column('job_id',sa.Integer,sa.ForeignKey('max_generation_jobs.id'),primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),sa.Column('status',sa.String(16),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))
    op.create_index('ix_max_bot_result_requests_user_id','max_bot_result_requests',['user_id'])
    op.create_table('max_bot_result_parts',sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('job_id',sa.Integer,sa.ForeignKey('max_bot_result_requests.job_id'),nullable=False),
        sa.Column('ordinal',sa.Integer,nullable=False),sa.Column('media_id',sa.String(36),sa.ForeignKey('max_media_objects.id'),nullable=True),
        sa.Column('text',sa.String(4000),nullable=False),sa.Column('status',sa.String(24),nullable=False),
        sa.Column('attachment',sa.JSON,nullable=True),sa.Column('attempts',sa.Integer,nullable=False),
        sa.Column('next_at',sa.DateTime(timezone=True),nullable=False),sa.Column('sent_mid',sa.String(256),nullable=True),
        sa.UniqueConstraint('job_id','ordinal',name='uq_bot_result_part'))
    op.create_index('ix_max_bot_result_parts_job_id','max_bot_result_parts',['job_id'])

def downgrade():
    op.drop_table('max_bot_result_parts')
    op.drop_table('max_bot_result_requests')
