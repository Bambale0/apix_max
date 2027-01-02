"""Minimal durable T-Bank callback deduplication, no financial mutations."""
from alembic import op
import sqlalchemy as sa

revision = '0033_max_tbank_callback'
down_revision = '0032_max_finance_admin'
branch_labels = None
depends_on = None


def _existing_sqlite_table_matches(inspector):
    name='max_tbank_callback_notices'
    columns={column['name']:column for column in inspector.get_columns(name)}
    expected={'invoice_id':36,'status':32,'evidence_digest':64}
    if set(columns)!=set(expected)|{'received_at'}:return False
    if any(column['nullable'] or column.get('default') is not None for column in columns.values()):return False
    if any(not isinstance(columns[key]['type'],sa.String) or columns[key]['type'].length!=length for key,length in expected.items()):return False
    if not isinstance(columns['received_at']['type'],sa.DateTime):return False
    if inspector.get_pk_constraint(name)['constrained_columns']!=['invoice_id','status']:return False
    fks=inspector.get_foreign_keys(name)
    if len(fks)!=1 or fks[0]['constrained_columns']!=['invoice_id'] or fks[0]['referred_table']!='max_payment_invoices' or fks[0]['referred_columns']!=['id'] or fks[0].get('options'):return False
    return not (inspector.get_unique_constraints(name) or inspector.get_check_constraints(name) or inspector.get_indexes(name))


def upgrade():
    # The reviewed standalone MAX test runtime already created this exact table
    # via metadata before its Alembic revision was applied. Preserve its evidence;
    # only adopt the exact SQLite schema, never stamp or repair unknown drift.
    bind=op.get_bind()
    if not op.get_context().as_sql and bind.dialect.name=='sqlite':
        inspector=sa.inspect(bind)
        if inspector.has_table('max_tbank_callback_notices'):
            if not _existing_sqlite_table_matches(inspector):raise RuntimeError('Existing T-Bank callback table does not match migration 0033')
            return
    op.create_table('max_tbank_callback_notices',
        sa.Column('invoice_id', sa.String(36), sa.ForeignKey('max_payment_invoices.id'), primary_key=True),
        sa.Column('status', sa.String(32), primary_key=True),
        sa.Column('evidence_digest', sa.String(64), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table('max_tbank_callback_notices')
