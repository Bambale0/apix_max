"""Private bounded media references and results; original bytes preserved."""
from alembic import op
import sqlalchemy as sa
revision = '0005_max_media'
down_revision = '0004_max_generation_jobs'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('max_media_objects',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('purpose',sa.String(16),nullable=False),
        sa.Column('kind',sa.String(16),nullable=False),
        sa.Column('filename',sa.String(255),nullable=False),
        sa.Column('content_type',sa.String(128),nullable=False),
        sa.Column('size_bytes',sa.Integer,nullable=False),
        sa.Column('sha256',sa.String(64),nullable=False),
        sa.Column('data',sa.LargeBinary,nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("purpose IN ('reference','result')",name='ck_media_purpose'),
        sa.CheckConstraint('size_bytes > 0',name='ck_media_size'))
    op.create_index('ix_max_media_objects_user_id','max_media_objects',['user_id'])


def downgrade():
    op.drop_index('ix_max_media_objects_user_id',table_name='max_media_objects')
    op.drop_table('max_media_objects')
