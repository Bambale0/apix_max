"""Durable route binding for central canonical protected repeats."""
from alembic import op
import sqlalchemy as sa

revision="0037_max_canonical_repeat"
down_revision="0036_max_canonical_payment"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_canonical_generation_intents",sa.Column("source_id",sa.Integer(),nullable=True))
    op.add_column("max_canonical_generation_intents",sa.Column("source_revision",sa.BigInteger(),nullable=True))

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM max_canonical_generation_intents WHERE source_id IS NOT NULL OR source_revision IS NOT NULL")):
        raise RuntimeError("Canonical repeat receipts must be preserved")
    op.drop_column("max_canonical_generation_intents","source_revision")
    op.drop_column("max_canonical_generation_intents","source_id")
