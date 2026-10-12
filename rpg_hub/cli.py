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
    commands.add_parser("identity-rotate",help="créer explicitement une clé ou tourner la clé de signature")
    commands.add_parser("mcp",help="servir les outils MCP protégés en stdio")
    args=parser.parse_args()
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
        uvicorn.run(create_app(),host=args.host,port=args.port,log_config=LOG_CONFIG,access_log=False,proxy_headers=False)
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
        raise SystemExit("Bootstrap requires a private interactive terminal")
    app=None
    try:
        app=create_app(Settings.from_env())
        username=input("Username: ")
        password=getpass("Password: ")
        confirmation=getpass("Confirm password: ")
        if password!=confirmation:
            raise ValueError("Password confirmation differs")
        values=Credentials(username=username,password=password)
        user=app.state.accounts.bootstrap(values.username,values.password)
        print("Created: "+user.id)
    except Exception:
        raise SystemExit("Admin creation failed: check account input and configuration") from None
    finally:
        if app is not None:
            app.state.accounts.close()


if __name__=="__main__":
    main()
