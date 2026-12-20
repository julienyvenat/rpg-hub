"""Exports PDF, lot 3 : fin de la campagne (colonne nullable de campaign) et journal souvenir conservé, par version et
langue, avec l'avis de chaque membre (PDF-9, PDF-10). Aucune donnée existante n'est touchée."""
from alembic import op
import sqlalchemy as sa

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade():
    if 'ended_at' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('campaign')}:
        op.add_column('campaign', sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('campaignsouvenir',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('version', sa.String(), nullable=False),
    sa.Column('lang', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('pdf', sa.LargeBinary(), nullable=True),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('error', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('campaign_id', 'version', 'lang')
    )
    op.create_index('ix_campaignsouvenir_campaign_id', 'campaignsouvenir', ['campaign_id'])
    op.create_table('souvenirnotice',
    sa.Column('campaign_id', sa.String(), nullable=False),
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('seen_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('campaign_id', 'user_id')
    )


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
