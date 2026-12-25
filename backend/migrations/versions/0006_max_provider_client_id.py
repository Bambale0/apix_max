"""Persist provider request UUID before the first billable attempt."""
from alembic import op
import sqlalchemy as sa
revision = '0006_max_provider_client_id'
down_revision = '0005_max_media'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('max_generation_jobs',sa.Column('provider_client_id',sa.String(36),nullable=True))
    op.create_index('uq_max_generation_jobs_provider_client_id','max_generation_jobs',['provider_client_id'],unique=True)


def downgrade():
    op.drop_index('uq_max_generation_jobs_provider_client_id',table_name='max_generation_jobs')
    op.drop_column('max_generation_jobs','provider_client_id')
