"""Lot 3 : salon de partie (« Lancer une partie ») et sièges des joueurs (« Rejoindre »).

Publié d'abord sous le numéro 0003, en parallèle de 0003_service_all_campaigns (NAS). Renuméroté 0004 à la
réconciliation : une base déjà marquée 0003 par le lot 3 a les tables du salon mais pas `all_campaigns`, une base
de production marquée 0003 a l'inverse. Cette révision complète donc ce qui manque, sans rien recréer."""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if 'all_campaigns' not in {column['name'] for column in inspector.get_columns('serviceclient')}:
        op.add_column('serviceclient', sa.Column('all_campaigns', sa.Boolean(), nullable=False, server_default=sa.false()))
    tables = set(inspector.get_table_names())
    if 'gamelobby' not in tables:
        _create_lobby()
    if 'lobbyseat' not in tables:
        _create_seats()


def _create_lobby():
    op.create_table('gamelobby',
    sa.Column('session_id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('host_id', sa.String(), nullable=False),
    sa.Column('scenario_ref', sa.String(), nullable=True),
    sa.Column('scenario_name', sa.String(), nullable=True),
    sa.Column('expected_players', sa.Integer(), nullable=False),
    sa.Column('join_token', sa.String(), nullable=False),
    sa.Column('lang', sa.String(), nullable=False),
    sa.Column('table', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['host_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.PrimaryKeyConstraint('session_id')
    )
    op.create_index(op.f('ix_gamelobby_campaign_id'), 'gamelobby', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_gamelobby_join_token'), 'gamelobby', ['join_token'], unique=True)


def _create_seats():
    op.create_table('lobbyseat',
    sa.Column('session_id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('private_audio', sa.Boolean(), nullable=False),
    sa.Column('joined_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('session_id', 'user_id')
    )


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
