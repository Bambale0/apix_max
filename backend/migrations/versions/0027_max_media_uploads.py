"""Private resumable bounded media upload sessions and durable byte chunks."""
from alembic import op
import sqlalchemy as sa
revision="0027_max_media_uploads"
down_revision="0026_max_market_upload_binding"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("max_media_upload_gate",sa.Column("id",sa.Integer(),primary_key=True))
    op.create_table("max_media_upload_sessions",
        sa.Column("id",sa.String(36),primary_key=True),sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),sa.Column("filename",sa.String(255),nullable=False),
        sa.Column("content_type",sa.String(128),nullable=False),sa.Column("size_bytes",sa.Integer(),nullable=False),
        sa.Column("manifest_sha256",sa.String(64),nullable=False),sa.Column("status",sa.String(16),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("media_id",sa.String(36),sa.ForeignKey("max_media_objects.id"),nullable=True,unique=True),
        sa.UniqueConstraint("user_id","request_key",name="uq_max_upload_request"),
        sa.CheckConstraint("status IN ('active','complete','expired')",name="ck_max_upload_status"),
        sa.CheckConstraint("size_bytes > 0",name="ck_max_upload_size"))
    op.create_index("ix_max_media_upload_sessions_user_id","max_media_upload_sessions",["user_id"])
    op.create_index("ix_max_media_upload_sessions_status","max_media_upload_sessions",["status"])
    op.create_table("max_media_upload_chunks",sa.Column("session_id",sa.String(36),sa.ForeignKey("max_media_upload_sessions.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("index",sa.Integer(),primary_key=True),sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("data",sa.LargeBinary(),nullable=False))


def downgrade():
    op.drop_table("max_media_upload_chunks")
    op.drop_table("max_media_upload_sessions")
    op.drop_table("max_media_upload_gate")
