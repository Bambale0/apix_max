"""Persist exact canonical photo model and variant; never alter local money."""
from alembic import op
import sqlalchemy as sa
revision="0038_max_canonical_photo_models"
down_revision="0036_max_canonical_payment"
branch_labels=None
depends_on=None

def upgrade():
    for table in ("max_canonical_generation_intents","max_canonical_photo_drafts"):
        op.add_column(table,sa.Column("model_key",sa.String(64),server_default="nano-banana-2",nullable=False))
        op.add_column(table,sa.Column("variant_id",sa.String(64),nullable=True))
    op.add_column("max_canonical_generation_intents",sa.Column("contract_revision",sa.String(128),nullable=True))
    op.add_column("max_canonical_photo_drafts",sa.Column("catalog_revision",sa.String(64),nullable=True))

def downgrade():
    conn=op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM max_canonical_generation_intents WHERE model_key <> 'nano-banana-2' OR variant_id IS NOT NULL")):
        raise RuntimeError("Canonical photo receipts must be preserved")
    for table,field in (("max_canonical_generation_intents","contract_revision"),("max_canonical_photo_drafts","catalog_revision")):
        with op.batch_alter_table(table) as batch:
            batch.drop_column(field)
            batch.drop_column("variant_id")
            batch.drop_column("model_key")
