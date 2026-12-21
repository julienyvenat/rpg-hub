"""Messages d'erreur guidés v1.1, lot 4 : capteur de bugs du signalement (ME-17 à ME-20). Numéro et état technique de
chaque signalement (colonnes nullables), captures d'écran dans une table à part (la page admin liste les signalements
sans les charger), compteur des numéros (jamais réutilisés, même après la purge à trente jours). Les signalements
existants reçoivent un numéro dans l'ordre de leur date."""
from alembic import op
import sqlalchemy as sa

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('playerreport', sa.Column('number', sa.Integer(), nullable=True))
    op.add_column('playerreport', sa.Column('state', sa.String(), nullable=True))
    op.create_index('ix_playerreport_number', 'playerreport', ['number'], unique=True)
    op.create_table('reportcapture',
    sa.Column('report_id', sa.String(), nullable=False),
    sa.Column('media_type', sa.String(), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.ForeignKeyConstraint(['report_id'], ['playerreport.id'], ),
    sa.PrimaryKeyConstraint('report_id')
    )
    op.create_table('reportcounter',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('last', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    bind = op.get_bind()
    ids = bind.execute(sa.text('SELECT id FROM playerreport ORDER BY at, id')).scalars().all()
    for number, ident in enumerate(ids, start=1):
        bind.execute(sa.text('UPDATE playerreport SET number = :number WHERE id = :id'), {'number': number, 'id': ident})
    bind.execute(sa.text('INSERT INTO reportcounter (id, last) VALUES (1, :last)'), {'last': len(ids)})


def downgrade():
    raise RuntimeError('Destructive hub downgrade is not supported')
