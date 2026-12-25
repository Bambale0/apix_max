"""Independent MAX curated trends and generation provenance."""
from alembic import op
import sqlalchemy as sa
revision='0010_max_curated_trends'
down_revision='0009_max_prompt_library'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('max_trend_managers',sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True))
    op.create_table('max_curated_trends',
        sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('owner_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('model_key',sa.String(128),sa.ForeignKey('max_catalog_models.key'),nullable=False),
        sa.Column('kind',sa.String(16),nullable=False),
        sa.Column('title',sa.String(120),nullable=False),
        sa.Column('description',sa.String(500),nullable=False),
        sa.Column('category',sa.String(80),nullable=False),
        sa.Column('recipe',sa.JSON,nullable=False),
        sa.Column('reference_slots',sa.JSON,nullable=False),
        sa.Column('cover_id',sa.String(36),sa.ForeignKey('max_media_objects.id'),nullable=True),
        sa.Column('status',sa.String(16),nullable=False),
        sa.Column('revision',sa.Integer,nullable=False),
        sa.Column('public_key',sa.String(36),nullable=False,unique=True),
        sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.Column('published_at',sa.DateTime(timezone=True),nullable=True),
        sa.CheckConstraint("status IN ('draft','published','archived')",name='ck_curated_trend_status'))
    op.create_index('ix_max_curated_trends_status','max_curated_trends',['status'])
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.add_column(sa.Column('trend_source_id',sa.Integer,nullable=True))
        batch.create_foreign_key('fk_max_trend_source','max_curated_trends',['trend_source_id'],['id'])
        batch.create_index('ix_max_generation_jobs_trend_source_id',['trend_source_id'])

def downgrade():
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.drop_index('ix_max_generation_jobs_trend_source_id')
        batch.drop_constraint('fk_max_trend_source',type_='foreignkey')
        batch.drop_column('trend_source_id')
    op.drop_table('max_curated_trends')
    op.drop_table('max_trend_managers')
