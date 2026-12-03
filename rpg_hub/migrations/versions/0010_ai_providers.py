"""Fournisseurs d'IA en production (lots 0 et 1) : clés chiffrées et abonnements prêtés des membres, accords des membres
désignés, configuration du MJ IA de chaque partie. Tables nouvelles uniquement : aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('providercredential',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('kind', sa.String(), nullable=False),
    sa.Column('ciphertext', sa.String(), nullable=True),
    sa.Column('last4', sa.String(), nullable=True),
    sa.Column('media', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('test_result', sa.String(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('user_id', 'kind')
    )
    op.create_table('providerconsent',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('session_id', sa.String(), nullable=False),
    sa.Column('scope', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('requested_by', sa.String(), nullable=False),
    sa.Column('requested_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.ForeignKeyConstraint(['requested_by'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_providerconsent_user_id'), 'providerconsent', ['user_id'], unique=False)
    op.create_index(op.f('ix_providerconsent_campaign_id'), 'providerconsent', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_providerconsent_session_id'), 'providerconsent', ['session_id'], unique=False)
    op.create_table('gameaiconfig',
    sa.Column('session_id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('mode', sa.String(), nullable=False),
    sa.Column('model', sa.String(), nullable=True),
    sa.Column('provider_id', sa.String(), nullable=False),
    sa.Column('fallback', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['provider_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('session_id')
    )
    op.create_index(op.f('ix_gameaiconfig_campaign_id'), 'gameaiconfig', ['campaign_id'], unique=False)


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
