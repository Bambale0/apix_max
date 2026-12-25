"""Revocable explicit MAX-only publications and unique user likes."""
from alembic import op
import sqlalchemy as sa
revision = '0007_max_feed'
down_revision = '0006_max_provider_client_id'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('max_feed_publications',
        sa.Column('generation_id',sa.Integer,sa.ForeignKey('max_generation_jobs.id'),primary_key=True),
        sa.Column('public_key',sa.String(36),unique=True,nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))
    op.create_table('max_feed_likes',
        sa.Column('generation_id',sa.Integer,sa.ForeignKey('max_feed_publications.generation_id',ondelete='CASCADE'),primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))

def downgrade():
    op.drop_table('max_feed_likes')
    op.drop_table('max_feed_publications')
