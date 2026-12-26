"""Unique immutable association of a Market task ID with one local job."""
from alembic import op
import sqlalchemy as sa
revision="0025_max_market_task_claims"
down_revision="0024_max_referral_risk"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("max_market_task_claims",sa.Column("task_id",sa.String(256),primary_key=True),
        sa.Column("job_id",sa.Integer(),sa.ForeignKey("max_generation_jobs.id"),nullable=False,unique=True))


def downgrade():
    op.drop_table("max_market_task_claims")
