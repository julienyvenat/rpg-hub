import argparse
from getpass import getpass
import sys

from rpg_hub.config import Settings


def main():
    parser=argparse.ArgumentParser(prog="rpg-hub")
    commands=parser.add_subparsers(dest="command",required=True)
    serve=commands.add_parser("serve")
    serve.add_argument("--host",default="127.0.0.1")
    serve.add_argument("--port",type=int,default=8000)
    commands.add_parser("bootstrap-admin")
    commands.add_parser("create-user",help="créer un compte utilisateur (non admin) depuis un terminal privé")
    commands.add_parser("identity-rotate",help="créer explicitement une clé ou tourner la clé de signature")
    commands.add_parser("mcp",help="servir les outils MCP protégés en stdio")
    migrate=commands.add_parser("db-upgrade",help="appliquer les migrations versionnées sans démarrer le serveur")
    migrate.add_argument("--baseline-existing",action="store_true",help="adopter explicitement l'ancien schéma identique, après sauvegarde")
    args=parser.parse_args()
    if args.command=="db-upgrade":
        from rpg_hub.core.accounts import database_engine
        from rpg_hub.migrations import upgrade_database
        settings=Settings.from_env()
        settings.data_dir.mkdir(parents=True,exist_ok=True)
        engine=database_engine(settings.database_url)
        try:
            upgrade_database(engine,baseline_existing=args.baseline_existing)
            print('Hub database upgraded')
        finally:
            engine.dispose()
        return
    if args.command=="mcp":
        from rpg_hub.api.app import create_app
        from rpg_hub.mcp.server import create_mcp
        from rpg_hub.core.observability import configure_logging
        configure_logging()
        app=create_app()
        try:
            create_mcp(app,transport='stdio').run('stdio')
        finally:
            app.state.accounts.close()
        return
    if args.command=="serve":
        import uvicorn
        from rpg_hub.api.app import create_app
        from rpg_hub.core.observability import configure_logging, LOG_CONFIG
        configure_logging()
        proxy=Settings.from_env().uvicorn_proxy_options()
        uvicorn.run(create_app(),host=args.host,port=args.port,log_config=LOG_CONFIG,access_log=False,**proxy)
        return
    if args.command=="identity-rotate":
        from rpg_hub.api.app import create_app
        app=create_app()
        try:
            print("Active kid: "+app.state.issuer.rotate())
        finally:
            app.state.accounts.close()
        return
    from rpg_hub.api.app import Credentials, create_app
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise SystemExit(("User creation" if args.command=="create-user" else "Bootstrap")+" requires a private interactive terminal")
    app=None
    try:
        app=create_app(Settings.from_env())
        username=input("Username: ")
        password=getpass("Password: ")
        confirmation=getpass("Confirm password: ")
        if password!=confirmation:
            raise ValueError("Password confirmation differs")
        values=Credentials(username=username,password=password)
        create=app.state.accounts.create_user if args.command=="create-user" else app.state.accounts.bootstrap
        user=create(values.username,values.password)
        print("Created: "+user.id)
    except Exception:
        label="User" if args.command=="create-user" else "Admin"
        raise SystemExit(label+" creation failed: check account input and configuration") from None
    finally:
        if app is not None:
            app.state.accounts.close()


if __name__=="__main__":
    main()
