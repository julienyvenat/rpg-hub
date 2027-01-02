from pathlib import Path

from sqlalchemy import inspect, text
from sqlmodel import Session
import pytest

from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from rpg_hub.core.accounts import User, database_engine
from rpg_hub.migrations import TABLES, hub_metadata, upgrade_database

HEAD = '0024'
CLAUDE_TABLES = {'claudepreference', 'claudeclient', 'claudegrant', 'claudetoken', 'claudecode', 'claudeplayerhelp'}
UNIVERSE_TABLES = {'universecocreator', 'universeinvitation', 'universesharelink', 'universepublication', 'universereview', 'universereport'}
PROVIDER_TABLES = {'providercredential', 'providerconsent', 'campaignaiconfig', 'providerlimit', 'provideruse',
                   'provideralert'}
ONBOARDING_TABLES = {'hostonboarding'}
HEALTH_TABLES = {'healthnotice', 'playerreport', 'reportcapture', 'reportcounter'}
SOUVENIR_TABLES = {'campaignsouvenir', 'souvenirnotice'}
DEMO_TABLES = {'demouniverse'}


def test_versioned_sqlite_migrations_are_idempotent_and_include_only_hub_tables(tmp_path):
    engine = database_engine('sqlite:///'+str(tmp_path/'hub.sqlite'))
    try:
        upgrade_database(engine)
        upgrade_database(engine)
        # 0004 (lot 3) : salon de partie et sièges, hors du socle adopté par --baseline-existing ; 0005 : version
        # d'univers des campagnes (mémoire de campagne, lot 4).
        # 0006 (« Claude comme MJ ») : option du membre, clients OAuth, connexions, jetons, codes, aide du joueur.
        # 0007 (table v1.2) : réglages de la partie choisis au lancement (colonne settings du salon).
        # 0008 : entrées de la mémoire de campagne (lot 0).
        # 0009 (« Créer un univers par chat ») : co-créateurs des univers et invitations.
        # 0010 (fournisseurs d'IA, lots 0 et 1) : clés des membres, accords, configuration du MJ IA de la partie.
        # 0011 (fournisseurs d'IA, lot 2) : plafonds des membres, consommation de leurs clés, alertes à 80 %.
        # 0012 (parcours jusqu'à la première séance, lot 3) : progression de l'assistant de l'hôte.
        # 0013 (page santé, lot 3) : message manuel de l'admin.
        # 0014 (garde-fous de table, lot 0) : limites privées des joueurs.
        # 0015 (messages d'erreur guidés, lots 3 et 4) : remplaçant de l'hôte, signalements des joueurs.
        # 0016 (XP et montée de niveau, lot 0) : progression de la campagne (colonnes de campaign).
        # 0017 (exports PDF, lot 3) : fin de la campagne (colonne de campaign), journal souvenir et avis des membres.
        # 0018 (rôle observateur, lot 0) : observateurs des campagnes.
        # 0019 (messages d'erreur guidés v1.1, lot 4) : numéro, état technique et capture des signalements.
        # 0020 (partage d'univers, lot 0) : liens de partage des univers et des scénarios.
        # 0021 (partage d'univers, lot 2) : rôle des invités d'un univers (co-créateur ou contributeur).
        # 0022 (partage d'univers, lot 4) : publications, avis et signalements de la bibliothèque publique.
        # 0023 (démo préparée à l'avance, YVE-549) : univers de démo complets dans le codex.
        assert set(inspect(engine).get_table_names()) == (TABLES | {'alembic_version', 'gamelobby', 'lobbyseat', 'memoryentry'}
                                                          | CLAUDE_TABLES | UNIVERSE_TABLES | PROVIDER_TABLES
                                                          | ONBOARDING_TABLES | HEALTH_TABLES | SOUVENIR_TABLES | {'playerlimits', 'observer'} | DEMO_TABLES)
        with engine.connect() as db:
            assert db.execute(text('SELECT version_num FROM alembic_version')).scalar() == HEAD
        assert {'universe_version', 'progression_mode', 'absents_included', 'hit_points_mode', 'ended_at'} <= {
            column['name'] for column in inspect(engine).get_columns('campaign')}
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


def test_presence_migration_preserves_existing_code_and_clients(tmp_path):
    from alembic import command
    from alembic.config import Config
    from rpg_hub import migrations
    engine=database_engine('sqlite:///'+str(tmp_path/'v1.sqlite'))
    config=Config()
    config.set_main_option('script_location',str(Path(migrations.__file__).parent))
    with engine.begin() as db:
        config.attributes['connection']=db
        command.upgrade(config,'0001')
        db.execute(text("INSERT INTO uiclient (client_id,redirect_uri,audience,scopes,active) VALUES ('table','https://table.test/callback','rpg-table','[\"table:read\"]',1)"))
        db.execute(text("INSERT INTO ssocode (code_hash,browser_hash,client_id,redirect_uri,challenge,expires,used) VALUES ('old-code','browser','table','https://table.test/callback','challenge',12345,0)"))
    upgrade_database(engine)
    with engine.connect() as db:
        assert db.execute(text("SELECT session_ref FROM ssocode WHERE code_hash='old-code'")).one()==(None,)
        assert db.execute(text("SELECT audience FROM uiclient WHERE client_id='table'")).scalar()=='rpg-table'
    engine.dispose()


@pytest.mark.parametrize('lot3_first', [False, True])
def test_both_published_0003_revisions_reach_the_same_head(tmp_path, lot3_first):
    """La prod NAS est en 0003 = all_campaigns ; une base qui a reçu le lot 3 avant la réconciliation est en
    0003 = salon. Les deux rejoignent la tête (HEAD) avec le même schéma, sans perdre les clients machine ni les salons."""
    from alembic import command
    from alembic.config import Config
    from rpg_hub import migrations
    from rpg_hub.core.games import GameLobby, LobbySeat
    engine=database_engine('sqlite:///'+str(tmp_path/'v3.sqlite'))
    config=Config()
    config.set_main_option('script_location',str(Path(migrations.__file__).parent))
    with engine.begin() as db:
        config.attributes['connection']=db
        command.upgrade(config,'0002')
        db.execute(text("INSERT INTO serviceclient (service,secret_hash,grants,campaigns,global_membership,active) VALUES ('table','hash','{}','{}',0,1)"))
        if lot3_first:
            GameLobby.__table__.create(db)
            LobbySeat.__table__.create(db)
            command.stamp(config,'0003')
        else:
            command.upgrade(config,'0003')
    upgrade_database(engine)
    columns={column['name'] for column in inspect(engine).get_columns('serviceclient')}
    assert 'all_campaigns' in columns
    assert {'gamelobby','lobbyseat'} <= set(inspect(engine).get_table_names())
    with engine.connect() as db:
        assert db.execute(text('SELECT version_num FROM alembic_version')).scalar() == HEAD
        assert db.execute(text("SELECT all_campaigns FROM serviceclient WHERE service='table'")).scalar() in (0, False)
    engine.dispose()
