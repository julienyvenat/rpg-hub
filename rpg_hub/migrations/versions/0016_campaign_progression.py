"""XP et montée de niveau, lot 0 : progression de la campagne (XP ou jalons, XP des absents, points de vie).

Les campagnes existantes prennent les valeurs par défaut du CDC : XP, absents inclus, moyenne."""
from alembic import op
import sqlalchemy as sa

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None

COLUMNS = (('progression_mode', sa.String(), "'xp'"), ('absents_included', sa.Boolean(), sa.true()),
           ('hit_points_mode', sa.String(), "'average'"))


def upgrade():
    existing = {column['name'] for column in sa.inspect(op.get_bind()).get_columns('campaign')}
    for name, kind, default in COLUMNS:
        if name not in existing:
            op.add_column('campaign', sa.Column(name, kind, nullable=False,
                                                server_default=sa.text(default) if isinstance(default, str) else default))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
