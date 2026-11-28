"""Refonte de la table v1.2 (H-7) : réglages de la partie choisis au lancement (délai de retour au scénario,
aide du joueur). NULL pour les salons existants : la table garde alors ses valeurs par défaut."""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    if 'settings' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('gamelobby')}:
        op.add_column('gamelobby', sa.Column('settings', sa.JSON(), nullable=True))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
