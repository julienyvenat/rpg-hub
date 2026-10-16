"""Nullable session binding keeps existing SSO codes compatible."""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ssocode', sa.Column('session_ref', sa.String(), nullable=True))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
