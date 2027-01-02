"""Durable canonical one-image video preparation and generation binding."""
from alembic import op
import sqlalchemy as sa
revision="0045_max_canonical_video_ref"
down_revision="0044_max_canonical_av_refs"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_canonical_video_ref_preparations",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("model_key",sa.String(64),nullable=False),
        sa.Column("transfer_id",sa.String(36),nullable=False),
        sa.Column("media_id",sa.String(36),nullable=False),
        sa.Column("media_sha256",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(128),nullable=False),
        sa.Column("preparation_id",sa.String(36)),
        sa.Column("state",sa.String(16),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True)),
        sa.Column("recovery_required",sa.Boolean(),nullable=False),
        sa.Column("cancel_requested",sa.Boolean(),nullable=False),
        sa.Column("error_code",sa.String(64)),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","request_key",name="uq_max_video_ref_request"))
    op.create_index("ix_max_canonical_video_ref_preparations_user_id","max_canonical_video_ref_preparations",["user_id"])
    op.create_index("ix_max_video_ref_one_active","max_canonical_video_ref_preparations",["user_id"],unique=True,
        sqlite_where=sa.text("state IN ('unknown','pending','preparing','held','prepared')"),
        postgresql_where=sa.text("state IN ('unknown','pending','preparing','held','prepared')"))
    op.add_column("max_canonical_generation_intents",sa.Column("video_ref_preparation_id",sa.String(36)))
    op.add_column("max_canonical_video_drafts",sa.Column("video_ref_preparation_id",sa.String(36)))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_video_ref_preparations")):
        raise RuntimeError("Canonical video preparation evidence must be preserved")
    op.drop_column("max_canonical_video_drafts","video_ref_preparation_id")
    op.drop_column("max_canonical_generation_intents","video_ref_preparation_id")
    op.drop_table("max_canonical_video_ref_preparations")
