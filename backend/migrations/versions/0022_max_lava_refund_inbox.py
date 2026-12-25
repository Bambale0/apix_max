"""Authenticated Lava refund notification inbox."""
from alembic import op
import sqlalchemy as sa
revision="0022_max_lava_refund_inbox"
down_revision="0021_max_refund_accounting"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_lava_refund_notices",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("merchant_ref",sa.String(64),nullable=False),
        sa.Column("event_id",sa.String(36),nullable=False),sa.Column("object_id",sa.String(36),nullable=False),
        sa.Column("external_id",sa.String(36),nullable=False),sa.Column("event_type",sa.String(32),nullable=False),
        sa.Column("refund_type",sa.String(16),nullable=False),sa.Column("amount_minor",sa.BigInteger(),nullable=False),
        sa.Column("email_hash",sa.String(64),nullable=False),sa.Column("offer_id",sa.String(36),nullable=False),
        sa.Column("evidence_digest",sa.String(64),nullable=False),sa.Column("body_digest",sa.String(64),nullable=False),
        sa.Column("invoice_id",sa.String(36),sa.ForeignKey("max_payment_invoices.id"),nullable=True),
        sa.Column("status",sa.String(32),nullable=False),sa.Column("received_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("next_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("merchant_ref","event_id",name="uq_max_lava_refund_event"),
        sa.UniqueConstraint("merchant_ref","object_id",name="uq_max_lava_refund_object"),
        sa.CheckConstraint("amount_minor > 0",name="ck_max_lava_refund_amount"))
    for name in ("merchant_ref","external_id","invoice_id"):
        op.create_index("ix_max_lava_refund_notices_"+name,"max_lava_refund_notices",[name])

def downgrade():
    op.drop_table("max_lava_refund_notices")
