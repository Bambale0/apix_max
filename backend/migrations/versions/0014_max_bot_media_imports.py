"""Private MAX inbound attachment queue bound to a draft and owner."""
from alembic import op
import sqlalchemy as sa
revision='0014_max_bot_media_imports'
down_revision='0013_max_bot_flows'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('max_bot_media_imports',
        sa.Column('id',sa.Integer,primary_key=True),sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('draft_id',sa.String(36),nullable=False),sa.Column('ordinal',sa.Integer,nullable=False),
        sa.Column('kind',sa.String(16),nullable=False),sa.Column('source',sa.JSON,nullable=False),
        sa.Column('status',sa.String(16),nullable=False),sa.Column('media_id',sa.String(36),sa.ForeignKey('max_media_objects.id'),nullable=True),
        sa.Column('attempts',sa.Integer,nullable=False),sa.Column('claim_token',sa.String(36),nullable=True),
        sa.Column('claimed_at',sa.DateTime(timezone=True),nullable=True),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('user_id','draft_id','ordinal',name='uq_bot_media_slot'))
    op.create_index('ix_max_bot_media_imports_user_id','max_bot_media_imports',['user_id'])
    op.create_index('ix_max_bot_media_imports_draft_id','max_bot_media_imports',['draft_id'])

def downgrade():
    op.drop_table('max_bot_media_imports')
