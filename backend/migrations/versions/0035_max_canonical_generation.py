"""Separate canonical transport intents; no legacy balance or job changes."""
from alembic import op
import sqlalchemy as sa
revision="0035_max_canonical_generation"
down_revision="0034_max_channel_share"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_canonical_generation_intents",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("quote_id",sa.String(36),nullable=False),
        sa.Column("request_key",sa.String(128),nullable=False),
        sa.Column("credits",sa.String(64),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("state",sa.String(24),nullable=False),
        sa.Column("job_id",sa.String(36),nullable=True),
        sa.Column("recovery_required",sa.Boolean(),nullable=False),
        sa.Column("error_code",sa.String(64),nullable=True),
        sa.Column("delivery",sa.String(24),nullable=False),
        sa.Column("delivery_mid",sa.String(256),nullable=True),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","request_key",name="uq_max_canonical_request"),
        sa.UniqueConstraint("user_id","quote_id",name="uq_max_canonical_quote"))
    op.create_index("ix_max_canonical_generation_intents_user_id","max_canonical_generation_intents",["user_id"])
    active=sa.text("state IN ('quoted','admitting','unknown','processing')")
    op.create_index("ix_max_canonical_one_active","max_canonical_generation_intents",["user_id"],unique=True,sqlite_where=active,postgresql_where=active)
    op.create_table("max_canonical_photo_drafts",sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True),
        sa.Column("awaiting_prompt",sa.Boolean(),nullable=False),sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False))

def downgrade():
    op.drop_table("max_canonical_photo_drafts")
    op.drop_index("ix_max_canonical_one_active",table_name="max_canonical_generation_intents")
    op.drop_index("ix_max_canonical_generation_intents_user_id",table_name="max_canonical_generation_intents")
    op.drop_table("max_canonical_generation_intents")
