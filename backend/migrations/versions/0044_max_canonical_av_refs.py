"""Private canonical AV original staging, transfer and arm; no generation."""
from alembic import op
import sqlalchemy as sa
revision="0044_max_canonical_av_refs"
down_revision="0043_max_canonical_photo_edit"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_canonical_av_reference_transfers",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("source_id",sa.String(36),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("kind",sa.String(8),nullable=False),
        sa.Column("mime",sa.String(128),nullable=False),
        sa.Column("size_bytes",sa.Integer(),nullable=False),
        sa.Column("request_key",sa.String(128),nullable=False),
        sa.Column("upload_id",sa.String(36)),
        sa.Column("media_id",sa.String(36)),
        sa.Column("media_mime",sa.String(128)),
        sa.Column("width",sa.Integer()),
        sa.Column("height",sa.Integer()),
        sa.Column("duration_ms",sa.BigInteger()),
        sa.Column("metadata_version",sa.Integer()),
        sa.Column("chunk_bytes",sa.Integer()),
        sa.Column("received_count",sa.Integer(),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True)),
        sa.Column("state",sa.String(16),nullable=False),
        sa.Column("selected",sa.Boolean(),nullable=False),
        sa.Column("claim_token",sa.String(36)),
        sa.Column("claimed_at",sa.DateTime(timezone=True)),
        sa.Column("error_code",sa.String(64)),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","account_id","source_id","sha256",name="uq_max_canonical_av_ref_source"),
        sa.UniqueConstraint("user_id","account_id","request_key",name="uq_max_canonical_av_ref_request"))
    op.create_index("ix_max_canonical_av_reference_transfers_user_id","max_canonical_av_reference_transfers",["user_id"])
    op.create_index("ix_max_canonical_av_ref_active","max_canonical_av_reference_transfers",["user_id","account_id","kind"],unique=True,
                    sqlite_where=sa.text("selected = 1 AND state IN ('pending','active','held')"),
                    postgresql_where=sa.text("selected IS TRUE AND state IN ('pending','active','held')"))

    op.create_table("max_canonical_av_ingress",
        sa.Column("source_id",sa.String(36),sa.ForeignKey("max_media_objects.id"),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("kind",sa.String(8),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("size_bytes",sa.Integer(),nullable=False),
        sa.Column("duration_ms",sa.BigInteger(),nullable=False),
        sa.Column("width",sa.Integer()),sa.Column("height",sa.Integer()),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","account_id","kind","sha256",name="uq_max_canonical_av_ingress_digest"))
    op.create_index("ix_max_canonical_av_ingress_user_id","max_canonical_av_ingress",["user_id"])
    op.create_table("max_canonical_av_ingress_drafts",
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True),
        sa.Column("account_id",sa.String(36),nullable=False),sa.Column("kind",sa.String(8),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),sa.Column("active",sa.Boolean(),nullable=False))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_av_reference_transfers")) or op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_av_ingress")):
        raise RuntimeError("Canonical AV storage evidence must be preserved")
    op.drop_table("max_canonical_av_ingress_drafts")
    op.drop_table("max_canonical_av_ingress")
    op.drop_index("ix_max_canonical_av_ref_active",table_name="max_canonical_av_reference_transfers")
    op.drop_index("ix_max_canonical_av_reference_transfers_user_id",table_name="max_canonical_av_reference_transfers")
    op.drop_table("max_canonical_av_reference_transfers")
