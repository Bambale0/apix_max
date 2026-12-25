"""Moderated, isolated MAX prompt library."""
from alembic import op
import sqlalchemy as sa
revision = '0009_max_prompt_library'
down_revision = '0008_max_repeat_attribution'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('max_prompt_moderators',sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True))
    op.create_table('max_library_prompts',
        sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('model_key',sa.String(128),sa.ForeignKey('max_catalog_models.key'),nullable=False),
        sa.Column('source_job_id',sa.Integer,sa.ForeignKey('max_generation_jobs.id'),nullable=True),
        sa.Column('fingerprint',sa.String(64),nullable=False),
        sa.Column('title',sa.String(120),nullable=False),
        sa.Column('description',sa.String(500),nullable=False),
        sa.Column('prompt_text',sa.String(20000),nullable=False),
        sa.Column('category',sa.String(16),nullable=False),
        sa.Column('cover_media_id',sa.String(36),sa.ForeignKey('max_media_objects.id'),nullable=True),
        sa.Column('public_key',sa.String(36),unique=True,nullable=False),
        sa.Column('status',sa.String(16),nullable=False),
        sa.Column('reject_reason',sa.String(500),nullable=True),
        sa.Column('moderator_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('updated_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('user_id','fingerprint',name='uq_library_owner_fingerprint'),
        sa.UniqueConstraint('source_job_id',name='uq_library_source_job'),
        sa.CheckConstraint("status IN ('pending','approved','rejected','deactivated')",name='ck_library_status'))
    op.create_index('ix_max_library_prompts_user_id','max_library_prompts',['user_id'])
    op.create_index('ix_max_library_prompts_status','max_library_prompts',['status'])
    op.create_table('max_library_tags',
        sa.Column('prompt_id',sa.Integer,sa.ForeignKey('max_library_prompts.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('tag',sa.String(40),primary_key=True))
    op.create_index('ix_max_library_tags_tag','max_library_tags',['tag'])
    op.create_table('max_library_reactions',
        sa.Column('prompt_id',sa.Integer,sa.ForeignKey('max_library_prompts.id',ondelete='CASCADE'),primary_key=True),
        sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True),
        sa.Column('kind',sa.String(8),primary_key=True),
        sa.CheckConstraint("kind IN ('like','use')",name='ck_library_reaction_kind'))

def downgrade():
    op.drop_table('max_library_reactions')
    op.drop_table('max_library_tags')
    op.drop_table('max_library_prompts')
    op.drop_table('max_prompt_moderators')
