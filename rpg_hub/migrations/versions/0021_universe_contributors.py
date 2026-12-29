"""Partage d'univers, lot 2 (PU-17) : rôle des membres invités sur un univers, co-créateur ou contributeur. Les
co-créateurs et invitations existants restent co-créateurs."""
from alembic import op
import sqlalchemy as sa

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('universecocreator', 'universeinvitation'):
        if 'role' not in {column['name'] for column in sa.inspect(op.get_bind()).get_columns(table)}:
            op.add_column(table, sa.Column('role', sa.String(), nullable=False, server_default=sa.text("'co_creator'")))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
