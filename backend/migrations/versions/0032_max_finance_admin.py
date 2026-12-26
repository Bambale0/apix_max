"""Separate read-only finance role and date-scoped report indexes."""
from alembic import op
import sqlalchemy as sa
revision='0032_max_finance_admin'
down_revision='0031_max_feed_funding'
branch_labels=None
depends_on=None
INDEXES=(('ix_max_finance_invoice_paid_at','max_payment_invoices','paid_at'),('ix_max_finance_invoice_created_at','max_payment_invoices','created_at'),('ix_max_finance_refund_created_at','max_payment_refund_events','created_at'),('ix_max_finance_generation_completed_at','max_generation_jobs','completed_at'))


def upgrade():
    op.create_table('max_finance_admins',sa.Column('user_id',sa.Integer(),sa.ForeignKey('max_users.id'),primary_key=True))
    for index,table,column in INDEXES:op.create_index(index,table,[column])


def downgrade():
    for index,table,_ in reversed(INDEXES):op.drop_index(index,table_name=table)
    op.drop_table('max_finance_admins')
