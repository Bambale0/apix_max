"""Independent MAX foundation schema."""
from alembic import op
import sqlalchemy as sa

revision = "0001_max_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "max_users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("max_user_id", sa.BigInteger, nullable=False, unique=True),
        sa.Column("chat_id", sa.BigInteger),
        sa.Column("first_name", sa.String(128), nullable=False),
        sa.Column("last_name", sa.String(128), nullable=False),
        sa.Column("username", sa.String(128)),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("credits_minor", sa.BigInteger, nullable=False),
        sa.Column("is_blocked", sa.Boolean, nullable=False),
    )
    op.create_table(
        "max_bot_replies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("event_key", sa.String(64), nullable=False, unique=True),
        sa.Column("max_user_id", sa.BigInteger, nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "max_catalog_models",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("contract", sa.JSON, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
    )


def downgrade():
    op.drop_table("max_catalog_models")
    op.drop_table("max_bot_replies")
    op.drop_table("max_users")
