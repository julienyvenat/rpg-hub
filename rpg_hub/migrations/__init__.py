"""Versioned migrations, including explicit adoption of a validated legacy schema."""
from pathlib import Path
from threading import Lock

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, inspect, text
from sqlmodel import SQLModel

LOCK = Lock()
WRITE_LOCK = 1380992840
TABLES = {'user', 'browsersession', 'accountinvitation', 'passwordreset', 'attempt',
          'signingkey', 'serviceclient', 'uiclient', 'ssocode', 'campaign', 'membership',
          'campaigninvitation', 'gamesession', 'sessionparticipant', 'logentry'}


def hub_metadata():
    from rpg_hub.core import campaigns, sessions, journal
    from rpg_hub.identity import issuer
    metadata = MetaData()
    for name in TABLES:
        SQLModel.metadata.tables[name].to_metadata(metadata)
    return metadata


def upgrade_database(engine, *, baseline_existing=False):
    config = Config()
    config.set_main_option('script_location', str(Path(__file__).parent))
    head = ScriptDirectory.from_config(config).get_current_head()
    # Alembic's environment proxy is process-global. The DB lock also serializes replicas.
    with LOCK, engine.begin() as connection:
        if engine.dialect.name == 'sqlite':
            connection.exec_driver_sql('BEGIN IMMEDIATE')
        else:
            connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': WRITE_LOCK})
        tables = set(inspect(connection).get_table_names())
        current = connection.execute(text('SELECT version_num FROM alembic_version')).scalar() if 'alembic_version' in tables else None
        if current == head:
            return
        config.attributes['connection'] = connection
        if current is None and TABLES & tables:
            if not baseline_existing:
                raise RuntimeError('Unversioned hub database: back up, then run db-upgrade --baseline-existing')
            context = MigrationContext.configure(connection, opts={'include_object':
                lambda obj, name, kind, reflected, compare_to: kind != 'table' or name in TABLES})
            metadata=hub_metadata()
            if not compare_metadata(context,metadata):
                command.stamp(config,head)
            else:
                metadata.tables['ssocode']._columns.remove(metadata.tables['ssocode'].c.session_ref)
                metadata.tables['serviceclient']._columns.remove(metadata.tables['serviceclient'].c.all_campaigns)
                metadata.tables['campaign']._columns.remove(metadata.tables['campaign'].c.universe_version)
                if compare_metadata(context,metadata):
                    raise RuntimeError('Legacy hub schema differs from baseline; an explicit data migration is required')
                command.stamp(config,'0001')
        command.upgrade(config, 'head')
