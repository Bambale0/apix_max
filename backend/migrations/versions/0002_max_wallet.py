"""Append-only integer-credit ledger and idempotent reservations."""
from alembic import op
import sqlalchemy as sa
revision = '0002_max_wallet'
down_revision = '0001_max_foundation'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('max_wallet_entries',
        sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('kind',sa.String(24),nullable=False),
        sa.Column('operation_key',sa.String(128),nullable=False),
        sa.Column('amount_minor',sa.BigInteger,nullable=False),
        sa.Column('balance_after',sa.BigInteger,nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('user_id','kind','operation_key',name='uq_wallet_entry_operation'),
        sa.CheckConstraint('amount_minor != 0',name='ck_wallet_entry_nonzero'),
        sa.CheckConstraint('balance_after >= 0',name='ck_wallet_entry_balance'))
    op.create_index('ix_max_wallet_entries_user_id','max_wallet_entries',['user_id'])
    op.create_table('max_wallet_reservations',
        sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('operation_key',sa.String(128),nullable=False),
        sa.Column('amount_minor',sa.BigInteger,nullable=False),
        sa.Column('status',sa.String(16),nullable=False),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('user_id','operation_key',name='uq_wallet_reservation_operation'),
        sa.CheckConstraint('amount_minor > 0',name='ck_wallet_reservation_amount'),
        sa.CheckConstraint("status IN ('held','captured','refunded')",name='ck_wallet_reservation_status'))
    op.create_index('ix_max_wallet_reservations_user_id','max_wallet_reservations',['user_id'])

def downgrade():
    op.drop_index('ix_max_wallet_reservations_user_id',table_name='max_wallet_reservations')
    op.drop_table('max_wallet_reservations')
    op.drop_index('ix_max_wallet_entries_user_id',table_name='max_wallet_entries')
    op.drop_table('max_wallet_entries')
