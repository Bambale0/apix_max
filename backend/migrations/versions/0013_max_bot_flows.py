"""Durable MAX conversation state and callback delivery metadata."""
from alembic import op
import sqlalchemy as sa
revision='0013_max_bot_flows'
down_revision='0012_max_sponsored_text'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('max_bot_replies',sa.Column('callback_id',sa.String(256),nullable=True))
    op.create_table('max_bot_flow_states',sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True),
        sa.Column('data',sa.JSON,nullable=False),sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False))
    op.create_table('max_bot_dispatch_gates',sa.Column('max_user_id',sa.BigInteger,primary_key=True),
        sa.Column('not_before',sa.DateTime(timezone=True),nullable=False))

def downgrade():
    op.drop_table('max_bot_dispatch_gates')
    op.drop_table('max_bot_flow_states')
    op.drop_column('max_bot_replies','callback_id')
