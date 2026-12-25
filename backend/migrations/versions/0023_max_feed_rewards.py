"""Original prompt author reward policy, admission snapshots and payout ledger."""
from alembic import op
import sqlalchemy as sa
revision="0023_max_feed_rewards"
down_revision="0022_max_lava_refund_inbox"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_feed_reward_policy",
        sa.Column("id",sa.Integer(),primary_key=True),sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("enabled",sa.Boolean(),nullable=False),sa.Column("reward_minor",sa.BigInteger(),nullable=False),
        sa.CheckConstraint("reward_minor >= 0",name="ck_max_feed_reward_policy_amount"))
    op.create_table("max_feed_reward_policy_changes",
        sa.Column("revision",sa.Integer(),primary_key=True),sa.Column("actor_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("before",sa.JSON(),nullable=False),sa.Column("after",sa.JSON(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False))
    op.create_table("max_feed_reward_intents",
        sa.Column("generation_id",sa.Integer(),sa.ForeignKey("max_generation_jobs.id"),primary_key=True),
        sa.Column("source_id",sa.Integer(),sa.ForeignKey("max_generation_jobs.id"),nullable=False),
        sa.Column("root_id",sa.Integer(),sa.ForeignKey("max_generation_jobs.id"),nullable=False),
        sa.Column("author_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("remixer_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("publication_key",sa.String(36),nullable=False),sa.Column("policy_revision",sa.Integer(),nullable=False),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("status",sa.String(16),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),sa.Column("settled_at",sa.DateTime(timezone=True),nullable=True),
        sa.CheckConstraint("amount_minor > 0 AND remixer_id != author_id",name="ck_max_feed_reward_intent"))
    op.create_index("ix_max_feed_reward_intents_author_id","max_feed_reward_intents",["author_id"])
    op.create_index("ix_max_feed_reward_intents_status","max_feed_reward_intents",["status"])
    op.create_table("max_feed_reward_payouts",
        sa.Column("generation_id",sa.Integer(),sa.ForeignKey("max_feed_reward_intents.generation_id"),primary_key=True),
        sa.Column("amount_minor",sa.BigInteger(),nullable=False),sa.Column("credits_spent_minor",sa.BigInteger(),nullable=False),
        sa.Column("balance_after_minor",sa.BigInteger(),nullable=False),sa.Column("debt_after_minor",sa.BigInteger(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("amount_minor > 0 AND credits_spent_minor > 0 AND balance_after_minor >= 0 AND debt_after_minor >= 0",name="ck_max_feed_reward_payout"))

def downgrade():
    for table in ("max_feed_reward_payouts","max_feed_reward_intents","max_feed_reward_policy_changes","max_feed_reward_policy"):
        op.drop_table(table)
