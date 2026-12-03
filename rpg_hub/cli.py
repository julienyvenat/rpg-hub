import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from rpg_hub.config import Settings


def write_secret(path, secret, rotate):
    """Create the secret file 600 without ever following or truncating an existing one.
    Returns (final_path, pending_temp or None): with --rotate over an existing file the secret
    goes to a sibling temp file that replaces the target only after the database commit."""
    target=Path(path)
    if not target.parent.is_dir():
        raise SystemExit("Registration failed: secret file directory does not exist")
    try:
        info=target.lstat()
    except FileNotFoundError:
        info=None
    if info is not None:
        if not rotate:
            raise SystemExit("Registration failed: secret file exists (use --rotate to renew the secret)")
        if not stat.S_ISREG(info.st_mode):
            raise SystemExit("Registration failed: secret file is not a regular file")
    destination=target if info is None else target.with_name(target.name+".new-"+secrets.token_hex(4))
    previous=os.umask(0o077)
    try:
        fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except OSError:
        raise SystemExit("Registration failed: cannot create secret file") from None
    finally:
        os.umask(previous)
    try:
        os.fchmod(fd,0o600)
        os.write(fd,secret.encode());os.fsync(fd)
    except BaseException:
        os.close(fd);destination.unlink(missing_ok=True)
        raise
    os.close(fd)
    return target,(destination if destination!=target else None)


def load_grants(value):
    text=value if value.lstrip().startswith("{") else Path(value).read_text()
    return json.loads(text)


def register_client(args):
    from rpg_hub.api.app import create_app
    from rpg_hub.core.accounts import AccountError
    from rpg_hub.core.observability import configure_logging
    configure_logging()
    app=None
    created=None
    try:
        app=create_app()
        issuer=app.state.issuer
        if args.command=="register-ui-client":
            issuer.provision_ui(args.client_id,args.redirect_uri)
            print("UI client registered: "+args.client_id)
            return
        grants=load_grants(args.grants)
        campaigns={ref:"gm" for ref in args.campaigns}
        state=issuer.service_state(args.service)
        if state is not None and not args.rotate:
            # Existing client without --rotate: update the definition only, never the secret.
            if args.secret_file:
                raise SystemExit("Registration failed: client already exists, its secret is kept; "
                                 "omit --secret-file to update it, or add --rotate to renew the secret")
            if not state["active"]:
                raise SystemExit("Registration failed: client is revoked; re-register it with --rotate and --secret-file")
            issuer.provision_service(args.service,grants,campaigns,args.global_membership,args.all_campaigns,
                                     keep_secret=True,via="cli")
            print("Service client updated: "+args.service+" (secret unchanged)")
            return
        if not args.secret_file:
            raise SystemExit("Registration failed: --secret-file is required to create a client or with --rotate")
        secret=secrets.token_urlsafe(32)
        target,pending=write_secret(args.secret_file,secret,args.rotate)
        created=pending or target
        issuer.provision_service(args.service,grants,campaigns,args.global_membership,args.all_campaigns,
                                 secret=secret,via="cli")
        if pending is not None:
            os.replace(pending,target)
        created=None
        print("Service client registered: "+args.service+" (secret written to "+str(target)+", mode 600)")
    except AccountError as exc:
        raise SystemExit("Registration failed: "+exc.code) from None
    except SystemExit:
        raise
    except Exception:
        raise SystemExit("Registration failed: check input and configuration") from None
    finally:
        if created is not None:
            Path(created).unlink(missing_ok=True)
        if app is not None:
            app.state.accounts.close()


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
    ui=commands.add_parser("register-ui-client",help="enregistrer/mettre à jour un client SSO navigateur (characters|codex|rules|table|table-presence)")
    ui.add_argument("client_id")
    ui.add_argument("redirect_uri")
    svc=commands.add_parser("register-service-client",help="enregistrer un client machine ; le secret est écrit dans --secret-file, jamais affiché")
    svc.add_argument("service")
    svc.add_argument("--grants",required=True,help="JSON {audience:[scopes]} ou chemin d'un fichier JSON")
    svc.add_argument("--campaigns",nargs="*",default=[],help="références campaign/<slug> allouées en tant que gm")
    svc.add_argument("--global-membership",action="store_true")
    svc.add_argument("--all-campaigns",action="store_true",help="allouer le client gm de service sur TOUTE campagne, existante ou future (mêmes grants, aucun droit utilisateur)")
    svc.add_argument("--secret-file",help="fichier créé en mode 600 (refuse d'écraser sans --rotate) ; requis pour créer un client ou avec --rotate, refusé pour mettre à jour un client existant")
    svc.add_argument("--rotate",action="store_true",help="seule façon de renouveler le secret d'un client existant (remplace le fichier --secret-file)")
    migrate=commands.add_parser("db-upgrade",help="appliquer les migrations versionnées sans démarrer le serveur")
    migrate.add_argument("--baseline-existing",action="store_true",help="adopter explicitement l'ancien schéma identique, après sauvegarde")
    keys=commands.add_parser("import-provider-keys",help="reprendre les clés OpenRouter exportées par rpg-media (déjà rechiffrées avec HUB_PROVIDER_KEY_FILE)")
    keys.add_argument("file",help="fichier JSON écrit par « rpg-media export-provider-keys »")
    args=parser.parse_args()
    if args.command=="import-provider-keys":
        from rpg_hub.api.app import create_app
        from rpg_hub.core.accounts import AccountError
        app=create_app()
        try:
            items=json.loads(Path(args.file).read_text())["items"]
            report=app.state.providers.import_keys(items)
        except AccountError:
            raise SystemExit("Import failed: HUB_PROVIDER_KEY_FILE is missing or unusable") from None
        except Exception as error:
            # Jamais le contenu du fichier : seulement le type d'erreur (InvalidToken = autre clé maître).
            raise SystemExit("Import failed: "+type(error).__name__) from None
        finally:
            app.state.accounts.close()
        print("Imported: {imported}, kept (key already in hub): {kept}, unknown user: {unknown_user}".format(**report))
        return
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
    if args.command in ("register-ui-client","register-service-client"):
        register_client(args)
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
