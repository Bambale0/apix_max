"""Persist immutable direct and root creator attribution for MAX repeats."""
from alembic import op
import sqlalchemy as sa
revision = '0008_max_repeat_attribution'
down_revision = '0007_max_feed'
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.add_column(sa.Column('repeat_source_id',sa.Integer,nullable=True))
        batch.add_column(sa.Column('root_source_id',sa.Integer,nullable=True))
        batch.add_column(sa.Column('root_author_id',sa.Integer,nullable=True))
        batch.create_foreign_key('fk_max_repeat_source','max_generation_jobs',['repeat_source_id'],['id'])
        batch.create_foreign_key('fk_max_root_source','max_generation_jobs',['root_source_id'],['id'])
        batch.create_foreign_key('fk_max_root_author','max_users',['root_author_id'],['id'])
        batch.create_index('ix_max_generation_jobs_repeat_source_id',['repeat_source_id'])
        batch.create_index('ix_max_generation_jobs_root_source_id',['root_source_id'])

def downgrade():
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.drop_index('ix_max_generation_jobs_root_source_id')
        batch.drop_index('ix_max_generation_jobs_repeat_source_id')
        for constraint in ['fk_max_root_author','fk_max_root_source','fk_max_repeat_source']:
            batch.drop_constraint(constraint,type_='foreignkey')
        for column in ['root_author_id','root_source_id','repeat_source_id']:
            batch.drop_column(column)
