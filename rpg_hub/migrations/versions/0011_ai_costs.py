"""Fournisseurs d'IA en production (lot 2) : plafonds personnels des membres, consommation de leurs clés par partie et par
séance, alertes à 80 %. Tables nouvelles uniquement : aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('providerlimit',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('session_usd', sa.Float(), nullable=False),
    sa.Column('month_usd', sa.Float(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('user_id')
    )
    op.create_table('provideruse',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('session_id', sa.String(), nullable=False),
    sa.Column('kind', sa.String(), nullable=False),
    sa.Column('model', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('estimate_usd', sa.Float(), nullable=False),
    sa.Column('amount_usd', sa.Float(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=False),
    sa.Column('output_tokens', sa.Integer(), nullable=False),
    sa.Column('cache_read_tokens', sa.Integer(), nullable=False),
    sa.Column('cache_write_tokens', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_provideruse_user_id'), 'provideruse', ['user_id'], unique=False)
    op.create_index(op.f('ix_provideruse_campaign_id'), 'provideruse', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_provideruse_session_id'), 'provideruse', ['session_id'], unique=False)
    op.create_index(op.f('ix_provideruse_created_at'), 'provideruse', ['created_at'], unique=False)
    op.create_table('provideralert',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('scope', sa.String(), nullable=False),
    sa.Column('period', sa.String(), nullable=False),
    sa.Column('threshold', sa.Integer(), nullable=False),
    sa.Column('spent_usd', sa.Float(), nullable=False),
    sa.Column('cap_usd', sa.Float(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'scope', 'period', 'threshold')
    )
    op.create_index(op.f('ix_provideralert_user_id'), 'provideralert', ['user_id'], unique=False)


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
