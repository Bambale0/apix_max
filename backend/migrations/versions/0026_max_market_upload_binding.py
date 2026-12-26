"""Private ordered Market upload receipt hashes."""
from alembic import op
import sqlalchemy as sa
revision="0026_max_market_upload_binding"
down_revision="0025_max_market_task_claims"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("max_market_upload_bindings",
        sa.Column("job_id",sa.Integer(),sa.ForeignKey("max_generation_jobs.id"),primary_key=True),
        sa.Column("evidence",sa.JSON(),nullable=False))


def downgrade():
    op.drop_table("max_market_upload_bindings")
