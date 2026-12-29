"""Partage d'univers, lot 0 (PU-1, PU-3) : liens de partage à usage unique d'un univers ou d'un de ses scénarios. Le
niveau de partage et les personnes choisies sont gardés par le codex."""
from alembic import op
import sqlalchemy as sa

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('universesharelink',
    sa.Column('token_hash', sa.String(), nullable=False),
    sa.Column('universe_id', sa.String(), nullable=False),
    sa.Column('scenario_id', sa.String(), nullable=True),
    sa.Column('creator_id', sa.String(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['creator_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('token_hash')
    )
    op.create_index(op.f('ix_universesharelink_universe_id'), 'universesharelink', ['universe_id'], unique=False)


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
