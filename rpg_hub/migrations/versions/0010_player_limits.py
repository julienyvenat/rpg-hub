"""Garde-fous de table, lot 0 : « Mes limites » de chaque joueur (défaut du profil ou par campagne), privées ;
verdict du contrôle des limites gardé par salon (GF-6)."""
from alembic import op
import sqlalchemy as sa

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('playerlimits',
    sa.Column('user_id', sa.String(), nullable=False),
    sa.Column('scope', sa.String(), nullable=False),
    sa.Column('items', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('user_id', 'scope')
    )
    if 'limits_check' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns('gamelobby')}:
        op.add_column('gamelobby', sa.Column('limits_check', sa.JSON(), nullable=True))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
