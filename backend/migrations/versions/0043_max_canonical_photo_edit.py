"""Exact ordered edit transport evidence and private local slot draft."""
from alembic import op
import sqlalchemy as sa
revision="0043_max_canonical_photo_edit"
down_revision="0042_max_canonical_photo_ingress"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_canonical_generation_intents",sa.Column("edit_transfer_ids",sa.JSON(none_as_null=True)))
    op.add_column("max_canonical_generation_intents",sa.Column("edit_media_ids",sa.JSON(none_as_null=True)))
    op.create_table("max_canonical_photo_edit_drafts",
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("slots",sa.JSON(),nullable=False),
        sa.Column("awaiting",sa.Boolean(),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_generation_intents WHERE edit_transfer_ids IS NOT NULL")):
        raise RuntimeError("Canonical edit transport evidence must be preserved")
    op.drop_table("max_canonical_photo_edit_drafts")
    with op.batch_alter_table("max_canonical_generation_intents") as batch:
        batch.drop_column("edit_media_ids");batch.drop_column("edit_transfer_ids")
