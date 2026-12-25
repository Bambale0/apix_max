"""Snapshot separate T-Bank terminal and reviewed fiscal profile on accepted invoice."""
from alembic import op
import sqlalchemy as sa
revision="0018_tbank_invoice_context"
down_revision="0017_max_payment_admin"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_payment_invoices",sa.Column("provider_context",sa.JSON(),nullable=True))

def downgrade():
    op.drop_column("max_payment_invoices","provider_context")
