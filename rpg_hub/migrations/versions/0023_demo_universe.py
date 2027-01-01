"""Démo préparée à l'avance (YVE-549) : univers de démo dont toutes les entités sont créées dans le codex.
Table nouvelle uniquement : aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('demouniverse',
    sa.Column('slug', sa.String(), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('slug')
    )


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
