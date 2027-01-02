"""Canonical video actual-credit receipt and bounded draft only."""
from alembic import op
import sqlalchemy as sa
revision="0039_max_canonical_video"
down_revision="0038_max_canonical_photo_models"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_canonical_generation_intents",sa.Column("actual_credits",sa.String(64),nullable=True))
    op.create_table("max_canonical_video_drafts",
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True),
        sa.Column("draft_id",sa.String(36),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("variant_id",sa.String(64),nullable=False),
        sa.Column("catalog_revision",sa.String(64),nullable=False),
        sa.Column("prompt",sa.Text(),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("last_stamp",sa.BigInteger(),nullable=False),
        sa.Column("overflow",sa.Boolean(),nullable=False),
        sa.Column("state",sa.String(16),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False))

def downgrade():
    conn=op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM max_canonical_generation_intents WHERE model_key='happywan' OR actual_credits IS NOT NULL")):
        raise RuntimeError("Canonical video receipts must be preserved")
    op.drop_table("max_canonical_video_drafts")
    with op.batch_alter_table("max_canonical_generation_intents") as batch:
        batch.drop_column("actual_credits")
