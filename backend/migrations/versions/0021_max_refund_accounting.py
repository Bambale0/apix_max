"""Private cumulative refund and credit debt accounting."""
from alembic import op
import sqlalchemy as sa
revision="0021_max_refund_accounting"
down_revision="0020_max_referral_cashout"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_users",sa.Column("credit_debt_minor",sa.BigInteger(),nullable=False,server_default=sa.text("0")))
    for name in ("refunded_minor","refunded_credits_minor"):
        op.add_column("max_payment_invoices",sa.Column(name,sa.BigInteger(),nullable=False,server_default=sa.text("0")))
    op.add_column("max_payment_invoices",sa.Column("refund_next_at",sa.DateTime(timezone=True),nullable=True))
    op.add_column("max_payment_invoices",sa.Column("refund_review",sa.String(32),nullable=True))
    op.create_table("max_wallet_debt_entries",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("kind",sa.String(24),nullable=False),sa.Column("operation_key",sa.String(128),nullable=False),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("debt_after",sa.BigInteger(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","kind","operation_key",name="uq_max_wallet_debt_op"),
        sa.CheckConstraint("amount_minor != 0 AND debt_after >= 0",name="ck_max_wallet_debt_amount"))
    op.create_index("ix_max_wallet_debt_entries_user_id","max_wallet_debt_entries",["user_id"])
    op.create_table("max_payment_refund_events",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("invoice_id",sa.String(36),sa.ForeignKey("max_payment_invoices.id"),nullable=False),
        sa.Column("cumulative_minor",sa.BigInteger(),nullable=False),sa.Column("refund_minor",sa.BigInteger(),nullable=False),
        sa.Column("credits_minor",sa.BigInteger(),nullable=False),sa.Column("proof_kind",sa.String(32),nullable=False),
        sa.Column("proof_digest",sa.String(64),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("invoice_id","cumulative_minor",name="uq_max_refund_cumulative"),
        sa.CheckConstraint("refund_minor > 0 AND cumulative_minor >= refund_minor AND credits_minor >= 0",name="ck_max_refund_amount"))
    op.create_index("ix_max_payment_refund_events_invoice_id","max_payment_refund_events",["invoice_id"])
    op.create_table("max_referral_refund_events",
        sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("refund_event_id",sa.Integer(),sa.ForeignKey("max_payment_refund_events.id"),nullable=False),
        sa.Column("accrual_id",sa.Integer(),sa.ForeignKey("max_referral_commissions.id"),nullable=False),
        sa.Column("recipient_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("balance_after_minor",sa.BigInteger(),nullable=False),
        sa.Column("debt_after_minor",sa.BigInteger(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("refund_event_id","accrual_id",name="uq_max_referral_refund_accrual"),
        sa.CheckConstraint("amount_minor > 0 AND balance_after_minor >= 0 AND debt_after_minor >= 0",name="ck_max_referral_refund_amount"))
    op.create_index("ix_max_referral_refund_events_accrual_id","max_referral_refund_events",["accrual_id"])
    op.create_index("ix_max_referral_refund_events_recipient_id","max_referral_refund_events",["recipient_id"])

def downgrade():
    op.drop_table("max_referral_refund_events")
    op.drop_table("max_payment_refund_events")
    op.drop_table("max_wallet_debt_entries")
    for name in ("refund_review","refund_next_at","refunded_credits_minor","refunded_minor"):
        op.drop_column("max_payment_invoices",name)
    op.drop_column("max_users","credit_debt_minor")
