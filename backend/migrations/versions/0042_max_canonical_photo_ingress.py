"""Isolated canonical reference ingress account scope and explicit native draft."""
from alembic import op
import sqlalchemy as sa
revision="0042_max_canonical_photo_ingress"
down_revision="0041_max_canonical_photo_refs"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_canonical_photo_ingress",
        sa.Column("source_id",sa.String(36),sa.ForeignKey("max_media_objects.id"),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("size_bytes",sa.Integer(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","account_id","sha256",name="uq_max_canonical_ingress_digest"))
    op.create_index("ix_max_canonical_photo_ingress_user_id","max_canonical_photo_ingress",["user_id"])
    op.create_table("max_canonical_photo_ingress_drafts",
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("active",sa.Boolean(),nullable=False))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_photo_ingress")):
        raise RuntimeError("Canonical photo ingress account evidence must be preserved")
    op.drop_table("max_canonical_photo_ingress_drafts")
    op.drop_table("max_canonical_photo_ingress")
