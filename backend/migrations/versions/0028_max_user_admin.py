"""Role-isolated versioned MAX account access administration."""
from alembic import op
import sqlalchemy as sa
revision="0028_max_user_admin"
down_revision="0027_max_media_uploads"
branch_labels=None
depends_on=None


def upgrade():
    op.add_column("max_users",sa.Column("access_revision",sa.Integer(),server_default=sa.text("1"),nullable=False))
    # Existing historical creation dates are unknown; never invent them.
    op.add_column("max_users",sa.Column("registered_at",sa.DateTime(timezone=True),nullable=True))
    op.create_table("max_user_admins",sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),primary_key=True))
    op.create_table("max_user_access_events",sa.Column("id",sa.Integer(),primary_key=True),
        sa.Column("user_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("actor_id",sa.Integer(),sa.ForeignKey("max_users.id"),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("before_blocked",sa.Boolean(),nullable=False),
        sa.Column("after_blocked",sa.Boolean(),nullable=False),sa.Column("reason",sa.String(32),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("user_id","revision",name="uq_max_user_access_revision"),
        sa.CheckConstraint("revision > 1 AND before_blocked != after_blocked",name="ck_max_user_access_event"))
    op.create_index("ix_max_user_access_events_user_id","max_user_access_events",["user_id"])
    if op.get_bind().dialect.name=="postgresql":
        op.execute("CREATE FUNCTION max_user_access_locked() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Immutable MAX access audit'; END; $$")
        op.execute("CREATE TRIGGER max_user_access_locked BEFORE UPDATE OR DELETE ON max_user_access_events FOR EACH ROW EXECUTE FUNCTION max_user_access_locked()")
    else:
        op.execute("CREATE TRIGGER max_user_access_update_locked BEFORE UPDATE ON max_user_access_events BEGIN SELECT RAISE(ABORT,'Immutable MAX access audit'); END")
        op.execute("CREATE TRIGGER max_user_access_delete_locked BEFORE DELETE ON max_user_access_events BEGIN SELECT RAISE(ABORT,'Immutable MAX access audit'); END")


def downgrade():
    if op.get_bind().dialect.name=="postgresql":
        op.execute("DROP TRIGGER max_user_access_locked ON max_user_access_events")
        op.execute("DROP FUNCTION max_user_access_locked()")
    else:
        op.execute("DROP TRIGGER max_user_access_update_locked")
        op.execute("DROP TRIGGER max_user_access_delete_locked")
    op.drop_table("max_user_access_events");op.drop_table("max_user_admins")
    op.drop_column("max_users","registered_at");op.drop_column("max_users","access_revision")
