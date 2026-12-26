"""Referral burst policy and scoped non-punitive review cases."""
from alembic import op
import sqlalchemy as sa
revision="0024_max_referral_risk"
down_revision="0023_max_feed_rewards"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("max_referral_risk_policy",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("enabled",sa.Boolean(),nullable=False),
        sa.Column("window_minutes",sa.Integer(),nullable=False),sa.Column("min_l1",sa.Integer(),nullable=False),
        sa.Column("inactive_bps",sa.Integer(),nullable=False),
        sa.CheckConstraint("window_minutes > 0 AND min_l1 > 0 AND inactive_bps BETWEEN 1 AND 10000",name="ck_max_referral_risk_policy"))
    op.create_table("max_referral_risk_policy_changes",sa.Column("revision",sa.Integer(),primary_key=True),
        sa.Column("actor_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),sa.Column("before",sa.JSON(),nullable=False),
        sa.Column("after",sa.JSON(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False))
    op.create_table("max_referral_risk_cases",sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("referrer_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("status",sa.String(16),nullable=False),sa.Column("version",sa.Integer(),nullable=False),sa.Column("policy_revision",sa.Integer(),nullable=False),
        sa.Column("window_started_at",sa.DateTime(timezone=True),nullable=False),sa.Column("observed_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("total_refs",sa.Integer(),nullable=False),sa.Column("generation_refs",sa.Integer(),nullable=False),
        sa.Column("paid_refs",sa.Integer(),nullable=False),sa.Column("inactive_bps",sa.Integer(),nullable=False),
        sa.Column("released_at",sa.DateTime(timezone=True),nullable=True),
        sa.CheckConstraint("status IN ('open','released') AND version >= 1 AND total_refs > 0 AND generation_refs BETWEEN 0 AND total_refs AND paid_refs BETWEEN 0 AND total_refs",name="ck_max_referral_risk_case"))
    op.create_index("ix_max_referral_risk_cases_referrer_id","max_referral_risk_cases",["referrer_id"])
    op.create_index("uq_max_referral_risk_open","max_referral_risk_cases",["referrer_id"],unique=True,
        postgresql_where=sa.text("status = 'open'"),sqlite_where=sa.text("status = 'open'"))
    op.create_table("max_referral_risk_events",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("case_id",sa.String(36),sa.ForeignKey("max_referral_risk_cases.id"),nullable=False),
        sa.Column("version",sa.Integer(),nullable=False),sa.Column("actor_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=True),
        sa.Column("action",sa.String(16),nullable=False),sa.Column("reason",sa.String(32),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("case_id","version",name="uq_max_referral_risk_event_version"))
    op.create_index("ix_max_referral_risk_events_case_id","max_referral_risk_events",["case_id"])
    op.create_table("max_referral_risk_reviewers",sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True))

def downgrade():
    for table in ("max_referral_risk_reviewers","max_referral_risk_events","max_referral_risk_cases","max_referral_risk_policy_changes","max_referral_risk_policy"):
        op.drop_table(table)
