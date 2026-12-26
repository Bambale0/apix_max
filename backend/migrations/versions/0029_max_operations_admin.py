"""Role and bounded operational queue indexes for read-only MAX monitoring."""
from alembic import op
import sqlalchemy as sa
revision="0029_max_operations_admin"
down_revision="0028_max_user_admin"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("max_operations_admins",sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True))
    for name,column in (("status","status"),("kind","kind"),("model","model_key")):
        op.create_index("ix_max_generation_ops_"+name+"_id","max_generation_jobs",[column,"id"])


def downgrade():
    for name in ("model","kind","status"):
        op.drop_index("ix_max_generation_ops_"+name+"_id",table_name="max_generation_jobs")
    op.drop_table("max_operations_admins")
