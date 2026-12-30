"""Private channel membership registry and durable explicit share intents."""
from alembic import op
import sqlalchemy as sa

revision='0034_max_channel_share'
down_revision='0033_max_tbank_callback'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('max_channel_registry',
        sa.Column('chat_id',sa.BigInteger(),primary_key=True,autoincrement=False),
        sa.Column('event_stamp',sa.BigInteger(),nullable=False),
        sa.Column('active',sa.Boolean(),nullable=False))
    op.create_table('max_channel_share_intents',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('event_key',sa.String(64),nullable=False,unique=True),
        sa.Column('source_job_id',sa.Integer(),nullable=False),
        sa.Column('source_key',sa.String(36),nullable=False),
        sa.Column('state',sa.String(24),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('choices',sa.JSON(),nullable=False),
        sa.Column('target_chat_id',sa.BigInteger(),nullable=True),
        sa.Column('target_stamp',sa.BigInteger(),nullable=True),
        sa.Column('target_title',sa.String(128),nullable=True),
        sa.Column('payload',sa.JSON(),nullable=True),
        sa.Column('confirm_nonce',sa.String(32),nullable=True),
        sa.Column('post_mid',sa.String(256),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('expires_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("state IN ('discover_queued','discovering','choose','preview_queued','previewing','ready','queued','sending','sent','rejected','unknown','cancelled','expired')",name='ck_max_channel_share_state'))
    op.create_index('ix_max_channel_share_state_created','max_channel_share_intents',['state','created_at'])
    op.create_index('ix_max_channel_share_actor_source','max_channel_share_intents',['actor_id','source_job_id'])


def downgrade():
    op.drop_index('ix_max_channel_share_actor_source',table_name='max_channel_share_intents')
    op.drop_index('ix_max_channel_share_state_created',table_name='max_channel_share_intents')
    op.drop_table('max_channel_share_intents')
    op.drop_table('max_channel_registry')
