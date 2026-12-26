"""Immutable manual credit preview and applied receipt, independent role."""
from alembic import op
import sqlalchemy as sa
revision="0030_max_manual_credit"
down_revision="0029_max_operations_admin"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("max_manual_credit_admins",sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True))
    op.create_table("max_manual_credit_intents",sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("actor_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("target_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),sa.Column("request_key",sa.String(36),nullable=False),
        sa.Column("delta_minor",sa.BigInteger(),nullable=False),sa.Column("reason",sa.String(32),nullable=False),
        sa.Column("before_balance",sa.BigInteger(),nullable=False),sa.Column("before_debt",sa.BigInteger(),nullable=False),
        sa.Column("wallet_seq",sa.Integer(),nullable=False),sa.Column("debt_seq",sa.Integer(),nullable=False),
        sa.Column("access_revision",sa.Integer(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("actor_id","request_key",name="uq_max_manual_credit_request"),
        sa.CheckConstraint("delta_minor != 0 AND before_balance >= 0 AND before_debt >= 0",name="ck_max_manual_credit_intent"))
    op.create_index("ix_max_manual_credit_intents_actor_id","max_manual_credit_intents",["actor_id"])
    op.create_table("max_manual_credit_applied",sa.Column("intent_id",sa.String(36),sa.ForeignKey("max_manual_credit_intents.id"),primary_key=True),
        sa.Column("wallet_entry_id",sa.Integer(),sa.ForeignKey("max_wallet_entries.id"),nullable=False,unique=True),
        sa.Column("after_balance",sa.BigInteger(),nullable=False),sa.Column("after_debt",sa.BigInteger(),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("after_balance >= 0 AND after_debt >= 0",name="ck_max_manual_credit_applied"))
    if op.get_bind().dialect.name=="postgresql":
        op.execute("CREATE FUNCTION max_manual_credit_locked() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Immutable MAX credit audit'; END; $$")
        for table in ("max_manual_credit_intents","max_manual_credit_applied"):
            op.execute(f"CREATE TRIGGER {table}_locked BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION max_manual_credit_locked()")
    else:
        for table in ("max_manual_credit_intents","max_manual_credit_applied"):
            for action in ("UPDATE","DELETE"):
                op.execute(f"CREATE TRIGGER {table}_{action.lower()}_locked BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable MAX credit audit'); END")


def downgrade():
    for table in ("max_manual_credit_intents","max_manual_credit_applied"):
        if op.get_bind().dialect.name=="postgresql":op.execute(f"DROP TRIGGER {table}_locked ON {table}")
        else:
            for action in ("update","delete"):op.execute(f"DROP TRIGGER {table}_{action}_locked")
    if op.get_bind().dialect.name=="postgresql":op.execute("DROP FUNCTION max_manual_credit_locked()")
    op.drop_table("max_manual_credit_applied")
    op.drop_table("max_manual_credit_intents")
    op.drop_table("max_manual_credit_admins")
