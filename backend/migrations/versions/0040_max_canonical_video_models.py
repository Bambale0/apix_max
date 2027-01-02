"""Persist exact selected canonical video model and bounded draft limits."""
from alembic import op
import sqlalchemy as sa
revision="0040_max_canonical_video_models"
down_revision="0039_max_canonical_video"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("max_canonical_video_drafts",sa.Column("model_key",sa.String(64),server_default="happywan",nullable=False))
    op.add_column("max_canonical_video_drafts",sa.Column("max_prompt_chars",sa.Integer(),server_default="20000",nullable=False))
    op.add_column("max_canonical_video_drafts",sa.Column("max_prompt_bytes",sa.Integer(),server_default="60000",nullable=False))

def downgrade():
    conn=op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM max_canonical_generation_intents WHERE model_key='bytedance/seedance-2-5'")) or conn.scalar(sa.text("SELECT COUNT(*) FROM max_canonical_video_drafts WHERE model_key <> 'happywan'")):
        raise RuntimeError("Canonical video model evidence must be preserved")
    with op.batch_alter_table("max_canonical_video_drafts") as batch:
        batch.drop_column("max_prompt_bytes");batch.drop_column("max_prompt_chars");batch.drop_column("model_key")
