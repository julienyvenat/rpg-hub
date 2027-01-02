"""Ordre de « Vos campagnes » (YVE-572) : date de création de la campagne (colonne nullable, additive). Les campagnes
existantes reprennent la date de leur première partie, à défaut la date de la migration."""
from alembic import op
import sqlalchemy as sa

revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade():
    if 'created_at' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('campaign')}:
        op.add_column('campaign', sa.Column('created_at', sa.DateTime(timezone=True), nullable=True))
        op.create_index('ix_campaign_created_at', 'campaign', ['created_at'])
    op.execute("UPDATE campaign SET created_at = COALESCE((SELECT MIN(scheduled_at) FROM gamesession "
               "WHERE gamesession.campaign_id = campaign.id), CURRENT_TIMESTAMP) WHERE created_at IS NULL")


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
