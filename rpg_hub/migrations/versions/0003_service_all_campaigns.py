"""Operator opt-in for service clients allocated on every campaign (default off)."""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('serviceclient', sa.Column('all_campaigns', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
