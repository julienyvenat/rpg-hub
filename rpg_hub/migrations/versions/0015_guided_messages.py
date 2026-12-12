"""Messages d'erreur guidés, lots 3 et 4 : remplaçant de l'hôte désigné au salon (ME-15) et signalements des joueurs
(ME-8 à ME-10). Une colonne nullable et une table nouvelle : aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade():
    if 'substitute_id' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('gamelobby')}:
        op.add_column('gamelobby', sa.Column('substitute_id', sa.String(), nullable=True))
    op.create_table('playerreport',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('session_id', sa.String(), nullable=True),
    sa.Column('screen', sa.String(), nullable=False),
    sa.Column('request_id', sa.String(), nullable=True),
    sa.Column('text', sa.String(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_playerreport_at', 'playerreport', ['at'])


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
