"""Mémoire de campagne, lot 4 : point de départ de la version d'univers de chaque campagne (MC-13).

NULL pour les campagnes existantes : elles reçoivent une version copiée de la base à leur prochaine préparation."""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    if 'universe_version' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('campaign')}:
        op.add_column('campaign', sa.Column('universe_version', sa.String(), nullable=True))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
