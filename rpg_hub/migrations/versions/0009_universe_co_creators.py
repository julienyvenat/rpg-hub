"""Créer un univers par chat (lot 1) : co-créateurs invités des univers du codex et leurs invitations ; consentement des
connexions Claude au profil « créateur d'univers » (faux pour les connexions existantes : elles doivent être refaites)."""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('universecocreator',
    sa.Column('universe_id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('invited_by', sa.String(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['invited_by'], ['user.id'], ),
    sa.PrimaryKeyConstraint('universe_id', 'user_id')
    )
    op.create_index(op.f('ix_universecocreator_user_id'), 'universecocreator', ['user_id'], unique=False)
    op.create_table('universeinvitation',
    sa.Column('token_hash', sa.String(), nullable=False),
    sa.Column('universe_id', sa.String(), nullable=False),
    sa.Column('creator_id', sa.String(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['creator_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('token_hash')
    )
    op.create_index(op.f('ix_universeinvitation_universe_id'), 'universeinvitation', ['universe_id'], unique=False)
    if 'creator' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('claudegrant')}:
        op.add_column('claudegrant', sa.Column('creator', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
