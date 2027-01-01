from dataclasses import dataclass
import ipaddress
import os
import re
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    origin: str = "https://hub.jdr.yvenat.eu"
    development: bool = False
    registration: bool = False
    trusted_proxies: tuple = ()
    invitations_enabled: bool = True
    # « Claude comme MJ » : adresse MCP de la passerelle gm-agents (ressource OAuth, RFC 8707) et hôtes HTTPS autorisés
    # comme adresses de retour des connecteurs Claude (enregistrement dynamique). La boucle locale est toujours admise.
    claude_resource: str = "https://gm-agents.jdr.yvenat.eu/claude/mcp"
    claude_redirect_hosts: tuple = ("claude.ai","claude.com")
    # Fournisseurs d'IA (FIP-7) : fichier privé de la clé maître Fernet, hors base, partagé avec gm-agents et media.
    # Absent : « Mes fournisseurs d'IA » s'affiche mais refuse d'enregistrer une clé.
    provider_key_file: str|None = None
    # Parcours de l'hôte (PRS-2) : univers et scénario de démo du codex (lot 0). Sans eux, l'option « démo » reste masquée.
    demo_universe_ref: str|None = None
    demo_scenario_ref: str|None = None
    # Démo en deux clics : prépare l'univers de démo dans le codex au démarrage, en arrière-plan (HUB_DEMO_PREPARE, vrai en production).
    demo_prepare: bool = False

    def __post_init__(self):
        for item in self.trusted_proxies:
            try:
                ipaddress.ip_network(item,strict=True) if "/" in item else ipaddress.ip_address(item)
            except ValueError:
                raise ValueError("Invalid HUB_TRUSTED_PROXIES entry: "+repr(item)+" (expected IP or CIDR without host bits, comma-separated)") from None
        parsed=urlsplit(self.origin)
        if (parsed.path or parsed.query or parsed.fragment or parsed.username or not parsed.hostname
                or parsed.scheme not in ("http","https")):
            raise ValueError("Invalid hub origin")
        if parsed.scheme!="https" and not (self.development and parsed.hostname in ("localhost","127.0.0.1","::1")):
            raise ValueError("HTTPS required outside local development")
        for value,kind in ((self.demo_universe_ref,"universe"),(self.demo_scenario_ref,"scenario")):
            if value is not None and not re.fullmatch(r"codex:"+kind+r"/[a-z0-9]+(?:[_-][a-z0-9]+)*",value):
                raise ValueError("Invalid HUB_DEMO_"+kind.upper()+"_REF (codex:"+kind+"/<slug>)")
        resource=urlsplit(self.claude_resource)
        if (resource.query or resource.fragment or resource.username or not resource.hostname or not resource.path
                or resource.scheme!="https" and not (self.development and resource.scheme=="http"
                    and resource.hostname in ("localhost","127.0.0.1","::1"))):
            raise ValueError("Invalid HUB_CLAUDE_RESOURCE (https URL of the gm-agents MCP gateway)")
        if not self.claude_redirect_hosts or any(not re.fullmatch(r"[a-z0-9.-]+",host) for host in self.claude_redirect_hosts):
            raise ValueError("Invalid HUB_CLAUDE_REDIRECT_HOSTS (comma-separated host names)")

    @property
    def cookie_name(self):
        return "rpg-dev-session" if self.development else "__Host-rpg-session"

    @classmethod
    def from_env(cls):
        mode=os.environ.get("HUB_DEVELOPMENT","false")
        registration=os.environ.get("HUB_REGISTRATION_ENABLED","false")
        invitations=os.environ.get("HUB_INVITATIONS_ENABLED","true")
        prepare=os.environ.get("HUB_DEMO_PREPARE","true")
        if mode not in ("true","false") or registration not in ("true","false") or invitations not in ("true","false") or prepare not in ("true","false"):
            raise ValueError("Invalid hub boolean configuration")
        data=Path(os.environ.get("HUB_DATA_DIR","./var/hub"))
        gateway=os.environ.get("HUB_GM_AGENTS_ORIGIN","https://gm-agents.jdr.yvenat.eu").rstrip("/")+"/claude/mcp"
        hosts=tuple(h.strip().lower() for h in os.environ.get("HUB_CLAUDE_REDIRECT_HOSTS","claude.ai,claude.com").split(",") if h.strip())
        return cls(data,os.environ.get("HUB_DATABASE_URL","sqlite:///"+str(data/"hub.sqlite")),
                   os.environ.get("HUB_ORIGIN","https://hub.jdr.yvenat.eu"),mode=="true",registration=="true",
                   parse_trusted_proxies(os.environ.get("HUB_TRUSTED_PROXIES","")),invitations=="true",
                   os.environ.get("HUB_CLAUDE_RESOURCE",gateway),hosts,
                   provider_key_file=os.environ.get("HUB_PROVIDER_KEY_FILE") or None,
                   demo_universe_ref=os.environ.get("HUB_DEMO_UNIVERSE_REF") or None,
                   demo_scenario_ref=os.environ.get("HUB_DEMO_SCENARIO_REF") or None,
                   demo_prepare=prepare=="true")

    def uvicorn_proxy_options(self):
        """Uvicorn keyword options: forwarded headers honoured only from trusted proxies."""
        if not self.trusted_proxies:
            return {"proxy_headers":False}
        return {"proxy_headers":True,"forwarded_allow_ips":",".join(self.trusted_proxies)}


def parse_trusted_proxies(value):
    if not value.strip():
        return ()
    items=tuple(item.strip() for item in value.split(","))
    if "" in items:
        raise ValueError("Invalid HUB_TRUSTED_PROXIES: empty entry")
    return items
