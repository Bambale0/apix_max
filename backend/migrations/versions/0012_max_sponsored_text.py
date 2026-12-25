"""Allow zero-cost quota-bound text service jobs only."""
from alembic import op
from sqlalchemy import text
revision='0012_max_sponsored_text'
down_revision='0011_max_media_duration'
branch_labels=None
depends_on=None

def upgrade():
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.drop_constraint('ck_generation_cost',type_='check')
        batch.create_check_constraint('ck_generation_cost',"cost_minor > 0 OR (cost_minor = 0 AND kind IN ('analysis','assistant'))")

def downgrade():
    if op.get_bind().execute(text('SELECT count(*) FROM max_generation_jobs WHERE cost_minor=0')).scalar():
        raise RuntimeError('Cannot downgrade while sponsored generation history exists')
    with op.batch_alter_table('max_generation_jobs') as batch:
        batch.drop_constraint('ck_generation_cost',type_='check')
        batch.create_check_constraint('ck_generation_cost','cost_minor > 0')
