"""Immutable forward-only feed funding evidence; no historical backfill."""
from alembic import op
import sqlalchemy as sa
revision='0031_max_feed_funding'
down_revision='0030_max_manual_credit'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('max_feed_funding_claims',
        sa.Column('generation_id',sa.Integer(),sa.ForeignKey('max_generation_jobs.id'),primary_key=True),
        sa.Column('source_id',sa.Integer(),sa.ForeignKey('max_generation_jobs.id'),nullable=False),
        sa.Column('root_id',sa.Integer(),sa.ForeignKey('max_generation_jobs.id'),nullable=False),
        sa.Column('author_id',sa.Integer(),sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('remixer_id',sa.Integer(),sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('debit_id',sa.Integer(),sa.ForeignKey('max_wallet_entries.id'),nullable=False,unique=True),
        sa.Column('cost_minor',sa.BigInteger(),nullable=False),sa.Column('ledger_digest',sa.String(64),nullable=False),
        sa.Column('evidence_version',sa.Integer(),nullable=False),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint('cost_minor > 0 AND remixer_id != author_id AND evidence_version = 1',name='ck_max_feed_funding_claim'))
    if op.get_bind().dialect.name=='postgresql':
        op.execute("CREATE TRIGGER max_feed_funding_claims_locked BEFORE UPDATE OR DELETE ON max_feed_funding_claims FOR EACH ROW EXECUTE FUNCTION max_manual_credit_locked()")
    else:
        for action in ('UPDATE','DELETE'):
            op.execute(f"CREATE TRIGGER max_feed_funding_claims_{action.lower()}_locked BEFORE {action} ON max_feed_funding_claims BEGIN SELECT RAISE(ABORT,'Immutable MAX credit audit'); END")


def downgrade():
    if op.get_bind().dialect.name=='postgresql':op.execute('DROP TRIGGER max_feed_funding_claims_locked ON max_feed_funding_claims')
    else:
        for action in ('update','delete'):op.execute(f'DROP TRIGGER max_feed_funding_claims_{action}_locked')
    op.drop_table('max_feed_funding_claims')
