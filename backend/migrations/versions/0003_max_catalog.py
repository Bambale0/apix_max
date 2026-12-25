"""Independent catalog cards, payment plan templates and price-change audit."""
from alembic import op
import sqlalchemy as sa
revision='0003_max_catalog'
down_revision='0002_max_wallet'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('max_catalog_models',sa.Column('revision',sa.Integer,nullable=False,server_default='1'))
    op.create_table('max_catalog_cards',sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('kind',sa.String(16),nullable=False),sa.Column('display_name',sa.String(256),nullable=False),
        sa.Column('position',sa.Integer,nullable=False),sa.UniqueConstraint('kind','display_name',name='uq_catalog_card'))
    op.create_table('max_credit_plans',sa.Column('key',sa.String(64),primary_key=True),
        sa.Column('label',sa.String(64),nullable=False),sa.Column('credits_minor',sa.BigInteger,nullable=False),
        sa.Column('price_rub_minor',sa.BigInteger,nullable=False),sa.Column('enabled',sa.Boolean,nullable=False),
        sa.Column('position',sa.Integer,nullable=False))
    op.create_table('max_catalog_admins',sa.Column('user_id',sa.Integer,sa.ForeignKey('max_users.id'),primary_key=True))
    op.create_table('max_catalog_changes',sa.Column('id',sa.Integer,primary_key=True),
        sa.Column('model_key',sa.String(128),sa.ForeignKey('max_catalog_models.key'),nullable=False),
        sa.Column('admin_user_id',sa.Integer,sa.ForeignKey('max_users.id'),nullable=False),
        sa.Column('revision',sa.Integer,nullable=False),sa.Column('before',sa.JSON,nullable=False),
        sa.Column('after',sa.JSON,nullable=False),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))

def downgrade():
    op.drop_table('max_catalog_changes');op.drop_table('max_catalog_admins')
    op.drop_table('max_credit_plans');op.drop_table('max_catalog_cards');op.drop_column('max_catalog_models','revision')
