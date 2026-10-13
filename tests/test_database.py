from pathlib import Path

from sqlalchemy import inspect, text
from sqlmodel import Session
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import User, database_engine
from rpg_hub.migrations import TABLES, hub_metadata, upgrade_database


def test_versioned_sqlite_migrations_are_idempotent_and_include_only_hub_tables(tmp_path):
    engine = database_engine('sqlite:///'+str(tmp_path/'hub.sqlite'))
    try:
        upgrade_database(engine)
        upgrade_database(engine)
        assert set(inspect(engine).get_table_names()) == TABLES | {'alembic_version'}
        with engine.connect() as db:
            assert db.execute(text('SELECT version_num FROM alembic_version')).scalar() == '0001'
        app = create_app(Settings(tmp_path/'data', str(engine.url)))
        app.state.accounts.close()
    finally:
        engine.dispose()


def test_unversioned_database_requires_explicit_adoption_and_preserves_records(tmp_path):
    engine = database_engine('sqlite:///'+str(tmp_path/'legacy.sqlite'))
    hub_metadata().create_all(engine)
    with Session(engine) as db:
        db.add(User(id='user/legacy', username='legacy', password_hash='legacy-hash'))
        db.commit()
    with pytest.raises(RuntimeError, match='Unversioned'):
        upgrade_database(engine)
    upgrade_database(engine, baseline_existing=True)
    with Session(engine) as db:
        assert db.get(User, 'user/legacy').password_hash == 'legacy-hash'
    engine.dispose()


def test_legacy_schema_drift_is_refused_and_remains_unversioned(tmp_path):
    engine = database_engine('sqlite:///'+str(tmp_path/'mismatch.sqlite'))
    hub_metadata().create_all(engine)
    with engine.begin() as db:
        db.execute(text('DROP INDEX ix_user_username'))
    with pytest.raises(RuntimeError, match='differs'):
        upgrade_database(engine, baseline_existing=True)
    assert 'alembic_version' not in inspect(engine).get_table_names()
    engine.dispose()
