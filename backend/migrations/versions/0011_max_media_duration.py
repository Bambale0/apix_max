"""Measured private media duration, never client-supplied."""
from alembic import op
import sqlalchemy as sa
revision='0011_max_media_duration'
down_revision='0010_max_curated_trends'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('max_media_objects',sa.Column('duration_us',sa.BigInteger,nullable=True))

def downgrade():
    op.drop_column('max_media_objects','duration_us')
