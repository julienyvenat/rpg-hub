"""Parcours jusqu'à la première séance, lot 3 : progression de l'assistant « Préparer ta première partie ».
Table nouvelle uniquement : aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('hostonboarding',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('step', sa.String(), nullable=False),
    sa.Column('universe_source', sa.String(), nullable=True),
    sa.Column('universe_ref', sa.String(), nullable=True),
    sa.Column('edition_id', sa.String(), nullable=True),
    sa.Column('scenario', sa.JSON(), nullable=True),
    sa.Column('gm_type', sa.String(), nullable=True),
    sa.Column('ai', sa.JSON(), nullable=True),
    sa.Column('expected_players', sa.Integer(), nullable=False),
    sa.Column('session_id', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.PrimaryKeyConstraint('user_id')
    )


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
