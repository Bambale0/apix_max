"""Separate canonical payment transport intents; no legacy financial changes."""
from alembic import op
import sqlalchemy as sa
revision="0036_max_canonical_payment"
down_revision="0035_max_canonical_generation"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_canonical_payment_intents",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("account_id",sa.String(36),nullable=False),
        sa.Column("request_key",sa.String(128),nullable=False),
        sa.Column("plan_key",sa.String(64),nullable=False),
        sa.Column("price_rub_minor",sa.BigInteger(),nullable=False),
        sa.Column("credits",sa.String(64),nullable=False),
        sa.Column("quote_token",sa.String(1024),nullable=True),
        sa.Column("expires_at_unix",sa.BigInteger(),nullable=False),
        sa.Column("state",sa.String(24),nullable=False),
        sa.Column("invoice_id",sa.String(36),nullable=True),
        sa.Column("refunded_rub_minor",sa.BigInteger(),nullable=False),
        sa.Column("error_code",sa.String(64),nullable=True),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","request_key",name="uq_max_canonical_payment_request"))
    op.create_index("ix_max_canonical_payment_intents_user_id","max_canonical_payment_intents",["user_id"])
    active=sa.text("state IN ('quoted','admitting','pending','creating','unknown','awaiting','review')")
    op.create_index("ix_max_canonical_payment_active","max_canonical_payment_intents",["user_id"],unique=True,sqlite_where=active,postgresql_where=active)

def downgrade():
    # Never discard potentially accepted transport evidence.
    bind=op.get_bind()
    if bind.execute(sa.text("SELECT COUNT(*) FROM max_canonical_payment_intents WHERE state NOT IN ('quoted','expired','cancelled')")).scalar_one():
        raise RuntimeError("Canonical payment transport evidence requires explicit preservation")
    op.drop_index("ix_max_canonical_payment_active",table_name="max_canonical_payment_intents")
    op.drop_index("ix_max_canonical_payment_intents_user_id",table_name="max_canonical_payment_intents")
    op.drop_table("max_canonical_payment_intents")
