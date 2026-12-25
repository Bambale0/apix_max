"""Separate payment configuration role and immutable audited revision history."""
from alembic import op
import sqlalchemy as sa
revision="0017_max_payment_admin"
down_revision="0016_max_payments"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_credit_plans",sa.Column("revision",sa.Integer(),server_default=sa.text("1"),nullable=False))
    op.create_table("max_payment_admins",
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True))
    op.create_table("max_payment_config_changes",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("plan_key",sa.String(64),sa.ForeignKey("max_credit_plans.key"),nullable=False),
        sa.Column("provider",sa.String(24),nullable=False),
        sa.Column("admin_user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("before",sa.JSON(),nullable=False),
        sa.Column("after",sa.JSON(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("plan_key","provider","revision",name="uq_payment_config_revision"))

def downgrade():
    op.drop_table("max_payment_config_changes")
    op.drop_table("max_payment_admins")
    op.drop_column("max_credit_plans","revision")
