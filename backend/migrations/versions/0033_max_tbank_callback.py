"""Minimal durable T-Bank callback deduplication, no financial mutations."""
from alembic import op
import sqlalchemy as sa

revision = '0033_max_tbank_callback'
down_revision = '0032_max_finance_admin'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('max_tbank_callback_notices',
        sa.Column('invoice_id', sa.String(36), sa.ForeignKey('max_payment_invoices.id'), primary_key=True),
        sa.Column('status', sa.String(32), primary_key=True),
        sa.Column('evidence_digest', sa.String(64), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table('max_tbank_callback_notices')
