"""Mémoire de campagne (CDC mémoire de campagne, lot 0) : entrées réservées au MJ, remplies par l'IA, corrigées par le MJ."""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    if 'memoryentry' in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table('memoryentry',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('session_id', sa.String(), nullable=True),
    sa.Column('scene_ref', sa.String(), nullable=True),
    sa.Column('kind', sa.String(), nullable=False),
    sa.Column('title', sa.String(), nullable=False),
    sa.Column('text', sa.String(), nullable=False),
    sa.Column('attitude', sa.String(), nullable=True),
    sa.Column('subject_ref', sa.String(), nullable=True),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('lang', sa.String(), nullable=False),
    sa.Column('key', sa.String(), nullable=True),
    sa.Column('source', sa.String(), nullable=False),
    sa.Column('gm_corrected', sa.Boolean(), nullable=False),
    sa.Column('removed', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(), nullable=False),
    sa.Column('updated_by', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('ai_pending', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['gamesession.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('campaign_id', 'key')
    )
    op.create_index(op.f('ix_memoryentry_campaign_id'), 'memoryentry', ['campaign_id'], unique=False)
    op.create_index(op.f('ix_memoryentry_session_id'), 'memoryentry', ['session_id'], unique=False)


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
